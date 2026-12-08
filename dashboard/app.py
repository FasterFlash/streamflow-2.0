"""StreamFlow CEO dashboard: live view + action console (levers write to bronze.decisions).

Look and feel lives in theme.py (light, ocean palette, one colour per tab). This file is layout and logic.
"""
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import altair as alt
import pandas as pd
import streamlit as st

import data
import predict as PR
import theme as T
from engine.run import load_params
from theme import BLUE, CORAL, INDIGO, MOSS, SAND, TEAL, money

st.set_page_config(page_title="StreamFlow", page_icon="\U0001F30A", layout="wide")

try:
    data.ensure_schema()
except Exception as e:          # database not reachable
    st.error(f"Cannot reach Postgres: {e}\n\nStart it with `docker compose up -d`.")
    st.stop()

T.inject_css()
T.brand()

START_DOMAIN = ["2020-01-01", "2021-12-31"]


# ---------------------------------------------------------------- run selection
# Fresh by default: only live runs are listed; backfilled history is opt-in.
if "_pending_run" in st.session_state:                 # set by the launch form
    st.session_state["run_id"] = st.session_state.pop("_pending_run")
    st.session_state["launching"] = False

show_archived = st.sidebar.checkbox("Show archived runs", value=False,
                                    help="Backfilled 730-day runs and old test runs.")
runs = data.list_runs()
if not show_archived and len(runs):
    runs = runs[runs["run_id"].str.startswith("live_")]
ids = list(runs["run_id"]) if len(runs) else []
info = {r.run_id: f"{r.run_id}  [{r.status}]" for r in runs.itertuples()}

if ids and "run_id" not in st.session_state:           # reopen onto a run that is still going
    live = runs[runs["status"].isin(["running", "paused"])]
    if len(live):
        st.session_state["run_id"] = live.iloc[0]["run_id"]
if st.session_state.get("run_id") not in ids:
    st.session_state.pop("run_id", None)

run_id = None
if ids:      # nothing selected (index=None) means the launch screen: a fresh product
    run_id = st.sidebar.selectbox("Open a run", ids, index=None, key="run_id",
                                  placeholder="(none: launch a new product)",
                                  format_func=lambda i: info[i])
if st.sidebar.button("+ New product launch", use_container_width=True):
    st.session_state["launching"] = True

launching = st.session_state.get("launching", False)

if run_id and not launching:
    c1, c2, c3 = st.sidebar.columns(3)
    if c1.button("Pause", use_container_width=True):
        data.set_status(run_id, "paused")
    if c2.button("Resume", use_container_width=True):
        data.set_status(run_id, "running")
    if c3.button("Stop", use_container_width=True):
        data.set_status(run_id, "stopped")

st.sidebar.divider()
auto_gold = st.sidebar.checkbox("Auto-refresh dbt gold each sim-month", value=True)
if st.sidebar.button("Refresh dbt gold now", use_container_width=True):
    data.refresh_gold()
if data.dbt_running():
    st.sidebar.caption("dbt running...")
elif data.dbt_last_exit() not in (None, 0):
    st.sidebar.error("last dbt run failed, see dbt_refresh.log")

with st.sidebar.expander("Reset"):
    st.caption("Deletes every run, decision and dbt table. Back to an empty database.")
    sure = st.checkbox("I understand, delete everything")
    if st.button("Wipe all data", disabled=not sure):
        data.wipe_all()
        for k in ("run_id", "_pending_run", "launching"):
            st.session_state.pop(k, None)
        st.rerun()


# ---------------------------------------------------------------- launch screen
if launching:
    P = load_params()
    if st.button("← Cancel"):
        st.session_state["launching"] = False
        st.rerun()
    T.hero("overview", "Launch your product",
           "Day 0 is 1 Jan 2020. No customers, no history. Set how you open the business; every later change is "
           "a decision you make from the Actions tab.", ["Starting from nothing"])
    with st.form("launch"):
        st.markdown('<div class="sf-ft">Opening position</div><div class="sf-fd">Prices and marketing you start with. '
                    'You can change all of them later.</div>', unsafe_allow_html=True)
        a, b, c = st.columns(3)
        basic = a.number_input("Basic price ($/month)", 1.0, 200.0,
                               float(P["catalog"]["list"]["basic"]), 1.0)
        pro = b.number_input("Pro price ($/month)", 1.0, 200.0,
                             float(P["catalog"]["list"]["pro"]), 1.0)
        mkt = c.number_input("Paid marketing ($/day)", 0.0, 5000.0,
                             float(P["leads"]["baseline_marketing_spend_per_day"]), 10.0)
        d1, d2 = st.columns(2)
        cash0 = d1.number_input("Starting cash ($)", 0.0, 1_000_000.0,
                                float(P["finance"]["starting_cash"]), 1000.0)
        trial_days = d2.number_input("Free-trial campaign at launch: first N days (0 = no trials)",
                                     0, 365, 30, 1,
                                     help="Trials are a date window. After it ends they stop by themselves.")
        e1, e2 = st.columns(2)
        spd = e1.selectbox("Clock", [10.0, 2.0, 0.5], format_func=lambda s: f"{s:g} s per sim-day"
                           + ("  (5 min = 30 days)" if s == 10 else ""))
        bk = e2.checkbox("Game over if cash runs out (bankruptcy)", value=False,
                         help="Off: cash may go negative and the run continues so you can see the damage.")
        with st.expander("Advanced: replay a scripted policy instead"):
            pol = st.selectbox("Scripted policy", ["none", "story", "baseline"],
                               help="none = you decide everything.")
        go = st.form_submit_button("Launch product", type="primary")
    if go:
        init = [{"lever": "marketing_spend", "params": {"daily": mkt}, "note": "launch"}]
        if trial_days > 0:
            start0 = P["run"]["start_date"]
            end0 = start0 + timedelta(days=int(trial_days) - 1)
            init.append({"lever": "trial_window",
                         "params": {"start": str(start0), "end": str(end0)}, "note": "launch"})
        for plan, price in (("basic", basic), ("pro", pro)):
            if price != float(P["catalog"]["list"][plan]):
                init.append({"lever": "set_price", "params": {"plan": plan, "price": price},
                             "note": "launch"})
        new_id = data.start_live_run(pol, spd, initial=init, starting_cash=cash0, bankruptcy=bk)
        for _ in range(40):                              # wait for the engine to register the run
            if (data.list_runs()["run_id"] == new_id).any():
                break
            time.sleep(0.25)
        st.session_state["_pending_run"] = new_id
        st.rerun()
    st.stop()


