"""
DB-free tests of the simulation engine. Two kinds:
  1. mechanical: determinism, bookkeeping invariants, event continuity
  2. behavioural: each lever moves outcomes in the direction the market model
     says it should (with common random numbers, so comparisons are paired)
"""
import hashlib
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.rng import P, Rng                      # noqa: E402
from engine.run import load_params                 # noqa: E402
from engine.sim import Sim                         # noqa: E402

START = date(2020, 1, 1)


def run(decisions, days=240, seed=7, params=None):
    p = params or load_params()
    sim = Sim(p, seed, START)
    ev, led = [], []
    for d in range(days):
        for (dd, lever, par) in decisions:
            if dd == d:
                sim.apply_decision(d, lever, par)
        led.append(dict(sim.step(d)))
        ev += sim.drain()
    return sim, ev, led


TRIAL_ON = [(0, "trial_campaign", {"enabled": True})]


def digest(events):
    h = hashlib.sha256()
    for e in events:
        h.update(json.dumps([e[0], str(e[1]), e[2], e[3], e[4]], sort_keys=True).encode())
    return h.hexdigest()


# ------------------------------------------------------------- mechanical
def test_rng_is_pure_and_uniform():
    r = Rng(1)
    assert r.u(5, 3, P.CHURN) == r.u(5, 3, P.CHURN)
    assert r.u(5, 3, P.CHURN) != r.u(5, 3, P.CONVERT)
    xs = [r.u(i, 0, P.ARRIVE) for i in range(20000)]
    assert all(0.0 <= x < 1.0 for x in xs)
    assert abs(sum(xs) / len(xs) - 0.5) < 0.01


def test_same_seed_same_events():
    _, e1, _ = run(TRIAL_ON)
    _, e2, _ = run(TRIAL_ON)
    assert digest(e1) == digest(e2)


def test_different_seed_different_events():
    _, e1, _ = run(TRIAL_ON, seed=1)
    _, e2, _ = run(TRIAL_ON, seed=2)
    assert digest(e1) != digest(e2)


def test_ledger_matches_world_state_and_events():
    sim, ev, led = run(TRIAL_ON + [(60, "winback_campaign", {"daily_spend": 30, "discount_pct": 0.2})], days=300)
    # 1. incremental MRR equals the sum over customers
    assert abs(sim.mrr_total - sum(c.mrr for c in sim.customers.values())) < 0.01
    assert sim.active_paying == sum(1 for c in sim.customers.values() if c.state == "paying")
    # 2. movement ledger columns sum to final MRR
    net = sum(l["new_mrr"] + l["reactivation_mrr"] + l["expansion_mrr"]
              + l["contraction_mrr"] - l["churn_mrr"] for l in led)
    assert abs(net - led[-1]["mrr"]) < 0.05
    # 3. per-customer MRR continuity in the event stream
    last = {}
    for _, _, cid, et, pl in ev:
        if "mrr_before" in pl:
            assert abs(pl["mrr_before"] - last.get(cid, 0.0)) < 0.005, (cid, et)
            last[cid] = pl["mrr_after"]
    # 4. event-derived MRR equals ledger MRR
    assert abs(sum(last.values()) - led[-1]["mrr"]) < 0.05


def test_events_are_ordered_and_unique():
    _, ev, _ = run(TRIAL_ON)
    seqs = [e[0] for e in ev]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)


def test_no_activity_after_churn_until_winback():
    _, ev, _ = run(TRIAL_ON, days=300)
    active = set()
    for _, _, cid, et, pl in ev:
        if et in ("trial_started", "subscription_started"):
            active.add(cid)
        elif et in ("subscription_churned", "trial_expired"):
            active.discard(cid)
        elif et in ("usage_week", "payment_succeeded", "payment_failed"):
            assert cid in active, f"{et} for inactive customer {cid}"


# ------------------------------------------------------------- behavioural
def count(ev, et, **kw):
    return sum(1 for e in ev if e[3] == et and all(e[4].get(k) == v for k, v in kw.items()))


def test_trials_off_means_no_trials():
    _, ev, _ = run([(0, "trial_campaign", {"enabled": False})], days=120)
    assert count(ev, "trial_started") == 0


def test_trial_campaign_brings_in_more_customers_than_none():
    _, on, _ = run(TRIAL_ON, days=180)
    _, off, _ = run([(0, "trial_campaign", {"enabled": False})], days=180)
    assert count(on, "subscription_started") > 2 * count(off, "subscription_started")


