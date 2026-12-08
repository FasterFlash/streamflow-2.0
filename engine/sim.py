"""
StreamFlow simulation core. No database in here: the sim emits plain event
tuples and a per-day ledger row, and run.py decides where they go.

Customer lifecycle (every transition is an event):

  lead_created -> trial_started -> trial_expired            (lost)
                                -> subscription_started     (paying)
               -> subscription_started (direct, no trial)
  paying: payment_succeeded / payment_failed (+retries), plan_changed,
          mrr_changed (repricing, discount expiry), usage_week, ticket_*
  paying -> subscription_churned (voluntary at renewal | involuntary after
            failed payment retries)
  churned -> winback_email_sent -> subscription_started (source=winback)
  churned -> winback_holdout       (optional control group: eligible, deliberately NOT emailed)
  churned -> subscription_started (source=organic_return)   no email, they just come back

The ledger is the engine's own truth (MRR, counts, cash, costs) kept by
incremental bookkeeping. dbt rebuilds the same numbers from events only and the
two must reconcile.
"""
import math
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from .rng import P, Rng

CHANNELS = ("organic", "paid_ads", "referral", "content")


def sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


def clip(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


class Customer:
    __slots__ = (
        "id", "channel", "autopay", "frailty", "mu", "e", "plan_intent", "plan",
        "state", "list_price", "discount_pct", "discount_until", "mrr",
        "next_bill", "renewals", "churn_day", "churn_reason", "last_contact",
        "ticket", "retry", "ever_churned", "wtp_z", "qual", "wb_emails", "returns", "hold",
    )

    def __init__(self, cid, channel, autopay, frailty, mu, plan_intent, wtp_z=0.0, qual=0.0):
        self.id = cid
        self.channel = channel
        self.autopay = autopay
        self.frailty = frailty
        self.mu = mu
        self.e = mu
        self.plan_intent = plan_intent
        self.plan = plan_intent
        self.state = "new"        # trial | paying | churned | lost
        self.list_price = 0.0
        self.discount_pct = 0.0
        self.discount_until = None
        self.mrr = 0.0
        self.next_bill = None
        self.renewals = 0
        self.churn_day = None
        self.churn_reason = None
        self.last_contact = None
        self.ticket = None        # [ticket_id, opened_day, resolve_day]
        self.retry = None         # [due_day, attempt_number]
        self.ever_churned = False
        self.wtp_z = wtp_z        # how much this person values the product (std normal draw)
        self.qual = qual          # lead-quality logit shift (cold paid audiences convert worse)
        self.wb_emails = 0        # win-back emails received
        self.returns = 0          # times they came back on their own
        self.hold = None          # win-back holdout group for the current churn (None = not decided)


class Sim:
    def __init__(self, params: dict, seed: int, start_date: date):
        self.p = params
        self.seed = seed
        self.start_date = start_date
        self.rng = Rng(seed)

        # ---- policy state (changed by decisions) ----
        self.trial_windows = []   # [(first_day, last_day_exclusive)]; set by decisions
        self.prices = dict(params["catalog"]["list"])
        self.marketing_spend = float(params["leads"]["baseline_marketing_spend_per_day"])
        self.offers = []          # dicts: plan, pct, audience, months, until
        self.winback = None       # dict: spend, pct, months

        # ---- world state ----
        self.customers = {}
        self.trial_ends = defaultdict(list)
        self.bills = defaultdict(list)
        self.retries = defaultdict(list)
        self.ticket_res = defaultdict(list)
        self.wb_resp = defaultdict(list)
        self.org_ret = defaultdict(list)           # day -> customers weighing a return
        self.weekly = [dict() for _ in range(7)]   # insertion-ordered buckets
        self.churned_pool = {}

        self.mrr_total = 0.0
        self.active_paying = 0
        self.active_trials = 0
        self.pop = float(params["popularity"]["start"])     # popularity score, 0-100
        self.churn_hist = [0] * 30                          # churned per day, last 30 days
        self.open_tickets = 0

        self.day = 0
        self.seq = 0
        self.events = []
        self.ledger = {}
        self._slot_offset = {}
        off = 0
        for ch in CHANNELS:
            self._slot_offset[ch] = off
            off += params["leads"]["slots"][ch]
        self._slots_total = off

    # ------------------------------------------------------------ behaviour helpers
    def trial_active(self, day: int) -> bool:
        return any(a <= day < b for a, b in self.trial_windows)

    @property
    def trial_on(self) -> bool:
        return self.trial_active(self.day)

    def _x(self) -> float:
        return self.pop / 100.0

    def _wtp(self, c, plan) -> float:
        """What this person would happily pay for `plan` today. Rises with popularity."""
        V = self.p["popularity"]["value_mult"]
        ref = self.p["catalog"]["reference"][plan]
        sigma = self.p["funnel"]["wtp_sigma"]
        return ref * (V["lo"] + V["span"] * self._x()) * math.exp(sigma * c.wtp_z)

    def _lead_mult(self, kind: str) -> float:
        M = self.p["popularity"][kind]
        return M["lo"] + M["span"] * self._x()

    # ------------------------------------------------------------------ utils
    def date_of(self, day: int) -> date:
        return self.start_date + timedelta(days=day)

    def emit(self, cid, etype, payload):
        self.seq += 1
        self.events.append((self.seq, self.date_of(self.day), cid, etype, payload))

    def drain(self):
        ev, self.events = self.events, []
        return ev

    def _reset_ledger(self):
        self.ledger = dict(
            leads=0, trials_started=0, new_customers=0, reactivated_customers=0,
            churned_customers=0, new_mrr=0.0, reactivation_mrr=0.0,
            expansion_mrr=0.0, contraction_mrr=0.0, churn_mrr=0.0,
            revenue_collected=0.0, marketing_spend=0.0, winback_spend=0.0,
            tickets_opened=0, payment_failures=0, payments=0,
        )

    # -------------------------------------------------------------- decisions
    def apply_decision(self, day, lever, p):
        if lever == "trial_campaign":      # NB: key is "enabled", not "on" (YAML 1.1 reads `on:` as True)
            if p["enabled"]:
                self.trial_windows.append((day, 10 ** 9))      # open-ended
            else:
                self.trial_windows.clear()
        elif lever == "trial_window":      # free trials from a start date to an end date (inclusive)
            a = max(day, (date.fromisoformat(str(p["start"])) - self.start_date).days)
            b = (date.fromisoformat(str(p["end"])) - self.start_date).days + 1
            if b > a:
                self.trial_windows.append((a, b))
        elif lever == "set_price":
            self.prices[p["plan"]] = float(p["price"])
        elif lever == "marketing_spend":
            self.marketing_spend = float(p["daily"])
        elif lever == "offer_discount":
            self.offers.append(dict(
                plan=p.get("plan", "all"), pct=float(p["pct"]),
                audience=p.get("audience", "new"), months=int(p.get("months", 3)),
                until=None if p.get("days") is None else day + int(p["days"]),
            ))
        elif lever == "end_discount":
            self.offers.clear()
        elif lever == "winback_campaign":
            spend = float(p.get("daily_spend", 0))
            self.winback = None if spend <= 0 else dict(
                spend=spend, pct=float(p.get("discount_pct", 0)),
                months=int(p.get("months", 3)),
                holdout=float(p.get("holdout_pct", 0)))     # share of churners never emailed (a control group)
        elif lever == "stop_winback":
            self.winback = None
        else:
            raise ValueError(f"unknown lever: {lever}")

    def _offer(self, plan, audience, day):
        best = None
        for o in self.offers:
            if o["plan"] not in (plan, "all"):
                continue
            if o["audience"] not in (audience, "both"):
                continue
            if o["until"] is not None and day >= o["until"]:
                continue
            if best is None or o["pct"] > best["pct"]:
                best = o
        return best

    # ------------------------------------------------------------- the day
    def step(self, day: int) -> dict:
        self.day = day
        self._reset_ledger()
        self._scheduled(day)
        self._leads(day)
        self._trial_expiries(day)
        self._renewals(day)
        self._weekly(day)
        self._winback_contacts(day)
        self._update_popularity()
        return self._close_day(day)

    # ------------------------------------------------------------ popularity
    def _best_offer_pct(self, plan, day):
        o = self._offer(plan, "new", day)
        return o["pct"] if o else 0.0

    def popularity_target(self) -> float:
        """Where popularity is heading given today's price, marketing, customers and service."""
        Q = self.p["popularity"]
        share = self.p["funnel"]["plan_pro_share"]
        idx = {pl: self.prices[pl] * (1 - Q["discount_weight"] * self._best_offer_pct(pl, self.day))
                   / self.p["catalog"]["reference"][pl] for pl in ("basic", "pro")}
        value = clip(-math.log((1 - share) * idx["basic"] + share * idx["pro"]), -1.5, 1.5)
        m = self.marketing_spend
        reach = math.tanh(m / Q["marketing_tanh_scale"]) * math.exp(-(m / Q["marketing_overspend_scale"]) ** 2)
        paying = max(self.active_paying, 25)
        wom = math.tanh(self.active_paying / Q["wom_scale_paying"])
        retention = 1.0 - sum(self.churn_hist) / paying
        backlog = self.open_tickets / paying
        z = (Q["b0"] + Q["b_price"] * value + Q["b_marketing"] * reach + Q["b_word_of_mouth"] * wom
             + Q["b_retention"] * (retention - Q["retention_neutral"]) - Q["b_support"] * backlog)
        return 100.0 * sigmoid(z)

    def _update_popularity(self):
        Q = self.p["popularity"]
        self.churn_hist.pop(0)
        self.churn_hist.append(self.ledger["churned_customers"])
        step = Q["rate_per_day"] * (self.popularity_target() - self.pop)
        self.pop = clip(self.pop + clip(step, -Q["max_step_per_day"], Q["max_step_per_day"]), 0.0, 100.0)

    # ----------------------------------------------------------------- leads
    def _lead_rate(self, ch, day):
        L = self.p["leads"]
        pop = self._lead_mult("organic_lead_mult")
        if ch == "organic":
            return L["organic_per_day"] * (1 + L["organic_growth_per_day"] * day) * pop
        if ch == "content":
            return L["content_per_day"] * (1 + L["content_growth_per_day"] * day) * pop
        if ch == "paid_ads":
            s = self.marketing_spend
            if s <= 0:
                return 0.0
            # rises with spend, flattens, then FALLS: a bell curve in leads per day
            return (L["paid_leads_coeff"] * (s ** L["paid_leads_exp"])
                    * math.exp(-s / L["paid_saturation_spend"]) * self._lead_mult("paid_lead_mult"))
        return L["referral_per_active_paying_per_day"] * self.active_paying * pop

    def _leads(self, day):
        self.ledger["marketing_spend"] = self.marketing_spend
        slots = self.p["leads"]["slots"]
        for ch in CHANNELS:
            n = slots[ch]
            prob = min(self._lead_rate(ch, day) / n, 0.95)
            base = self._slot_offset[ch]
            for k in range(n):
                cid = day * self._slots_total + base + k + 1
                if self.rng.u(cid, day, P.ARRIVE) < prob:
                    self._new_lead(cid, ch, day)

    def _new_lead(self, cid, ch, day):
        E = self.p["engagement"]
        F = self.p["funnel"]
        mu = clip(E["mu_mean"] + E["mu_sd"] * self.rng.normal(cid, day, P.MU), 0.05, 0.95)
        frailty = self.p["churn"]["frailty_sd"] * self.rng.normal(cid, day, P.FRAIL)
        autopay = self.rng.u(cid, day, P.AUTOPAY) < F["autopay_share"]
        plan = "pro" if self.rng.u(cid, day, P.PLAN) < F["plan_pro_share"] else "basic"
        wtp_z = self.rng.normal(cid, day, P.WTP)
        qual = 0.0
        if ch == "paid_ads" and self.marketing_spend > 0:
            qual = -F["paid_quality_penalty"] * math.log(1 + self.marketing_spend / F["paid_quality_scale"])
        c = Customer(cid, ch, autopay, frailty, mu, plan, wtp_z, qual)
        self.ledger["leads"] += 1
        self.emit(cid, "lead_created", dict(channel=ch, plan_intent=plan, autopay=autopay))

        if self.trial_active(day):
            if self.rng.u(cid, day, P.TRIAL_START) < F["trial_start_prob"] * self._lead_mult("trial_start_mult"):
                self.customers[cid] = c
                c.state = "trial"
                end = day + self.p["sim"]["trial_days"]
                self.trial_ends[end].append(cid)
                self.active_trials += 1
                self.weekly[cid % 7][cid] = None
                self.ledger["trials_started"] += 1
                self.emit(cid, "trial_started", dict(plan=plan, channel=ch))
        else:
            z = F["direct_logit0"] + self._signup_terms(c, plan, day)
            if self.rng.u(cid, day, P.DIRECT) < sigmoid(z):
                self.customers[cid] = c
                self._start_paying(c, day, "direct")

    def _signup_terms(self, c, plan, day):
        F = self.p["funnel"]
        offer = self._offer(plan, "new", day)
        pct = offer["pct"] if offer else 0.0
        ask = self.prices[plan] * (1 - pct)                 # what they would actually pay
        return (F["channel_effect"][c.channel] + c.qual
                + F["engagement_effect"] * (c.e - 0.5)
                + F["wtp_effect"] * math.log(self._wtp(c, plan) / ask)   # is it worth it to them?
                + F["discount_effect"] * pct)

    # ----------------------------------------------------------- trial ends
    def _trial_expiries(self, day):
        for cid in self.trial_ends.pop(day, []):
            c = self.customers[cid]
            if c.state != "trial":
                continue
            self.active_trials -= 1
            z = self.p["funnel"]["convert_logit0"] + self._signup_terms(c, c.plan_intent, day)
            if self.rng.u(cid, day, P.CONVERT) < sigmoid(z):
                self._start_paying(c, day, "trial_conversion")
            else:
                c.state = "lost"
                self.weekly[cid % 7].pop(cid, None)
                self.emit(cid, "trial_expired", dict(plan=c.plan_intent))

    # ------------------------------------------------------- paying lifecycle
    def _start_paying(self, c, day, source, plan=None, pct=None, months=None):
        plan = plan or c.plan_intent
        if pct is None:
            offer = self._offer(plan, "new", day)
            pct = offer["pct"] if offer else 0.0
            months = offer["months"] if offer else 0
        cycle = self.p["sim"]["billing_cycle_days"]
        c.plan = plan
        c.list_price = self.prices[plan]
        c.discount_pct = pct
        c.discount_until = day + months * cycle if pct > 0 else None
        c.mrr = round(c.list_price * (1 - pct), 2)
        c.state = "paying"
        c.renewals = 0
        c.next_bill = day + cycle
        self.bills[c.next_bill].append(c.id)
        self.weekly[c.id % 7][c.id] = None

        self.emit(c.id, "subscription_started", dict(
            plan=plan, source=source, mrr_before=0.0, mrr_after=c.mrr,
            list_price=c.list_price, discount_pct=pct))
        self._collect(c, c.mrr, 1, "first_charge")

        self.active_paying += 1
        self.mrr_total += c.mrr
        if c.ever_churned:
            self.ledger["reactivation_mrr"] += c.mrr
            self.ledger["reactivated_customers"] += 1
        else:
            self.ledger["new_mrr"] += c.mrr
            self.ledger["new_customers"] += 1

    def _collect(self, c, amount, attempt, kind):
        self.emit(c.id, "payment_succeeded", dict(amount=amount, attempt=attempt, kind=kind))
        self.ledger["revenue_collected"] += amount
        self.ledger["payments"] += 1

    def _churn(self, c, day, reason):
        self.emit(c.id, "subscription_churned", dict(
            plan=c.plan, reason=reason, mrr_before=c.mrr, mrr_after=0.0))
        self.ledger["churn_mrr"] += c.mrr
        self.ledger["churned_customers"] += 1
        self.mrr_total -= c.mrr
        self.active_paying -= 1
        c.mrr = 0.0
        c.state = "churned"
        c.churn_day = day
        c.churn_reason = reason
        c.ever_churned = True
        c.hold = None
        c.retry = None
        self.weekly[c.id % 7].pop(c.id, None)
        self.churned_pool[c.id] = None
        self._plan_organic_return(c, day, reason)

    def _plan_organic_return(self, c, day, reason):
        """One 'should I go back?' moment per churn, some days later (no email involved)."""
        O = self.p["organic_return"]
        med = O["involuntary_median_days"] if reason == "involuntary" else O["voluntary_median_days"]
        z = self.rng.normal(c.id, day, P.ORG_WHEN)
        delay = int(round(med * math.exp(O["delay_sigma"] * z)))
        delay = max(2, min(O["max_delay_days"], delay))
        self.org_ret[day + delay].append(c.id)

    def _organic_return(self, c, day):
        if c.state != "churned":            # a win-back email already brought them back
            return
        O = self.p["organic_return"]
        invol = c.churn_reason == "involuntary"
        z = (O["logit0"]
             + (O["involuntary_effect"] if invol else 0.0)
             + O["wtp_effect"] * math.log(self._wtp(c, c.plan) / self.prices[c.plan])
             + O["engagement_effect"] * (c.e - 0.5)
             + O["popularity_effect"] * (self._x() - 0.5)
             - O["repeat_penalty"] * c.returns)
        if self.rng.u(c.id, day, P.ORG_DEC) < sigmoid(z):
            c.returns += 1
            self.churned_pool.pop(c.id, None)
            self._start_paying(c, day, "organic_return", plan=c.plan, pct=0.0, months=0)

    def _renewals(self, day):
        H = self.p["churn"]
        cycle = self.p["sim"]["billing_cycle_days"]
        for cid in self.bills.pop(day, []):
            c = self.customers[cid]
            if c.state != "paying":
                continue
            c.renewals += 1
            expired = c.discount_until is not None and day >= c.discount_until
            pct_now = 0.0 if expired else c.discount_pct
            new_list = self.prices[c.plan]
            prop_mrr = round(new_list * (1 - pct_now), 2)

            # ---- voluntary churn decision (sees the price it is about to pay)
            z = (H["logit0"]
                 + H["early_bump"] * math.exp(-(c.renewals - 1) / H["early_decay_cycles"])
                 + H["engagement_effect"] * (c.e - 0.5)
                 + (H["pro_plan"] if c.plan == "pro" else 0.0)
                 + H["channel_effect"][c.channel]
                 + (H["autopay_effect"] if c.autopay else 0.0)
                 + H["wtp_effect"] * math.log(prop_mrr / self._wtp(c, c.plan))
                 - self.p["popularity"]["churn_effect"] * (self._x() - 0.5)
                 + H["price_hike_shock"] * max(0.0, math.log(prop_mrr / c.mrr))
                 + (H["discount_expiry_shock"] if expired else 0.0)
                 + c.frailty)
            if c.ticket is not None and (day - c.ticket[1]) >= H["unresolved_ticket_days"]:
                z += H["unresolved_ticket_effect"]
            if self.rng.u(cid, day, P.CHURN) < sigmoid(z):
                self._churn(c, day, "voluntary")
                continue

            # ---- plan switch, then repricing
            S = self.p["plan_switch"]
            target_plan = c.plan
            if c.plan == "basic":
                zz = S["upgrade_logit0"] + S["engagement_effect"] * (c.e - 0.5)
                if self.rng.u(cid, day, P.SWITCH) < sigmoid(zz):
                    target_plan = "pro"
            else:
                zz = S["downgrade_logit0"] - S["engagement_effect"] * (c.e - 0.5)
                if self.rng.u(cid, day, P.SWITCH) < sigmoid(zz):
                    target_plan = "basic"
            new_list = self.prices[target_plan]
            target_mrr = round(new_list * (1 - pct_now), 2)

            if target_plan != c.plan:
                self.emit(cid, "plan_changed", dict(
                    plan_before=c.plan, plan=target_plan,
                    mrr_before=c.mrr, mrr_after=target_mrr))
                self._move_mrr(c, target_mrr)
                c.plan = target_plan
            elif target_mrr != c.mrr:
                reason = "discount_expiry" if (expired and new_list == c.list_price) else "repricing"
                self.emit(cid, "mrr_changed", dict(
                    plan=c.plan, reason=reason,
                    mrr_before=c.mrr, mrr_after=target_mrr,
                    list_price_before=c.list_price, list_price_after=new_list))
                self._move_mrr(c, target_mrr)
            c.list_price = new_list
            if expired:
                c.discount_pct = 0.0
                c.discount_until = None

            # ---- payment
            P_ = self.p["payments"]
            p_fail = P_["fail_base"] + (0.0 if c.autopay else P_["fail_no_autopay_extra"])
            if self.rng.u(cid, day, P.PAYFAIL) < p_fail:
                self.emit(cid, "payment_failed", dict(amount=c.mrr, attempt=1))
                self.ledger["payment_failures"] += 1
                c.retry = [day, 1]
                self.retries[day + P_["retry_offsets_days"][0]].append(cid)
            else:
                self._collect(c, c.mrr, 1, "renewal")
                c.next_bill = day + cycle
                self.bills[c.next_bill].append(cid)

    def _move_mrr(self, c, new_mrr):
        delta = new_mrr - c.mrr
        if delta > 0:
            self.ledger["expansion_mrr"] += delta
        elif delta < 0:
            self.ledger["contraction_mrr"] += delta
        self.mrr_total += delta
        c.mrr = new_mrr

    # ---------------------------------------------------- scheduled callbacks
    def _scheduled(self, day):
        P_ = self.p["payments"]
        cycle = self.p["sim"]["billing_cycle_days"]
        offs = P_["retry_offsets_days"]
        for cid in self.retries.pop(day, []):
            c = self.customers[cid]
            if c.state != "paying" or c.retry is None:
                continue
            due, attempt = c.retry
            attempt += 1
            if self.rng.u(cid, day, P.RETRY + attempt) < P_["retry_success_prob"]:
                self._collect(c, c.mrr, attempt, "retry")
                c.retry = None
                c.next_bill = due + cycle
                self.bills[c.next_bill].append(cid)
            else:
                self.emit(cid, "payment_failed", dict(amount=c.mrr, attempt=attempt))
                self.ledger["payment_failures"] += 1
                if attempt - 1 < len(offs):
                    c.retry = [due, attempt]
                    self.retries[due + offs[attempt - 1]].append(cid)
                else:
                    self._churn(c, day, "involuntary")

        for cid in self.ticket_res.pop(day, []):
            c = self.customers[cid]
            if c.ticket is None:
                continue
            tid, opened, _ = c.ticket
            self.emit(cid, "ticket_resolved", dict(ticket_id=tid, days=day - opened))
            c.ticket = None
            self.open_tickets -= 1

        for cid, pct, months in self.wb_resp.pop(day, []):
            c = self.customers[cid]
            if c.state != "churned":
                continue
            self.churned_pool.pop(cid, None)
            self._start_paying(c, day, "winback", plan=c.plan, pct=pct, months=months)

        for cid in self.org_ret.pop(day, []):
            self._organic_return(self.customers[cid], day)

    # ------------------------------------------- weekly: usage, engagement, tickets
    def _weekly(self, day):
        E = self.p["engagement"]
        T = self.p["support"]
        cats = list(T["categories"].items())
        for cid in list(self.weekly[day % 7].keys()):
            c = self.customers[cid]
            noise = self.rng.normal(cid, day, P.ENG_NOISE)
            if self.rng.u(cid, day, P.ENG_SHOCK) < E["shock_prob_weekly"]:
                c.mu = max(0.05, c.mu - E["shock_size"])
            c.e = clip(c.e + E["reversion"] * (c.mu - c.e) + E["noise_sd"] * noise, 0.02, 0.98)

            plan = c.plan
            lam = E["sessions_per_week_at_e1"] * c.e * (E["pro_session_multiplier"] if plan == "pro" else 1.0)
            self.emit(cid, "usage_week", dict(sessions=self.rng.poisson(lam, cid, day, P.USAGE)))

            if c.ticket is None:
                pt = T["ticket_weekly_base"] + T["ticket_weekly_disengaged"] * (1 - c.e)
                if self.rng.u(cid, day, P.TICKET) < pt:
                    r = self.rng.u(cid, day, P.TICKET_CAT)
                    acc, cat = 0.0, cats[-1][0]
                    for name, w in cats:
                        acc += w
                        if r < acc:
                            cat = name
                            break
                    rd = max(1, int(round(math.exp(
                        math.log(T["resolve_days_median"])
                        + T["resolve_days_sigma"] * self.rng.normal(cid, day, P.TICKET_RES)))))
                    tid = f"{cid}-{day}"
                    c.ticket = [tid, day, day + rd]
                    self.ticket_res[day + rd].append(cid)
                    self.ledger["tickets_opened"] += 1
                    self.open_tickets += 1
                    self.emit(cid, "ticket_opened", dict(ticket_id=tid, category=cat))

    # ------------------------------------------------------------- win-back
    def _winback_contacts(self, day):
        wb = self.winback
        if not wb:
            return
        W = self.p["winback"]
        n = int(wb["spend"] // W["cost_per_email"])
        if n <= 0:
            return
        elig = []
        for cid in self.churned_pool:
            c = self.customers[cid]
            if day - c.churn_day > W["eligible_window_days"]:
                continue
            if c.last_contact is not None and day - c.last_contact < W["cooldown_days"]:
                continue
            if c.wb_emails >= W["max_emails"]:          # unsubscribed
                continue
            if wb["holdout"] > 0 and c.hold is None:    # first time this churner is reachable: coin flip, logged
                c.hold = self.rng.u(cid, c.churn_day, P.WB_HOLD) < wb["holdout"]
                if c.hold:
                    self.emit(cid, "winback_holdout", dict(plan=c.plan, discount_pct=wb["pct"]))
            if c.hold:
                continue
            elig.append(cid)
        elig.sort(key=lambda i: self.rng.u(i, day, P.WB_PICK))
        for cid in elig[:n]:
            c = self.customers[cid]
            c.last_contact = day
            c.wb_emails += 1
            self.ledger["winback_spend"] += W["cost_per_email"]
            self.emit(cid, "winback_email_sent", dict(
                cost=W["cost_per_email"], discount_pct=wb["pct"], plan=c.plan))
            invol = c.churn_reason == "involuntary"
            ask = self.prices[c.plan] * (1 - wb["pct"])
            z = (W["logit0"]
                 + W["recency_effect"] * math.exp(-(day - c.churn_day) / 30.0)
                 + W["discount_effect"] * wb["pct"]
                 + (W["involuntary_effect"] if invol else 0.0)
                 # price-driven churners only return if the price now feels worth it;
                 # payment-failure churners left for a reason unrelated to price
                 + (0.0 if invol else W["wtp_effect"] * math.log(self._wtp(c, c.plan) / ask))
                 + W["engagement_effect"] * (c.e - 0.5)
                 - W["fatigue_per_email"] * (c.wb_emails - 1)
                 + W["popularity_effect"] * (self._x() - 0.5))
            if self.rng.u(cid, day, P.WB_RESP) < sigmoid(z):
                lo, hi = W["response_delay_days"]
                delay = lo + int(self.rng.u(cid, day, P.WB_DELAY) * (hi - lo + 1))
                self.wb_resp[day + delay].append((cid, wb["pct"], wb["months"]))

    # -------------------------------------------------------------- close day
    def _close_day(self, day):
        L = self.ledger
        C = self.p["costs"]
        L["day_index"] = day
        L["sim_date"] = self.date_of(day)
        L["active_paying"] = self.active_paying
        L["active_trials"] = self.active_trials
        L["mrr"] = round(self.mrr_total, 2)
        L["popularity"] = round(self.pop, 2)
        for k in ("new_mrr", "reactivation_mrr", "expansion_mrr", "contraction_mrr",
                  "churn_mrr", "revenue_collected", "marketing_spend", "winback_spend"):
            L[k] = round(L[k], 2)
        L["infra_cost"] = round(self.active_paying * C["infra_per_paying_per_day"], 2)
        L["support_cost"] = round(L["tickets_opened"] * C["support_per_ticket"], 2)
        # exact decimal arithmetic: float rounding of x.xx5 ties disagreed with SQL numeric by a cent
        fees = (Decimal(str(L["revenue_collected"])) * Decimal(str(C["payment_fee_pct"]))
                + L["payments"] * Decimal(str(C["payment_fee_fixed"])))
        L["payment_fees"] = float(fees.quantize(Decimal("0.01"), ROUND_HALF_UP))
        return L