# ---------------------------------------------------------------- empty dashboard
def blank_card(key, title, sub, y_title, y_domain=(0, 100)):
    blank = pd.DataFrame({"d": pd.to_datetime([]), "v": pd.Series([], dtype=float)})
    c = T.card(key, title, sub)
    ch = alt.Chart(blank).mark_line().encode(
        x=alt.X("d:T", title="Simulated date", scale=alt.Scale(domain=START_DOMAIN),
                axis=alt.Axis(format="%b %Y", tickCount=7)),
        y=alt.Y("v:Q", title=y_title, scale=alt.Scale(domain=list(y_domain))))
    c.altair_chart(T.style(ch, 250), width="stretch")


if run_id is None:
    T.hero("overview", "Nothing has launched yet",
           "No product, no customers, nothing recorded. Click below to open the business on 1 Jan 2020 and "
           "watch these charts fill as it runs.", ["Empty database"])
    if st.button("+ New product launch", type="primary", key="cta"):
        st.session_state["launching"] = True
        st.rerun()
    T.kpis([(n, "–", None, None, None) for n in
            ["MRR", "Paying customers", "In free trial", "Lost (last 30d)", "Cash balance", "Popularity"]])
    a, b = st.columns(2, gap="medium")
    with a:
        blank_card("e1", "Monthly recurring revenue", "Subscription revenue billed each month.", "MRR ($ per month)")
    with b:
        blank_card("e2", "Customers", "Paying and in free trial.", "Customers (count)")
    a, b = st.columns(2, gap="medium")
    with a:
        blank_card("e3", "Daily cash in vs cash out", "Revenue collected against all costs.", "Cash flow ($ per day)")
    with b:
        blank_card("e4", "Cash balance", "Starting cash plus profit so far.", "Cash ($)")
    st.stop()