def test_discount_raises_conversion():
    _, base, _ = run(TRIAL_ON, days=200)
    _, disc, _ = run(TRIAL_ON + [(0, "offer_discount", {"plan": "all", "pct": 0.4, "audience": "new", "months": 3})],
                     days=200)
    assert count(disc, "subscription_started") > count(base, "subscription_started")


def test_higher_price_lowers_conversion():
    _, base, _ = run(TRIAL_ON, days=200)
    _, hi, _ = run(TRIAL_ON + [(0, "set_price", {"plan": "basic", "price": 20.0})], days=200)
    assert count(hi, "subscription_started", plan="basic") < count(base, "subscription_started", plan="basic")


def test_price_hike_on_existing_customers_triggers_repricing_events():
    _, ev, _ = run(TRIAL_ON + [(120, "set_price", {"plan": "basic", "price": 14.0})], days=240)
    assert count(ev, "mrr_changed", reason="repricing") > 0


def test_winback_only_with_spend_and_costs_money():
    _, none, l0 = run(TRIAL_ON, days=240)
    _, wb, l1 = run(TRIAL_ON + [(90, "winback_campaign", {"daily_spend": 40, "discount_pct": 0.3})], days=240)
    assert count(none, "winback_email_sent") == 0
    assert count(wb, "winback_email_sent") > 0
    assert count(wb, "subscription_started", source="winback") > 0
    assert sum(l["winback_spend"] for l in l1) > 0


def test_common_random_numbers_more_spend_gives_superset_of_paid_leads():
    _, lo, _ = run(TRIAL_ON + [(0, "marketing_spend", {"daily": 40})], days=60)
    _, hi, _ = run(TRIAL_ON + [(0, "marketing_spend", {"daily": 160})], days=60)
    ids_lo = {e[2] for e in lo if e[3] == "lead_created" and e[4]["channel"] == "paid_ads"}
    ids_hi = {e[2] for e in hi if e[3] == "lead_created" and e[4]["channel"] == "paid_ads"}
    assert ids_lo <= ids_hi and len(ids_hi) > len(ids_lo)
    # and a customer present in both keeps the same latent attributes
    a = {e[2]: e[4] for e in lo if e[3] == "lead_created"}
    b = {e[2]: e[4] for e in hi if e[3] == "lead_created"}
    assert all(a[i] == b[i] for i in a if i in b)


def test_unknown_lever_is_rejected():
    sim = Sim(load_params(), 1, START)
    try:
        sim.apply_decision(0, "make_it_rain", {})
    except ValueError:
        return
    raise AssertionError("unknown lever accepted")


# ---------------------------------------------------------------- behaviour model v2
import statistics  # noqa: E402


def led_sum(led, key, a=0, b=None):
    return sum(x[key] for x in led[a:b])


def test_trial_window_opens_and_closes_on_its_dates():
    dec = [(0, "trial_window", {"start": "2020-02-01", "end": "2020-02-29"})]
    _, _, led = run(dec, days=120)
    assert led_sum(led, "trials_started", 0, 31) == 0          # before the window
    assert led_sum(led, "trials_started", 31, 60) > 0          # inside: 1 Feb .. 29 Feb
    assert led_sum(led, "trials_started", 60, 120) == 0        # after it ends, no need to switch off


def test_enabling_trials_creates_more_new_customers():
    _, _, none = run([], days=240)
    _, _, win = run([(0, "trial_window", {"start": "2020-01-01", "end": "2020-12-31"})], days=240)
    assert led_sum(win, "new_customers") > 2 * led_sum(none, "new_customers")


def test_trial_starts_are_random_not_scheduled():
    p = load_params()
    p["popularity"].update(start=50.0, rate_per_day=0.0)       # freeze popularity: stationary arrivals
    _, _, led = run(TRIAL_ON, days=200, params=p)
    xs = [x["trials_started"] for x in led[30:]]
    ratio = statistics.variance(xs) / statistics.mean(xs)
    assert 0.7 < ratio < 1.4, f"variance/mean {ratio:.2f}: Poisson-like arrivals expected (~1)"