# ---------------------------------------------------------------- overview tab
def overview_tab():
    @st.fragment(run_every=2)
    def live_panel():
        s = data.run_state(run_id)
        L = data.ledger(run_id)
        if L.empty:
            st.info("Waiting for the first simulated day...")
            return
        last = L.iloc[-1]
        if s.get("status") == "bankrupt":
            T.pill("BANKRUPT: cash ran out and this run has ended.", "bad")
        day_no = int(last["day_index"]) + 1
        T.hero("overview", f"{pd.Timestamp(last['sim_date']):%d %B %Y}",
               "The business at a glance: revenue, customers, cash and the brand's pull. Dashed lines mark the "
               "decisions you applied.",
               [f"run:{s.get('status', '?')}", f"Day {day_no} of 730", run_id])

        L = L.assign(
            cost=L[["marketing_spend", "winback_spend", "infra_cost", "support_cost",
                    "payment_fees"]].sum(axis=1))
        L["profit"] = L["revenue_collected"] - L["cost"]
        start_cash = float(data.run_params(run_id)["finance"]["starting_cash"])
        L["cash"] = start_cash + L["profit"].cumsum()
        burn = L["profit"].tail(30).mean()
        runway = f"{L['cash'].iloc[-1] / -burn:,.0f} days" if burn < 0 and L["cash"].iloc[-1] > 0 else (
            "cash is negative" if L["cash"].iloc[-1] <= 0 else "profitable")
        L["popularity"] = L["popularity"].astype(float).fillna(0.0)
        L["new_per_day_7d"] = (L["new_customers"] + L["reactivated_customers"]).rolling(7, min_periods=1).mean()
        L["churn_per_day_7d"] = L["churned_customers"].rolling(7, min_periods=1).mean()
        prev = L.iloc[-31] if len(L) > 30 else L.iloc[0]
        d_mrr = last["mrr"] - prev["mrr"]
        d_pay = int(last["active_paying"] - prev["active_paying"])
        pop_now = float(L["popularity"].iloc[-1])
        d_pop = pop_now - float(L["popularity"].iloc[-8 if len(L) > 7 else 0])
        sgn = lambda v: "up" if v > 0 else ("down" if v < 0 else "flat")
        T.kpis([
            ("MRR", money(last["mrr"]), f"{d_mrr:+,.0f} vs 30 days ago", sgn(d_mrr), None),
            ("Paying customers", f"{int(last['active_paying']):,}", f"{d_pay:+d} vs 30 days ago", sgn(d_pay), None),
            ("In free trial", f"{int(last['active_trials']):,}", None, None, None),
            ("Lost, last 30 days", f"{int(L.tail(30)['churned_customers'].sum()):,}", None, None, None),
            ("Cash balance", money(L['cash'].iloc[-1]), f"runway: {runway}", "flat",
             "Starting cash + collected revenue - marketing, win-back, infra, support, payment fees. "
             "Runway uses the last 30 days of profit."),
            ("Popularity (0-100)", f"{pop_now:.0f}", f"{d_pop:+.1f} this week", sgn(d_pop),
             "Brand strength. Rises with good value for money, sensible marketing, happy customers spreading "
             "the word and low churn. Falls with high prices, churn spikes and wasteful marketing."),
        ])

        h = 250
        a, b = st.columns(2, gap="medium")
        with a:
            c = T.card("ov_mrr", "Monthly recurring revenue",
                       "Recurring price currently charged, net of discounts. Dashed lines = decisions you applied.")
            extra = None
            dd = data.decisions(run_id)
            if len(dd):
                dd = dd[dd["applied_date"].notna() & (dd["note"].fillna("") != "launch")]
            if len(dd):
                dd = dd.assign(applied_date=pd.to_datetime(dd["applied_date"]), label=dd["lever"],
                               note=dd["note"].fillna(""))
                extra = alt.Chart(dd).mark_rule(color=T.FAINT, strokeDash=[4, 4]).encode(
                    x="applied_date:T", tooltip=[alt.Tooltip("applied_date:T", title="Applied", format="%d %b %Y"),
                                                 alt.Tooltip("label:N", title="Decision"),
                                                 alt.Tooltip("note:N", title="Note")])
            c.altair_chart(T.lines(L, "sim_date", {"mrr": "MRR"}, [BLUE], y_title="MRR ($ per month)", kind="usd",
                                   h=h, extra=extra), width="stretch")
        with b:
            c = T.card("ov_cust", "Customers", "Paying subscribers and people currently in a free trial.")
            c.altair_chart(T.lines(L, "sim_date", {"active_paying": "Paying", "active_trials": "In free trial"},
                                   [BLUE, SAND], y_title="Customers (count)", h=h), width="stretch")

        a, b = st.columns(2, gap="medium")
        with a:
            c = T.card("ov_flow", "Daily cash in vs cash out",
                       "Revenue collected each day against all costs (marketing, win-back, infra, support, fees).")
            c.altair_chart(T.lines(L, "sim_date", {"revenue_collected": "Revenue collected", "cost": "Costs"},
                                   [BLUE, CORAL], y_title="Cash flow ($ per day)", kind="usd", h=h), width="stretch")
        with b:
            c = T.card("ov_cash", "Cash balance", "Starting cash plus profit so far. It can go negative.")
            c.altair_chart(T.lines(L, "sim_date", {"cash": "Cash balance"}, [TEAL], y_title="Cash ($)",
                                   kind="usd", area=True, h=h), width="stretch")

        a, b = st.columns(2, gap="medium")
        with a:
            c = T.card("ov_pop", "Popularity score", "The brand's pull, from 0 (unknown) to 100 (everyone's first choice).")
            c.altair_chart(T.lines(L, "sim_date", {"popularity": "Popularity"}, [INDIGO],
                                   y_title="Popularity (score, 0-100)", kind="count", domain=[0, 100], h=h),
                           width="stretch")
        with b:
            c = T.card("ov_nl", "New paying customers vs customers lost",
                       "Per day, smoothed over 7 days. New includes won-back customers.")
            c.altair_chart(T.lines(L, "sim_date", {"new_per_day_7d": "New + won back", "churn_per_day_7d": "Lost"},
                                   [BLUE, CORAL], y_title="Customers per day (7-day average)", kind="dec", h=h),
                           width="stretch")

        # auto-refresh gold when a new sim-month has completed
        if auto_gold and s.get("status") == "running":
            cur_month = pd.Timestamp(last["sim_date"]).to_period("M")
            G = data.gold("gold_mrr_bridge_monthly", run_id)
            gold_last = pd.Timestamp(G["month_start"].max()).to_period("M") if len(G) else None
            if cur_month > pd.Period("2000-01", "M") and (gold_last is None or gold_last < cur_month):
                if data.refresh_gold():
                    st.toast("Refreshing dbt gold...")

    live_panel()

    # ---------------------------------------------------------------- dbt panel
    T.section("Monthly story", "rebuilt by dbt from the event log")
    bridge = data.gold("gold_mrr_bridge_monthly", run_id)
    if bridge.empty:
        st.info("No dbt gold data for this run yet. It refreshes after each completed sim-month, "
                "or click 'Refresh dbt gold now' in the sidebar.")
        return

    rec = data.gold("gold_reconciliation", run_id)
    if len(rec):
        worst = max(rec[["mrr_diff_bridge", "mrr_diff_state", "cash_diff"]].abs().max().max(),
                    rec["customers_diff"].abs().max())
        T.pill(f"Reconciliation vs engine ledger: {'all months match exactly' if worst == 0 else f'MAX DIFF {worst}'}"
               f"  ({len(rec)} month-ends checked, gold as of {pd.Timestamp(bridge['month_start'].max()):%b %Y}). "
               "The latest month may be partial while the run is in progress.", "ok" if worst == 0 else "bad")

    bridge["month"] = pd.to_datetime(bridge["month_start"])
    for col in ("new_mrr", "reactivation_mrr", "expansion_mrr", "contraction_mrr", "churn_mrr", "closing_mrr",
                "quick_ratio"):
        bridge[col] = pd.to_numeric(bridge[col])
    h = 250
    a, b = st.columns(2, gap="medium")
    with a:
        c = T.card("mo_bridge", "MRR bridge: what moved MRR each month",
                   "Gains above the line, losses below. Contraction = downgrades and discounts.")
        parts = {"new_mrr": "New", "reactivation_mrr": "Win-back", "expansion_mrr": "Expansion",
                 "contraction_mrr": "Contraction", "churn_mrr": "Churn"}
        c.altair_chart(T.stacked(bridge, "month", parts, [BLUE, SAND, TEAL, INDIGO, CORAL],
                                 y_title="Change in MRR ($ per month)", h=h), width="stretch")
    with b:
        c = T.card("mo_close", "Closing MRR", "MRR at the end of each month.")
        c.altair_chart(T.lines(bridge, "month", {"closing_mrr": "Closing MRR"}, [BLUE], y_title="MRR ($ per month)",
                               kind="usd", x_title="Month", monthly=True, points=True, h=h), width="stretch")

    conv = data.gold("gold_trial_conversion_monthly", run_id)
    a, b = st.columns(2, gap="medium")
    with a:
        c = T.card("mo_quick", "SaaS quick ratio",
                   "(new + win-back + expansion) / (contraction + churn). Above 1 means growth outpaces losses.")
        c.altair_chart(T.lines(bridge.dropna(subset=["quick_ratio"]), "month", {"quick_ratio": "Quick ratio"},
                               [INDIGO], y_title="Quick ratio (gains / losses)", kind="ratio", x_title="Month",
                               monthly=True, points=True, h=h), width="stretch")
    with b:
        c = T.card("mo_conv", "Trial to paid conversion",
                   "By the month the trial started. Grey bars are too recent to be final.")
        if len(conv):
            conv["month"] = pd.to_datetime(conv["trial_month"])
            conv["conversion_pct"] = pd.to_numeric(conv["conversion_pct"])
            ch = alt.Chart(conv).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=16).encode(
                x=T.xaxis("month", "Month the trial started", True, 700),
                y=alt.Y("conversion_pct:Q", title="Trials that became paying (%)", axis=alt.Axis(format=".0f")),
                color=alt.condition("datum.is_mature", alt.value(BLUE), alt.value("#c4d3de")),
                tooltip=[alt.Tooltip("month:T", title="Month", format="%b %Y"),
                         alt.Tooltip("trials:Q", title="Trials"), alt.Tooltip("converted:Q", title="Converted"),
                         alt.Tooltip("conversion_pct:Q", title="Conversion %", format=".1f"),
                         alt.Tooltip("is_mature:N", title="Final?")])
            c.altair_chart(T.style(ch, h), width="stretch")
        else:
            c.caption("No trial cohorts yet.")

    fun = data.gold("gold_funnel_monthly", run_id)
    coh = data.gold("gold_cohort_retention", run_id)
    a, b = st.columns(2, gap="medium")
    with a:
        c = T.card("mo_funnel", "Funnel by month", "How many people reach each stage every month.")
        if len(fun):
            fun["month"] = pd.to_datetime(fun["month_start"])
            c.altair_chart(T.lines(fun, "month", {"leads": "Leads", "trials_started": "Trials started",
                                                  "trial_conversions": "Trial conversions"},
                                   [TEAL, SAND, INDIGO], y_title="People per month (count)", x_title="Month",
                                   monthly=True, points=True, h=h), width="stretch")
    with b:
        c = T.card("mo_cohort", "Cohort retention",
                   "Share of each signup month still paying, 30-day cycles after their first payment. "
                   "Only cells old enough to be observed.")
        if len(coh):
            coh["cohort"] = pd.to_datetime(coh["cohort_month"])
            coh["retention_pct"] = pd.to_numeric(coh["retention_pct"])
            heat = alt.Chart(coh).mark_rect(stroke="white", strokeWidth=1).encode(
                x=alt.X("cycles_since_first_paid:O", title="30-day cycles since first payment",
                        axis=alt.Axis(labelAngle=0, labelOverlap=True)),
                y=alt.Y("yearmonth(cohort):O", title="Cohort (month of first payment)", sort="descending",
                        axis=alt.Axis(format="%b '%y")),
                color=alt.Color("retention_pct:Q", title="% still paying",
                                scale=alt.Scale(domain=[0, 100], range=["#e8f1fa", BLUE, "#0b3a6b"]),
                                legend=alt.Legend(orient="top", gradientLength=140)),
                tooltip=[alt.Tooltip("cohort:T", title="Cohort", format="%b %Y"),
                         alt.Tooltip("cycles_since_first_paid:O", title="Cycle"),
                         alt.Tooltip("cohort_size:Q", title="Cohort size"),
                         alt.Tooltip("active_customers:Q", title="Still paying"),
                         alt.Tooltip("retention_pct:Q", title="Retained %", format=".1f")])
            c.altair_chart(T.style(heat, h), width="stretch")