def test_drastic_price_rise_stops_signups_and_makes_existing_customers_leave():
    base = TRIAL_ON
    hike = TRIAL_ON + [(150, "set_price", {"plan": "basic", "price": 30.0}),
                       (150, "set_price", {"plan": "pro", "price": 75.0})]
    _, ev0, led0 = run(base, days=240)
    _, ev1, led1 = run(hike, days=240)
    assert led_sum(led1, "new_customers", 150) < 0.3 * led_sum(led0, "new_customers", 150)
    churn0 = led_sum(led0, "churned_customers", 150) / max(led0[149]["active_paying"], 1)
    churn1 = led_sum(led1, "churned_customers", 150) / max(led1[149]["active_paying"], 1)
    assert churn1 > 1.5 * churn0


def test_cheaper_price_brings_more_customers():
    cheap = TRIAL_ON + [(0, "set_price", {"plan": "basic", "price": 6.0}),
                        (0, "set_price", {"plan": "pro", "price": 15.0})]
    _, _, a = run(TRIAL_ON, days=240)
    _, _, b = run(cheap, days=240)
    assert led_sum(b, "new_customers") > 1.5 * led_sum(a, "new_customers")


def test_paid_marketing_is_a_bell_curve():
    def new(spend):
        _, _, led = run(TRIAL_ON + [(0, "marketing_spend", {"daily": spend})], days=270)
        return led_sum(led, "new_customers")
    n0, n80, n500, n4000 = new(0), new(80), new(500), new(4000)
    assert n0 < n80 < n500          # more spend, more customers (up to a point)
    assert n4000 < n500             # way too much spend backfires


def test_popularity_starts_low_and_tracks_price_value():
    _, _, normal = run(TRIAL_ON, days=180)
    cheap = TRIAL_ON + [(0, "set_price", {"plan": "basic", "price": 5.0}),
                        (0, "set_price", {"plan": "pro", "price": 10.0})]
    dear = TRIAL_ON + [(0, "set_price", {"plan": "basic", "price": 18.0}),
                       (0, "set_price", {"plan": "pro", "price": 30.0})]
    _, _, c = run(cheap, days=180)
    _, _, d = run(dear, days=180)
    assert normal[0]["popularity"] < 12                         # unknown at launch
    pops = [x["popularity"] for x in c]
    assert all(b >= a - 0.01 for a, b in zip(pops, pops[1:]))   # a bargain: popularity keeps rising
    assert c[-1]["popularity"] > normal[-1]["popularity"] > d[-1]["popularity"]
    assert all(0 <= x["popularity"] <= 100 for x in c + d + normal)


def test_raising_price_after_a_cheap_period_lowers_popularity_and_raises_churn():
    cheap = [(0, "set_price", {"plan": "basic", "price": 5.0}), (0, "set_price", {"plan": "pro", "price": 10.0})]
    raised = TRIAL_ON + cheap + [(150, "set_price", {"plan": "basic", "price": 18.0}),
                                 (150, "set_price", {"plan": "pro", "price": 30.0})]
    kept = TRIAL_ON + cheap
    _, _, a = run(kept, days=240)
    _, _, b = run(raised, days=240)
    assert min(x["popularity"] for x in b[150:]) < a[149]["popularity"] - 10
    assert led_sum(b, "churned_customers", 150) > 2 * led_sum(a, "churned_customers", 150)


def test_discount_lowers_revenue_per_new_customer_but_wins_more_signups():
    plain = TRIAL_ON
    disc = TRIAL_ON + [(60, "offer_discount", {"plan": "all", "pct": 0.4, "audience": "new", "months": 3})]
    _, _, a = run(plain, days=180)
    _, _, b = run(disc, days=180)
    na, nb = led_sum(a, "new_customers", 60), led_sum(b, "new_customers", 60)
    assert nb > na
    assert led_sum(b, "new_mrr", 60) / nb < led_sum(a, "new_mrr", 60) / na


def test_winback_discount_lifts_response_and_emails_are_capped_per_person():
    def wb(pct):
        _, ev, _ = run(TRIAL_ON + [(120, "winback_campaign", {"daily_spend": 60, "discount_pct": pct, "months": 3})],
                       days=330)
        sent = [e for e in ev if e[3] == "winback_email_sent"]
        won = [e for e in ev if e[3] == "subscription_started" and e[4]["source"] == "winback"]
        per_person = Counter(e[2] for e in sent)
        return len(won) / max(len(sent), 1), max(per_person.values())
    rate0, mx0 = wb(0.0)
    rate50, mx50 = wb(0.5)
    assert rate50 > 1.5 * rate0
    assert max(mx0, mx50) <= load_params()["winback"]["max_emails"]


def test_customers_are_billed_once_per_cycle_not_daily():
    _, ev, _ = run(TRIAL_ON, days=300)
    last, gaps, same_day = {}, [], Counter()
    for e in ev:
        if e[3] == "payment_succeeded":
            d = e[1].toordinal()
            same_day[(e[2], d)] += 1
            if e[2] in last:
                gaps.append(d - last[e[2]])
            last[e[2]] = d
    assert gaps and max(same_day.values()) == 1
    assert min(gaps) >= 23                       # the shortest legit gap: retry on day +7, then the cycle anchored at +30
    assert statistics.median(gaps) == 30


# ------------------------------------------------------------- organic return
def _org(ev):
    return [e for e in ev if e[3] == "subscription_started" and e[4]["source"] == "organic_return"]


def test_organic_return_happens_and_reconciles():
    sim, ev, led = run(TRIAL_ON, days=500)
    org = _org(ev)
    churns = [e for e in ev if e[3] == "subscription_churned"]
    assert len(org) > 0
    assert 0.03 < len(org) / len(churns) < 0.25            # plausible reactivation share
    # every return follows that customer's own churn, with no other start in between
    state = {}
    for e in ev:
        cid, et = e[2], e[3]
        if et == "subscription_started":
            assert state.get(cid) in (None, "churned")
            state[cid] = "paying"
        elif et == "subscription_churned":
            assert state.get(cid) == "paying"
            state[cid] = "churned"
    # the engine ledger counts them as reactivations
    assert sum(r["reactivated_customers"] for r in led) == len(org)


def test_card_problems_come_back_faster_than_chosen_exits():
    _, ev, _ = run(TRIAL_ON, days=730, seed=7)
    last, d = {}, {"voluntary": [], "involuntary": []}
    for e in ev:
        if e[3] == "subscription_churned":
            last[e[2]] = (e[1], e[4]["reason"])
        elif e[3] == "subscription_started" and e[4]["source"] == "organic_return":
            t0, why = last[e[2]]
            d[why].append((e[1] - t0).days)
    med = lambda v: sorted(v)[len(v) // 2]
    assert d["involuntary"] and d["voluntary"]
    assert med(d["involuntary"]) < med(d["voluntary"])


def test_cheaper_price_brings_more_people_back_on_their_own():
    base = run(TRIAL_ON, days=400, seed=11)[1]
    cut = run(TRIAL_ON + [(200, "set_price", {"plan": "basic", "price": 6.0}),
                          (200, "set_price", {"plan": "pro", "price": 15.0})], days=400, seed=11)[1]
    late = lambda ev: sum(1 for e in _org(ev) if e[1] >= date(2020, 1, 1).replace(year=2020) and (e[1] - START).days >= 200)
    assert late(cut) > late(base)


# ------------------------------------------------------------- win-back holdout (control group)
def test_holdout_customers_are_never_emailed_and_are_logged():
    camp = TRIAL_ON + [(100, "winback_campaign", {"daily_spend": 40, "discount_pct": 0.25, "months": 3, "holdout_pct": 0.4})]
    _, ev, _ = run(camp, days=400, seed=5)
    held = {e[2] for e in ev if e[3] == "winback_holdout"}
    mailed = {e[2] for e in ev if e[3] == "winback_email_sent"}
    assert held and mailed
    # one churn can be held out OR emailed, and a held-out churn is never emailed during that churn
    for cid in held:
        ch = sorted(e[1] for e in ev if e[2] == cid and e[3] == "subscription_churned")
        hd = sorted(e[1] for e in ev if e[2] == cid and e[3] == "winback_holdout")
        mails = [e[1] for e in ev if e[2] == cid and e[3] == "winback_email_sent"]
        assert not [m for m in mails if hd[0] <= m]            # nothing after the holdout flip (same churn)
    share = len(held) / (len(held) + len(mailed - held))
    assert 0.25 < share < 0.55                                  # about the requested 40%


def test_no_holdout_means_no_holdout_events_and_unchanged_run():
    camp = TRIAL_ON + [(100, "winback_campaign", {"daily_spend": 40, "discount_pct": 0.25, "months": 3})]
    _, ev, _ = run(camp, days=300, seed=5)
    assert not [e for e in ev if e[3] == "winback_holdout"]