# ---------------------------------------------------------------- actions tab
def actions_tab():
    s = data.run_state(run_id)
    live_ok = s.get("status") in ("running", "paused")
    T.hero("actions", "Decision console",
           "Pull a lever and the engine applies it from the next simulated day. Every decision is stored with your note "
           "and shows up as a dashed line on the Overview charts.", [f"run:{s.get('status', '?')}"])
    if not live_ok:
        T.pill(f"This run is {s.get('status')}. Levers are disabled; start a new launch to play.", "info")
    note_help = "Optional: why are you doing this? Stored with the decision."

    @st.fragment(run_every=2)
    def month_and_state():
        L = data.ledger(run_id)
        if L.empty:
            st.info("Waiting for the first simulated day...")
            return
        last = pd.Timestamp(L.iloc[-1]["sim_date"])
        m = L[pd.to_datetime(L["sim_date"]) >= last.replace(day=1)]
        T.section(f"This month so far: {last:%B %Y}", f"day {last.day} of {last.days_in_month}")
        spend = m["marketing_spend"].sum() + m["winback_spend"].sum()
        gained = m["new_customers"].sum() + m["reactivated_customers"].sum()
        T.kpis([
            ("Leads", f"{int(m['leads'].sum()):,}", None, None, None),
            ("Trials started", f"{int(m['trials_started'].sum()):,}", None, None, None),
            ("New customers", f"{int(gained):,}", None, None, "New paying customers this month, including customers won back."),
            ("Marketing spend", money(spend), None, None, "Paid marketing plus win-back emails this month."),
            ("Revenue collected", money(m["revenue_collected"].sum()), None, None, None),
            ("Cost / customer", money(spend / gained) if gained else "n/a", None, None,
             "Cost per new paying customer: (marketing + win-back spend) / (new + reactivated paying customers) this month."),
        ])
        stt = data.lever_state(run_id)
        T.section("Levers in force right now")
        wins = stt["trial_windows"]
        if stt["trial_on"]:
            cur = min((w for w in wins if w[0] <= last.date()), key=lambda w: w[1] or last.date(), default=None)
            label = "ON" + (f" until {cur[1]:%d %b %Y}" if cur and cur[1] else "")
        elif wins:
            nxt = min(wins, key=lambda w: w[0])
            label = f"OFF, next {nxt[0]:%d %b}"
        else:
            label = "OFF"
        wb = stt["winback"]
        T.kpis([
            ("Free trials", label, None, None, None),
            ("Basic / Pro price", f"${stt['prices']['basic']:g} / ${stt['prices']['pro']:g}", None, None, None),
            ("Marketing per day", money(stt["marketing_spend"]), None, None, None),
            ("Discounts live", str(len(stt["offers"])), None, None,
             "; ".join(f"{o['plan']} {o['pct']:.0%} for {o['months']} mo" for o in stt["offers"]) or None),
            ("Win-back", f"${wb['spend']:g}/day, {wb['pct']:.0%} off" if wb else "OFF", None, None, None),
        ], small=True)
        pend = data.q("select count(*) n from bronze.decisions where run_id=%s and applied_date is null "
                      "and effective_date is null", (run_id,))
        if int(pend.iloc[0]["n"]):
            T.pill(f"{int(pend.iloc[0]['n'])} decision(s) queued, applied at the next sim day.", "info")

    month_and_state()
    T.section("Decisions", "each card is one lever")
    stt = data.lever_state(run_id)

    def send(lever, params, note):
        try:
            data.add_decision(run_id, lever, params, note)
            st.toast(f"Queued: {lever}. It takes effect on the next sim day.")
        except ValueError as e:
            st.error(str(e))

    def head(title, desc):
        st.markdown(f'<div class="sf-ft">{T.esc(title)}</div><div class="sf-fd">{T.esc(desc)}</div>',
                    unsafe_allow_html=True)

    c1, c2, c3 = st.columns(3, gap="medium")
    with c1.form("f_trial"):
        head("Free-trial campaign",
             "Trials run between two dates and stop on their own. More trials means more new customers.")
        run0 = pd.Timestamp(load_params()["run"]["start_date"]).date()
        today = pd.Timestamp(s["sim_date"]).date() if s.get("sim_date") is not None else run0
        hi = run0 + timedelta(days=729)
        cur = st.session_state.get("trial_rng")
        if not cur or cur[0] < run0 or cur[1] > hi or cur[0] > cur[1]:     # first visit, or left over from another run
            lo_d = min(today + timedelta(days=1), hi)
            st.session_state["trial_rng"] = (lo_d, min(today + timedelta(days=30), hi))
        rng = st.slider("Trials run from ... to", min_value=run0, max_value=hi,
                        step=timedelta(days=1), format="DD MMM YYYY", key="trial_rng")
        n = st.text_input("Note", key="n1", help=note_help)
        a, b = st.columns(2)
        go = a.form_submit_button("Schedule", disabled=not live_ok, use_container_width=True)
        stop = b.form_submit_button("Stop now", disabled=not live_ok, use_container_width=True)
        if go:
            send("trial_window", {"start": rng[0].isoformat(), "end": rng[1].isoformat()}, n)
        if stop:
            send("trial_campaign", {"enabled": False}, n)
    with c2.form("f_price"):
        head("Price catalog",
             "People decide by what it is worth to them. Much dearer: few sign up and some leave. Cheaper: more join. "
             "Price also moves popularity.")
        x, y = st.columns(2)
        pb = x.number_input("Basic ($/month)", 1.0, 200.0, float(stt["prices"]["basic"]), 1.0)
        pp = y.number_input("Pro ($/month)", 1.0, 200.0, float(stt["prices"]["pro"]), 1.0)
        n = st.text_input("Note", key="n2", help=note_help)
        if st.form_submit_button("Apply prices", disabled=not live_ok, use_container_width=True):
            sent = False
            for plan, val in (("basic", pb), ("pro", pp)):
                if val != stt["prices"][plan]:
                    send("set_price", {"plan": plan, "price": val}, n)
                    sent = True
            if not sent:
                st.info("No price changed.")
    with c3.form("f_mkt"):
        head("Paid marketing spend",
             "A bell curve: too little spend finds nobody, a moderate amount works best, and very heavy spend wastes "
             "money and annoys the market.")
        mk = st.number_input("Spend ($ per day)", 0.0, 5000.0, float(stt["marketing_spend"]), 10.0)
        n = st.text_input("Note", key="n3", help=note_help)
        if st.form_submit_button("Apply spend", disabled=not live_ok, use_container_width=True):
            send("marketing_spend", {"daily": mk}, n)

    d1, d2 = st.columns(2, gap="medium")
    with d1.form("f_disc"):
        head("Discount for new signups",
             "Applies to new trial conversions and direct signups. Existing customers are not discounted in this version.")
        x, y = st.columns(2)
        plan = x.selectbox("Plan", ["basic", "pro", "all"])
        pct = y.slider("Discount", 5, 60, 20, 5, format="%d%%")
        x, y = st.columns(2)
        months = x.number_input("Months it lasts per customer", 1, 12, 3)
        days = y.number_input("Offer window in days (0 = until ended)", 0, 365, 0)
        n = st.text_input("Note", key="n4", help=note_help)
        a, b = st.columns(2)
        go = a.form_submit_button("Start discount", disabled=not live_ok, use_container_width=True)
        end = b.form_submit_button("End all discounts", disabled=not live_ok, use_container_width=True)
        if go:
            send("offer_discount", {"plan": plan, "pct": pct / 100, "months": months,
                                    "days": days or None}, n)
        if end:
            send("end_discount", {}, n)
    with d2.form("f_wb"):
        head("Win-back campaign (emails to churned customers)",
             "Price-driven churners need a price that feels worth it; payment-failure churners are warmer. "
             "Up to 3 emails per person, each less welcome.")
        x, y = st.columns(2)
        ws = x.number_input("Budget ($ per day)", 0.0, 2000.0, 40.0, 5.0)
        wp = y.slider("Discount offered", 0, 60, 25, 5, format="%d%%")
        x, y = st.columns(2)
        wm = x.number_input("Months it lasts", 1, 12, 3)
        y.text_input("Cost per email", "$0.40", disabled=True)
        n = st.text_input("Note", key="n5", help=note_help)
        a, b = st.columns(2)
        go = a.form_submit_button("Start / update", disabled=not live_ok, use_container_width=True)
        end = b.form_submit_button("Stop win-back", disabled=not live_ok, use_container_width=True)
        if go:
            send("winback_campaign", {"daily_spend": ws, "discount_pct": wp / 100, "months": wm}, n)
        if end:
            send("stop_winback", {}, n)

    T.section("Decision log", "newest first")
    dec = data.decisions(run_id)
    if len(dec):
        dec["params"] = dec["params"].astype(str)
        st.dataframe(dec.sort_values("decision_id", ascending=False), width="stretch", hide_index=True)
    else:
        st.caption("No decisions yet.")


# ---------------------------------------------------------------- finance & ops tab
def finance_tab():
    T.hero("finance", "Finance and operations",
           "Rebuilt by dbt from events and your decisions, not from the engine ledger. dbt tests check every number "
           "against the ledger. Revenue means cash collected.")
    pnl = data.gold("gold_pnl_monthly", run_id)
    if pnl.empty:
        st.info("No dbt data for this run yet. It appears after the first completed sim-month "
                "(or click 'Refresh dbt gold now').")
        return
    pnl["month"] = pd.to_datetime(pnl["month_start"])
    for c in pnl.columns.drop(["run_id", "month_start", "month"]):
        pnl[c] = pd.to_numeric(pnl[c])
    last = pnl.iloc[-1]
    rw = last["runway_days_at_month_end"]
    T.kpis([
        (f"Revenue, {last['month']:%b %Y}", money(last["revenue"]), None, None, None),
        ("Operating profit", money(last["operating_profit"]), None, None, None),
        ("Gross margin", f"{last['gross_profit'] / last['revenue']:.0%}" if last["revenue"] else "n/a", None, None,
         "(revenue - infra - support - payment fees) / revenue"),
        ("Closing cash", money(last["closing_cash"]), None, None, None),
        ("Runway at month end", f"{rw:,.0f} days" if pd.notna(rw) else "profitable", None, None, None),
    ])
    st.caption("The latest month may be partial while the run is in progress.")
    h = 250
    a, b = st.columns(2, gap="medium")
    with a:
        c = T.card("fi_rc", "Revenue vs total cost", "Cash collected against marketing, win-back, infra, support and fees.")
        d = pnl.assign(total_cost=pnl[["marketing_spend", "winback_spend", "infra_cost",
                                       "support_cost", "payment_fees"]].sum(axis=1))
        c.altair_chart(T.lines(d, "month", {"revenue": "Revenue", "total_cost": "Total cost"}, [MOSS, INDIGO],
                               y_title="Amount ($ per month)", kind="usd", x_title="Month", monthly=True, points=True,
                               h=h), width="stretch")
    with b:
        c = T.card("fi_op", "Operating profit by month", "Revenue less every cost. Bars below zero are losses.")
        c.altair_chart(T.bars(pnl, "month", "operating_profit", y_title="Operating profit ($ per month)", kind="usd",
                              color=MOSS, neg_color=CORAL, h=h), width="stretch")

    a, b = st.columns(2, gap="medium")
    with a:
        c = T.card("fi_cost", "Where the money goes", "Monthly costs by type.")
        names = {"marketing_spend": "Marketing", "winback_spend": "Win-back", "infra_cost": "Infra",
                 "support_cost": "Support", "payment_fees": "Fees"}
        c.altair_chart(T.stacked(pnl, "month", names, [BLUE, SAND, TEAL, INDIGO, CORAL],
                                 y_title="Cost ($ per month)", h=h), width="stretch")
    with b:
        c = T.card("fi_cash", "Closing cash by month", "Bank balance at the end of each month.")
        c.altair_chart(T.lines(pnl, "month", {"closing_cash": "Closing cash"}, [MOSS], y_title="Cash ($)",
                               kind="usd", x_title="Month", monthly=True, points=True, h=h), width="stretch")

    h3 = 220
    T.section("Payments")
    pay = data.gold("gold_payments_monthly", run_id)
    if len(pay):
        pay["month"] = pd.to_datetime(pay["month_start"])
        for c_ in ("failure_rate", "involuntary_churned", "recovered_by_retry", "payment_failures"):
            pay[c_] = pd.to_numeric(pay[c_])
        pay["failure_pct"] = pay["failure_rate"] * 100
        a, b, c3 = st.columns(3, gap="medium")
        with a:
            c = T.card("fi_pf", "Charge failure rate", "Share of first charge attempts that failed.", True)
            c.altair_chart(T.lines(pay, "month", {"failure_pct": "Failure rate"}, [CORAL],
                                   y_title="Failed charges (%)", kind="dec", x_title="Month", monthly=True,
                                   points=True, h=h3), width="stretch")
        with b:
            c = T.card("fi_pr", "Charges rescued by retry", "Failed charges that succeeded on a retry.", True)
            c.altair_chart(T.lines(pay, "month", {"recovered_by_retry": "Rescued"}, [MOSS],
                                   y_title="Rescued charges (count)", x_title="Month", monthly=True,
                                   points=True, h=h3), width="stretch")
        with c3:
            c = T.card("fi_pl", "Customers lost to failed payment", "Churn nobody chose.", True)
            c.altair_chart(T.lines(pay, "month", {"involuntary_churned": "Lost"}, [INDIGO],
                                   y_title="Customers lost (count)", x_title="Month", monthly=True,
                                   points=True, h=h3), width="stretch")

    T.section("Support")
    tk = data.gold("gold_tickets_monthly", run_id)
    if len(tk):
        tk["month"] = pd.to_datetime(tk["month_start"])
        for c_ in ("tickets_per_100_paying", "avg_days_to_resolve", "tickets_opened"):
            tk[c_] = pd.to_numeric(tk[c_])
        a, b, c3 = st.columns(3, gap="medium")
        with a:
            c = T.card("fi_to", "Tickets opened", "Support requests per month.", True)
            c.altair_chart(T.lines(tk, "month", {"tickets_opened": "Tickets"}, [MOSS], y_title="Tickets (count)",
                                   x_title="Month", monthly=True, points=True, h=h3), width="stretch")
        with b:
            c = T.card("fi_tp", "Tickets per 100 paying customers", "Support load relative to the customer base.", True)
            c.altair_chart(T.lines(tk, "month", {"tickets_per_100_paying": "Tickets per 100"}, [INDIGO],
                                   y_title="Tickets per 100 customers", kind="dec", x_title="Month", monthly=True,
                                   points=True, h=h3), width="stretch")
        with c3:
            c = T.card("fi_td", "Average days to resolve", "How long a ticket stays open.", True)
            c.altair_chart(T.lines(tk.dropna(subset=["avg_days_to_resolve"]), "month",
                                   {"avg_days_to_resolve": "Days to resolve"}, [MOSS],
                                   y_title="Days to resolve (average)", kind="dec", x_title="Month", monthly=True,
                                   points=True, h=h3), width="stretch")

    T.section("Win-back: did it pay for itself?")
    wb = data.gold("gold_winback_monthly", run_id)
    if wb.empty:
        st.caption("No win-back activity yet.")
    else:
        cum = wb.iloc[-1]
        T.kpis([
            ("Spent so far", money(float(cum["cum_spend"])), None, None, None),
            ("Customers won back", f"{int(cum['cum_reactivations']):,}", None, None, None),
            ("Cost per win-back", money(float(cum["cum_cost_per_reactivation"]))
             if pd.notna(cum["cum_cost_per_reactivation"]) else "n/a", None, None, None),
            ("Payback (months)", f"{float(cum['cum_payback_months']):.1f}"
             if pd.notna(cum["cum_payback_months"]) else "n/a", None, None,
             "cumulative win-back spend / MRR regained. Optimistic: it counts every won-back customer as extra "
             "and ignores that some churn again."),
        ])
        show = wb[["month_start", "emails_sent", "spend", "reactivations", "reactivated_mrr"]].rename(columns={
            "month_start": "Month", "emails_sent": "Emails sent", "spend": "Spend ($)",
            "reactivations": "Customers won back", "reactivated_mrr": "MRR regained ($)"})
        st.dataframe(show, width="stretch", hide_index=True)


# ---------------------------------------------------------------- analysis tab
def _wavg(df, val, w):
    d = df.dropna(subset=[val])
    return (d[val] * d[w]).sum() / d[w].sum() if len(d) and d[w].sum() else float("nan")


def analysis_tab():
    T.hero("analysis", "Analysis",
           "What the data says, and what was really true. Cohort figures only use cohorts old enough to observe, "
           "so recent months are left out rather than mixed in. Experiments at the bottom replay the same simulated "
           "world with and without a decision.")
    ue = data.gold("gold_unit_economics_monthly", run_id) if run_id else pd.DataFrame()
    hz = data.gold("gold_churn_hazard", run_id) if run_id else pd.DataFrame()
    h = 260

    T.section("Unit economics by acquisition channel")
    if ue.empty:
        st.info("No cohort data yet. It appears once dbt gold has refreshed after a few completed months.")
    else:
        for c in ue.columns.drop(["run_id", "lead_month", "channel", "cohort_mature"]):
            ue[c] = pd.to_numeric(ue[c])
        rows = []
        for ch, g in ue.groupby("channel"):
            m = g[g["cohort_mature"].astype(bool)]
            spend, conv = m["acquisition_spend"].sum(), m["converted"].sum()
            cac = spend / conv if conv and spend else float("nan")
            r = dict(channel=ch, leads=int(m["leads"].sum()), customers=int(conv),
                     lead_to_paid_pct=100 * conv / m["leads"].sum() if m["leads"].sum() else float("nan"),
                     cac=cac)
            for hh in (90, 180, 365):
                r[f"contribution_d{hh}"] = _wavg(g, f"contribution_per_customer_d{hh}", "converted")
            rows.append(r)
        Tb = pd.DataFrame(rows).sort_values("customers", ascending=False)
        paid = Tb[Tb["channel"] == "paid_ads"]
        if len(paid) and pd.notna(paid.iloc[0]["cac"]):
            p = paid.iloc[0]
            ratio = p["contribution_d365"] / p["cac"] if pd.notna(p["contribution_d365"]) and p["cac"] else float("nan")
            T.kpis([
                ("Paid CAC", money(p["cac"]), None, None, "Paid-marketing spend / customers who came from paid leads."),
                ("Contribution after 6 months", money(p["contribution_d180"]) if pd.notna(p["contribution_d180"]) else "n/a",
                 None, None, "Per paid customer: cash - payment fees - infra - support, from their first paid day."),
                ("Contribution after 12 months", money(p["contribution_d365"]) if pd.notna(p["contribution_d365"]) else "n/a",
                 None, None, None),
                ("12-month LTV : CAC", f"{ratio:.2f}" if ratio == ratio else "n/a", None, None,
                 "Realised, not forecast. Below 1 means paid ads have not paid back yet."),
            ])
            a, b = st.columns(2, gap="medium")
            with a:
                c = T.card("an_ue", "Paid customer: what it cost vs what it earned",
                           "Coral = acquisition cost. Indigo = contribution earned since the first payment. "
                           "Paid ads pay back when an indigo bar passes the coral one.")
                long = pd.DataFrame({"horizon": ["Acquisition cost", "After 3 months", "After 6 months", "After 12 months"],
                                     "usd": [p["cac"], p["contribution_d90"], p["contribution_d180"],
                                             p["contribution_d365"]]}).dropna()
                order = list(long["horizon"])
                ch = alt.Chart(long).mark_bar(cornerRadiusTopLeft=5, cornerRadiusTopRight=5, size=46).encode(
                    x=alt.X("horizon:N", title="Time since the customer's first payment", sort=order,
                            axis=alt.Axis(labelAngle=0, labelLimit=140)),
                    y=alt.Y("usd:Q", title="$ per paid customer", axis=alt.Axis(format="$,.0f")),
                    color=alt.condition("datum.horizon == 'Acquisition cost'", alt.value(CORAL), alt.value(INDIGO)),
                    tooltip=[alt.Tooltip("horizon:N", title=""), alt.Tooltip("usd:Q", title="$ per customer", format="$,.0f")])
                c.altair_chart(T.style(ch, h), width="stretch")
            with b:
                c = T.card("an_ch", "Channel comparison",
                           "Mature cohorts only. CAC and contribution (3, 6, 12 months after first payment) are in $ per paying customer.")
                show = Tb.rename(columns={"channel": "Channel", "leads": "Leads", "customers": "Paid",
                                          "lead_to_paid_pct": "Conv %", "cac": "CAC",
                                          "contribution_d90": "3 mo", "contribution_d180": "6 mo",
                                          "contribution_d365": "12 mo"}).round(1).fillna("\u2013")
                c.dataframe(show, width="stretch", hide_index=True, height=h)

    T.section("When do customers leave?")
    if hz.empty:
        st.info("No churn data yet.")
    else:
        for c in ("exposure", "churned_voluntary", "churned_involuntary", "tenure_cycle"):
            hz[c] = pd.to_numeric(hz[c])
        hz["started_discounted"] = hz["started_discounted"].map({True: "Started on a discount", False: "Full price"})
        a_ = hz.groupby(["tenure_cycle", "started_discounted"], as_index=False)[
            ["exposure", "churned_voluntary", "churned_involuntary"]].sum()
        a_ = a_[a_["tenure_cycle"] >= 1]
        a_["hazard"] = 100 * (a_["churned_voluntary"] + a_["churned_involuntary"]) / a_["exposure"]
        a_ = a_[a_["exposure"] >= 30]           # drop cells too thin to read
        a, b = st.columns(2, gap="medium")
        with a:
            c = T.card("an_hz", "Churn hazard by customer age",
                       "Of the customers who reached each 30-day billing cycle, the share who left during it. "
                       "Cycles with fewer than 30 customers at risk are hidden.")
            ch = alt.Chart(a_).mark_line(strokeWidth=2.4, point=True).encode(
                x=alt.X("tenure_cycle:Q", title="Customer age (30-day billing cycles)",
                        axis=alt.Axis(tickMinStep=1, format="d")),
                y=alt.Y("hazard:Q", title="Customers leaving (% at risk)",
                        axis=alt.Axis(format=".0f")),
                color=alt.Color("started_discounted:N", title=None,
                                scale=alt.Scale(domain=["Full price", "Started on a discount"], range=[INDIGO, CORAL])),
                tooltip=[alt.Tooltip("tenure_cycle:Q", title="Billing cycle"), alt.Tooltip("started_discounted:N", title="Group"),
                         alt.Tooltip("hazard:Q", title="Left (%)", format=".1f"),
                         alt.Tooltip("exposure:Q", title="Customers at risk", format=".0f")])
            c.altair_chart(T.style(ch, h), width="stretch")
        with b:
            c = T.card("an_hzt", "Hazard table", "The numbers behind the chart.")
            c.dataframe(a_.rename(columns={"tenure_cycle": "Cycle", "started_discounted": "Group", "exposure": "At risk",
                                           "churned_voluntary": "Left by choice", "churned_involuntary": "Failed payment",
                                           "hazard": "Hazard (%)"}).round(1), width="stretch", hide_index=True, height=h)

    T.section("Ground truth: what really worked?", "simulator experiments, not this run")
    f = Path(__file__).resolve().parents[1] / "docs" / "analysis_results.json"
    if not f.exists():
        st.info("Run `python scripts/analysis_ground_truth.py` to generate these experiments.")
        return
    R = json.loads(f.read_text())
    A, B = R["discount"], R["spend"]
    a, b = st.columns(2, gap="medium")
    with a:
        c = T.card("an_disc", "Did the 20% new-customer discount add customers?",
                   f"The same world replayed with and without the offer. Only {A['incremental_share']:.0%} of discounted "
                   "signups were truly extra; the rest would have come anyway.")
        d = pd.DataFrame({"view": ["Signed up with the discount", "Before vs after the offer", "True extra signups (replay)"],
                          "n": [A["attributed_signups"], A["naive_before_after"], A["truth_new_in_window"][0]]})
        ch = alt.Chart(d).mark_bar(cornerRadiusTopRight=5, cornerRadiusBottomRight=5, size=30).encode(
            y=alt.Y("view:N", title=None, sort=list(d["view"]), axis=alt.Axis(labelLimit=240)),
            x=alt.X("n:Q", title="Extra customers during the offer window (count)", axis=alt.Axis(format=".0f")),
            color=alt.condition("datum.view == 'True extra signups (replay)'", alt.value(TEAL), alt.value("#b9c9d6")),
            tooltip=[alt.Tooltip("view:N", title=""), alt.Tooltip("n:Q", title="Customers", format=".0f")])
        c.altair_chart(T.style(ch, h), width="stretch")
    with b:
        pl = B.get("plateau_spends", [])
        c = T.card("an_spend", "Profit-maximising paid marketing",
                   f"Most new customers: ${B['growth_max_spend']}/day. Most profit: ${B['profit_max_spend']}/day"
                   + (f" ({', '.join('$' + str(x) for x in pl)}/day cannot be told apart). " if pl else ". ")
                   + "Shown up to $900/day; above that losses grow fast.")
        S = pd.DataFrame([{k: r[k] for k in ("spend", "profit", "new")} for r in B["rows"]])
        S = S[S["spend"] <= 900]
        ch = alt.Chart(S).mark_line(strokeWidth=2.4, point=True, color=INDIGO).encode(
            x=alt.X("spend:Q", title="Paid marketing ($ per day)", axis=alt.Axis(format="$,.0f")),
            y=alt.Y("profit:Q", title="Operating profit over 2 years ($)", axis=alt.Axis(format="$,.0f")),
            tooltip=[alt.Tooltip("spend:Q", title="$ per day", format="$,.0f"),
                     alt.Tooltip("profit:Q", title="2-year profit", format="$,.0f"),
                     alt.Tooltip("new:Q", title="New customers", format=",.0f")])
        zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=T.FAINT, strokeDash=[4, 4]).encode(y="y:Q")
        c.altair_chart(T.style(ch + zero, h), width="stretch")

    W = R.get("winback")
    if W:
        c = T.card("an_wb", "Win-back: did the emails pay for themselves?",
                   W["design"] + ". Spend barely changes with the daily cap: reachable churned customers run out first, "
                   "so the offer matters more than the budget.")
        Tw = pd.DataFrame([{"Campaign": f"${r['spend_per_day']}/day, {r['discount_pct']:.0%} off",
                            "Spent ($)": round(r["spent"]), "Won back": round(r["won"]),
                            "Truly extra": f"{r.get('extra_share', float('nan')):.0%}",
                            "Won back, then left again": f"{r['rechurn_share']:.0%}",
                            "Dashboard payback (months)": round(r["naive_payback_months"], 2),
                            "True extra profit ($)": round(r["true_profit"][0]),
                            "+/- 95% ($)": round(r["true_profit"][1])} for r in W["rows"]])
        c.dataframe(Tw, width="stretch", hide_index=True)

    P = R.get("price")
    if P:
        a, b = st.columns(2, gap="medium")
        ticks = [0.4, 0.5, 0.6, 0.75, 0.9, 1.1, 1.25, 1.5, 2.0]
        order_ = [f"\u00d7{m:g}" for m in ticks]
        xa = alt.X("label:O", title="Price multiple (\u00d7 current price)", sort=order_,
                   axis=alt.Axis(labelAngle=0, labelOverlap=False))
        with a:
            c = T.card("an_el", "Price elasticity: the data vs the truth",
                       "Signup elasticity = % change in signups per 1% change in price. The business was growing anyway, "
                       "so the naive before/after errs most on small changes and can get the sign wrong.")
            E = pd.concat([pd.DataFrame({"mult": [r["mult"] for r in P["rows"]], "elasticity": [r[k][0] for r in P["rows"]],
                                         "estimate": name}) for k, name in
                           (("eps_naive", "Naive before/after"), ("eps_trend", "Trend-adjusted"), ("eps_true", "True (replay)"))])
            E["elasticity"] = E["elasticity"].clip(-7, 3)
            E["label"] = E["mult"].map(lambda m: f"\u00d7{m:g}")
            ch = alt.Chart(E).mark_line(strokeWidth=2.4, point=True).encode(
                x=xa, y=alt.Y("elasticity:Q", title="Signup elasticity (unitless)", axis=alt.Axis(format=".0f")),
                color=alt.Color("estimate:N", title=None,
                                scale=alt.Scale(domain=["Naive before/after", "Trend-adjusted", "True (replay)"],
                                                range=[CORAL, INDIGO, TEAL])),
                tooltip=[alt.Tooltip("estimate:N", title="Estimate"), alt.Tooltip("mult:Q", title="Price multiple"),
                         alt.Tooltip("elasticity:Q", title="Elasticity", format=".2f")])
            zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=T.FAINT, strokeDash=[4, 4]).encode(y="y:Q")
            c.altair_chart(T.style(ch + zero, h), width="stretch")
        with b:
            c = T.card("an_pp", "Raising prices: profitable for a quarter, costly for a year",
                       f"Extra profit vs no price change. In this simulator the best 360-day price is about "
                       f"x{P['best_mult']:g} of today's; it depends on the simulator's popularity feedback, so trust the shape "
                       "more than the point.")
            L_ = pd.concat([pd.DataFrame({"mult": [r["mult"] for r in P["rows"]], "profit": [r[k][0] for r in P["rows"]],
                                          "horizon": name}) for k, name in (("d_profit_90", "First 90 days"),
                                                                            ("d_profit_end", "After 360 days"))])
            L_["label"] = L_["mult"].map(lambda m: f"\u00d7{m:g}")
            ch = alt.Chart(L_).mark_line(strokeWidth=2.4, point=True).encode(
                x=xa, y=alt.Y("profit:Q", title="Extra profit vs no price change ($)", axis=alt.Axis(format="$,.0f")),
                color=alt.Color("horizon:N", title=None, scale=alt.Scale(domain=["First 90 days", "After 360 days"],
                                                                         range=[CORAL, INDIGO])),
                tooltip=[alt.Tooltip("horizon:N", title="Horizon"), alt.Tooltip("mult:Q", title="Price multiple"),
                         alt.Tooltip("profit:Q", title="Extra profit", format="$,.0f")])
            zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=T.FAINT, strokeDash=[4, 4]).encode(y="y:Q")
            c.altair_chart(T.style(ch + zero, h), width="stretch")


# ---------------------------------------------------------------- tabs
tab_overview, tab_actions, tab_fin, tab_an, tab_pr = st.tabs(["Overview", "Actions", "Finance & Ops", "Analysis", "Predict"])
with tab_pr:
    PR.render(run_id, data, T)
with tab_an:
    analysis_tab()
with tab_fin:
    finance_tab()
with tab_actions:
    actions_tab()
with tab_overview:
    overview_tab()
