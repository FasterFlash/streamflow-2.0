"""The Predict tab: churn risk, win-back targeting, MRR forecast, drift and the model registry.

All numbers here are READ from the ml.* tables written by the ML worker (python -m ml.worker). Nothing is
trained inside a page load.
"""
import json

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from theme import BLUE, CORAL, FAINT, INDIGO, MOSS, SAND, TEAL, money

H = 260


def _j(x):
    if isinstance(x, (dict, list)) or x is None:
        return x
    return json.loads(x)


def _champs(reg):
    out = {}
    for r in reg[reg["stage"] == "champion"].itertuples():
        out[r.task] = dict(id=int(r.model_id), name=r.name, version=int(r.version), metrics=_j(r.metrics))
    return out


def _eval(data, model_id):
    df = data.ml_q("select metrics, curves from ml.evaluations where model_id=%s order by eval_id desc limit 1", (model_id,))
    return (_j(df.iloc[0]["metrics"]), _j(df.iloc[0]["curves"])) if len(df) else ({}, {})


def _empty(T, run_id):
    T.hero("predict", "Predictions", "Churn risk, who is worth a win-back email, and where MRR is heading.",
           ["models not trained yet"])
    st.info("No models yet. Build the training worlds and train once:\n\n"
            "`python -m ml.worker bootstrap`  then  `python -m ml.worker train`\n\n"
            "After that, `python -m ml.worker cycle --run <run id>` scores any run, or press the button here.")


def render(run_id, data, T):
    if not data.ml_ready():
        return _empty(T, run_id)
    reg = data.ml_q("select model_id, task, name, version, stage, created_at, train_rows, metrics "
                    "from ml.model_registry order by model_id desc")
    champs = _champs(reg) if len(reg) else {}
    if "churn" not in champs:
        return _empty(T, run_id)

    scores = data.ml_q("select * from ml.churn_scores where run_id=%s", (run_id,)) if run_id else pd.DataFrame()
    drift = data.ml_q("select status, report from ml.drift_reports where run_id=%s order by report_id desc limit 1",
                      (run_id,)) if run_id else pd.DataFrame()
    rep = _j(drift.iloc[0]["report"]) if len(drift) else None
    status = drift.iloc[0]["status"] if len(drift) else None
    chips = [f"{k}: {v['name']} v{v['version']}" for k, v in champs.items()]
    if rep:
        chips.append(f"scored as of {rep['as_of']}")
    T.hero("predict", "Predictions",
           "Models trained on other simulated worlds and judged on later data they never saw. "
           "The champion of each task answers below; a challenger only takes over after beating it on the same holdout.",
           chips)

    if not run_id:
        st.info("Pick a run in the sidebar to see its predictions.")
        return
    busy = data.ml_running()
    c1, c2 = st.columns([1, 3], gap="medium")
    if c1.button("Scoring..." if busy else "Score this run", disabled=busy, width="stretch",
                 help="Refreshes the ml tables with dbt, scores the run and checks drift (about a minute)."):
        data.start_ml_cycle(run_id)
        st.rerun()
    if busy:
        c2.caption("The ML worker is running; reload this tab in a moment.")
    if scores.empty:
        st.info("This run has no predictions yet. Press **Score this run** (or run "
                f"`python -m ml.worker cycle --run {run_id}`).")
        _registry(T, data, reg)
        return

    # ---------------------------------------------------------------- model health
    cm, cc = _eval(data, champs["churn"]["id"])
    _, uc = _eval(data, champs["uplift"]["id"]) if "uplift" in champs else ({}, {})
    um = champs["uplift"]["metrics"] if "uplift" in champs else {}
    fm = champs["forecast"]["metrics"] if "forecast" in champs else {}
    T.section("How good are the models?", "scored on later data the models never trained on")
    T.kpis([
        ("Churn model AUC", f"{cm['auc']:.2f}", None, None, "0.5 = guessing, 1.0 = perfect. Churn is noisy: 0.65-0.75 is typical."),
        ("Riskiest 10% churn", f"{cm['top_decile_lift']:.1f}x average", None, None,
         "How much likelier the top-decile customers are to cancel than the average customer."),
        ("Win-back targeting", f"{um['top30_capture']:.0%}" if um else "n/a", None, None,
         "Share of all extra returns that emailing only the top 30% (by predicted uplift) captures. Random = 30%."),
        ("Forecast error, 90 days", f"{fm['mape_by_horizon']['90']:.1%}" if fm else "n/a", None, None,
         "Average absolute % error of the MRR forecast 90 days ahead, over rolling backtests."),
    ])

    # ---------------------------------------------------------------- churn
    T.section("Who might cancel in the next 30 days", f"{len(scores):,} paying customers, snapshot {scores['snapshot_date'].iloc[0]}")
    sc = scores.copy()
    sc["expected_loss"] = pd.to_numeric(sc["expected_loss"])
    sc["mrr"] = pd.to_numeric(sc["mrr"])
    top = sc[sc["risk_decile"] == 10]
    T.kpis([
        ("Customers scored", f"{len(sc):,}", None, None, None),
        ("MRR at risk, 30 days", money(sc["expected_loss"].sum()), None, None, "Sum of (churn probability x MRR) over all paying customers."),
        ("Riskiest 10% hold", f"{top['expected_loss'].sum() / max(sc['expected_loss'].sum(), 1e-9):.0%} of it", None, None,
         "Share of the expected MRR loss that sits in the riskiest decile."),
        ("Average churn chance", f"{sc['churn_prob_30d'].mean():.1%}", None, None, None),
    ], small=False)
    a, b = st.columns(2, gap="medium")
    with a:
        c = T.card("pr_dec", "Does risk rank customers correctly?",
                   "Held-out test data. Customers sorted by predicted risk; bars show who actually churned.")
        dec = pd.DataFrame(cc["deciles"])
        dec["rate"] *= 100
        base = cm["base_rate"] * 100
        ch = alt.Chart(dec).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=22, color=CORAL).encode(
            x=alt.X("decile:O", title="Risk decile (1 = riskiest 10% of customers)", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("rate:Q", title="Churned within 30 days (%)", axis=alt.Axis(format=".0f")),
            tooltip=[alt.Tooltip("decile:O", title="Decile"), alt.Tooltip("rate:Q", title="Churned (%)", format=".1f"),
                     alt.Tooltip("share_of_churners:Q", title="Share of all churners", format=".0%")])
        rule = alt.Chart(pd.DataFrame({"y": [base]})).mark_rule(color=FAINT, strokeDash=[4, 4]).encode(y="y:Q")
        c.altair_chart(T.style(ch + rule, H), width="stretch")
        c.caption(f"Dashed line = overall churn rate ({base:.1f}%).")
    with b:
        c = T.card("pr_cal", "Are the probabilities honest?",
                   "When the model says 10%, about 10% should churn. Points on the dashed line are perfectly calibrated.")
        cal = pd.DataFrame(cc["calibration"])
        cal[["pred", "obs"]] *= 100
        hi = float(max(cal["pred"].max(), cal["obs"].max()) * 1.1)
        diag = alt.Chart(pd.DataFrame({"x": [0, hi], "y": [0, hi]})).mark_line(color=FAINT, strokeDash=[4, 4]).encode(x="x:Q", y="y:Q")
        pts = alt.Chart(cal).mark_line(point=alt.OverlayMarkDef(size=70, filled=True), strokeWidth=2.4, color=BLUE).encode(
            x=alt.X("pred:Q", title="Predicted churn chance (%)", scale=alt.Scale(domain=[0, hi])),
            y=alt.Y("obs:Q", title="Actual churn rate (%)", scale=alt.Scale(domain=[0, hi])),
            tooltip=[alt.Tooltip("pred:Q", title="Predicted (%)", format=".1f"), alt.Tooltip("obs:Q", title="Actual (%)", format=".1f"),
                     alt.Tooltip("n:Q", title="Customers", format=",")])
        c.altair_chart(T.style(diag + pts, H), width="stretch")
        c.caption("Ten equal-sized groups of customers, from lowest to highest predicted risk.")
    c = T.card("pr_tbl", "Customers to look at first", "Highest expected MRR loss. Drivers are what pushes each customer's risk up.")
    tb = sc.sort_values("expected_loss", ascending=False).head(12)
    show = pd.DataFrame({"Customer": tb["customer_id"].astype(int), "MRR ($)": tb["mrr"].round(2),
                         "Churn chance": (tb["churn_prob_30d"] * 100).round(1).astype(str) + "%",
                         "Expected loss ($)": tb["expected_loss"].round(2),
                         "Main drivers": tb["drivers"].map(lambda d: ", ".join(_j(d)) or "no single driver")})
    c.dataframe(show, width="stretch", hide_index=True, height=H + 20)

    # ---------------------------------------------------------------- win-back
    if "uplift" in champs:
        wb = data.ml_q("select * from ml.winback_scores where run_id=%s", (run_id,))
        T.section("Who is worth a win-back email", "uplift = how much the email raises the chance of coming back")
        if wb.empty:
            st.info("Nobody is reachable right now: no churned customers inside the 120-day win-back window.")
        else:
            wb = wb.sort_values("uplift", ascending=False).reset_index(drop=True)
            k = max(1, int(round(len(wb) * 0.3)))
            T.kpis([
                ("Reachable churned customers", f"{len(wb):,}", None, None, "Churned in the last 120 days and not emailed yet."),
                ("Average uplift", f"{wb['uplift'].mean() * 100:+.0f} pts", None, None, "Average rise in 30-day return chance if emailed."),
                ("Top 30% uplift", f"{wb['uplift'].head(k).mean() * 100:+.0f} pts", None, None, "Average uplift among the best 30% to email."),
                ("Would return anyway", f"{wb['p_return_no_email'].mean():.0%}", None, None,
                 "Average chance of returning with no email at all (organic return)."),
            ])
            a, b = st.columns(2, gap="medium")
            with a:
                c = T.card("pr_qini", "Does targeting beat emailing at random?",
                           "Held-out experiment worlds. Emailing the top-ranked share of churned customers first yields these extra returns.")
                grid = np.array(uc["grid"]) * 100
                total = uc["curve"][-1]
                q_ = pd.concat([
                    pd.DataFrame({"share": grid, "extra": uc["curve"], "who": "Uplift model"}),
                    pd.DataFrame({"share": grid, "extra": uc["heuristic"], "who": "Most recent churners first"}),
                    pd.DataFrame({"share": grid, "extra": grid / 100 * total, "who": "Random order"})])
                names = ["Uplift model", "Most recent churners first", "Random order"]
                ch = alt.Chart(q_).mark_line(strokeWidth=2.4).encode(
                    x=alt.X("share:Q", title="Share of churned customers emailed (%)", axis=alt.Axis(format=".0f")),
                    y=alt.Y("extra:Q", title="Extra customers won back (count)", axis=alt.Axis(format=".0f")),
                    color=alt.Color("who:N", scale=alt.Scale(domain=names, range=[INDIGO, SAND, FAINT]), legend=alt.Legend()),
                    strokeDash=alt.StrokeDash("who:N", scale=alt.Scale(domain=names, range=[[1, 0], [1, 0], [4, 4]]), legend=None),
                    tooltip=[alt.Tooltip("who:N", title=""), alt.Tooltip("share:Q", title="Emailed (%)", format=".0f"),
                             alt.Tooltip("extra:Q", title="Extra returns", format=".1f")])
                c.altair_chart(T.style(ch, H), width="stretch")
            with b:
                c = T.card("pr_wb", "Email these first", "Largest rise in return chance. Columns show the chance of returning within 30 days, and the MRR they paid.")
                show = pd.DataFrame({
                    "Customer": wb["customer_id"].astype(int), "Days out": wb["days_since_churn"],
                    "Why left": wb["reason"].map({"voluntary": "chose to", "involuntary": "payment"}),
                    "If no email": (wb["p_return_no_email"] * 100).round(0).astype(int).astype(str) + "%",
                    "If emailed": (wb["p_return_email"] * 100).round(0).astype(int).astype(str) + "%",
                    "MRR ($)": pd.to_numeric(wb["mrr_lost"]).round(2)}).head(12)
                c.dataframe(show, width="stretch", hide_index=True, height=H + 20)

    # ---------------------------------------------------------------- forecast
    fc = data.ml_q("select horizon_days, point, lo, hi, as_of from ml.forecasts where run_id=%s order by horizon_days", (run_id,))
    if len(fc) and "forecast" in champs:
        for col in ("point", "lo", "hi"):
            fc[col] = pd.to_numeric(fc[col])
        as_of = pd.to_datetime(fc["as_of"].iloc[0])
        led = data.ledger(run_id)
        led["sim_date"] = pd.to_datetime(led["sim_date"])
        hist = led[(led["sim_date"] <= as_of) & (led["sim_date"] > as_of - pd.Timedelta(days=150))][["sim_date", "mrr"]]
        now_mrr = float(hist["mrr"].iloc[-1]) if len(hist) else float("nan")
        T.section("Where MRR is heading", f"forecast from {as_of:%d %b %Y} with the champion ({champs['forecast']['name']}); "
                  "bands cover 80% of past backtest errors")
        pick = lambda h: fc[fc["horizon_days"] == h].iloc[0]
        T.kpis([("MRR on that day", money(now_mrr), None, None, None)] + [
            (f"In {h} days", money(pick(h)["point"]), f"range {money(pick(h)['lo'])} to {money(pick(h)['hi'])}", "flat", None)
            for h in (30, 60, 90)])
        a, b = st.columns(2, gap="medium")
        with a:
            c = T.card("pr_fc", "MRR: history and forecast", "Blue = what happened. Coral = forecast with its 80% band.")
            f2 = fc.assign(date=as_of + pd.to_timedelta(fc["horizon_days"], unit="D"))
            band = alt.Chart(f2).mark_area(opacity=.2, color=CORAL).encode(
                x=alt.X("date:T", title="Simulated date", axis=alt.Axis(format="%b %Y", tickCount=alt.TimeIntervalStep(interval="month", step=1))),
                y=alt.Y("lo:Q", title="MRR ($ per month)", axis=alt.Axis(format="$,.0f"), scale=alt.Scale(zero=False)), y2="hi:Q")
            fl = alt.Chart(f2).mark_line(strokeWidth=2.4, color=CORAL, strokeDash=[6, 3]).encode(
                x="date:T", y="point:Q", tooltip=[alt.Tooltip("date:T", title="Date", format="%d %b %Y"),
                                                  alt.Tooltip("point:Q", title="Forecast", format="$,.0f"),
                                                  alt.Tooltip("lo:Q", title="Low", format="$,.0f"), alt.Tooltip("hi:Q", title="High", format="$,.0f")])
            hl = alt.Chart(hist).mark_line(strokeWidth=2.4, color=BLUE).encode(
                x="sim_date:T", y="mrr:Q", tooltip=[alt.Tooltip("sim_date:T", title="Date", format="%d %b %Y"),
                                                    alt.Tooltip("mrr:Q", title="MRR", format="$,.0f")])
            c.altair_chart(T.style(band + fl + hl, H), width="stretch")
        with b:
            c = T.card("pr_bt", "How wrong have the forecasts been?",
                       "Rolling backtest: forecast from a past date, compare with what happened. Lower is better.")
            ev = data.ml_q("select distinct on (r.name) r.name, e.metrics from ml.evaluations e join ml.model_registry r using (model_id) "
                           "where e.task='forecast' order by r.name, e.eval_id desc")
            rows = []
            for r in ev.itertuples():
                m = _j(r.metrics)
                for h, v in m["mape_by_horizon"].items():
                    rows.append(dict(model=r.name, horizon=f"{h} days ahead", err=v * 100, h=int(h)))
            if rows:
                E = pd.DataFrame(rows)
                names = {"flat": "Flat (no change)", "trend": "Damped trend", "bridge": "Customer bridge"}
                E["model"] = E["model"].map(names)
                order = [f"{h} days ahead" for h in (30, 60, 90)]
                ch = alt.Chart(E).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
                    x=alt.X("horizon:N", sort=order, title="Forecast horizon", axis=alt.Axis(labelAngle=0)),
                    y=alt.Y("err:Q", title="Average error (% of actual MRR)", axis=alt.Axis(format=".0f")),
                    xOffset=alt.XOffset("model:N", sort=list(names.values())),
                    color=alt.Color("model:N", sort=list(names.values()),
                                    scale=alt.Scale(domain=list(names.values()), range=[TEAL, CORAL, INDIGO]), legend=alt.Legend()),
                    tooltip=[alt.Tooltip("model:N", title="Model"), alt.Tooltip("horizon:N", title=""),
                             alt.Tooltip("err:Q", title="Error (%)", format=".1f")])
                c.altair_chart(T.style(ch, H), width="stretch")

    # ---------------------------------------------------------------- drift
    if rep:
        T.section("Is the model still right for this run?", "input drift (PSI) and outcome drift (actual vs predicted churn)")
        kind = {"ok": "ok", "watch": "info", "alert": "bad"}[status]
        T.pill(f"{status.upper()}: " + ("; ".join(rep["messages"]) or "inputs and outcomes match what the model was trained on") +
               f". {rep['recommendation']}", kind)
        a, b = st.columns(2, gap="medium")
        with a:
            c = T.card("pr_psi", "Have the inputs moved?",
                       "Population stability index per input vs the training worlds. Below 0.10 fine, 0.10-0.25 watch, above 0.25 alert.")
            nice = {"log_mrr": "Plan price", "log_age": "Customer age", "log_in_state": "Time on plan", "cycles": "Cycles paid",
                    "log_sessions": "Usage", "sess_ratio": "Usage trend", "tickets_30d": "Support tickets",
                    "payment_failures_56d": "Failed payments", "early": "New customer", "plan": "Plan", "channel": "Channel",
                    "autopay": "Autopay"}
            P = pd.DataFrame({"feature": [nice.get(k, k) for k in rep["psi"]], "psi": list(rep["psi"].values())}).sort_values("psi", ascending=False)
            ch = alt.Chart(P).mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4, size=14).encode(
                y=alt.Y("feature:N", sort=list(P["feature"]), title=None, axis=alt.Axis(labelOverlap=False, labelLimit=140)),
                x=alt.X("psi:Q", title="Population stability index (higher = moved more)", axis=alt.Axis(format=".2f")),
                color=alt.condition("datum.psi >= 0.10", alt.value(CORAL), alt.value(INDIGO)),
                tooltip=[alt.Tooltip("feature:N", title="Input"), alt.Tooltip("psi:Q", title="PSI", format=".3f")])
            rules = alt.Chart(pd.DataFrame({"x": [0.10, 0.25]})).mark_rule(color=FAINT, strokeDash=[4, 4]).encode(x="x:Q")
            c.altair_chart(T.style(ch + rules, H), width="stretch")
        with b:
            c = T.card("pr_ts", "Does predicted churn match reality?",
                       "Weekly snapshots whose 30 days have played out. A widening gap means the world changed.")
            S = pd.DataFrame(rep["series"])
            if len(S):
                S["date"] = pd.to_datetime(S["date"])
                S[["actual", "predicted"]] *= 100
                c.altair_chart(T.lines(S, "date", {"actual": "Actual", "predicted": "Predicted by model"}, [CORAL, INDIGO],
                                       y_title="Churned within 30 days (%)", kind="dec", x_title="Snapshot date", h=H),
                               width="stretch")
        o = rep.get("outcome")
        if o:
            T.kpis([("Actual churn, recent weeks", f"{o['actual']:.1%}", None, None, f"{o['events']} churn events in {o['weeks']} weeks"),
                    ("Model predicted", f"{o['predicted']:.1%}", None, None, None),
                    ("Actual / predicted", f"{o['ratio']:.2f}", None, None, "1.00 = perfectly calibrated"),
                    ("AUC, recent weeks", f"{o['auc']:.2f}", None, None, "Ranking quality on the latest matured weeks")], small=False)

    _registry(T, data, reg)


def _registry(T, data, reg):
    T.section("Model registry", "every version, who is champion, and why")
    a, b = st.columns(2, gap="medium")
    with a:
        c = T.card("pr_reg", "Versions", "Champion = answering now. Challenger = waiting to prove itself. Archived = retired or rejected.")
        key = {"churn": ("logloss", "log loss", "{:.4f}"), "uplift": ("qini", "qini", "{:.1f}"), "forecast": ("mape", "avg error", "{:.1%}")}
        rows = []
        for r in reg.itertuples():
            m = _j(r.metrics)
            k, label, fmt = key[r.task]
            rows.append({"Task": r.task, "Model": f"{r.name} v{r.version}", "Stage": r.stage, "Score": f"{label} " + fmt.format(m.get(k, float('nan'))),
                         "Trained": pd.to_datetime(r.created_at).strftime("%d %b %H:%M")})
        order = {"champion": 0, "challenger": 1, "archived": 2}
        T_ = pd.DataFrame(rows)
        T_["_o"] = T_["Stage"].map(order)
        c.dataframe(T_.sort_values(["Task", "_o"]).drop(columns="_o"), width="stretch", hide_index=True, height=H + 20)
    with b:
        c = T.card("pr_ev", "Decisions", "Newest first. Promotions need a paired 90% interval above zero on the shared holdout.")
        ev = data.ml_q("select e.ts, e.task, r.name, r.version, e.action, e.detail from ml.model_events e "
                       "left join ml.model_registry r using (model_id) "
                       "where e.action in ('promoted','kept_as_challenger','rejected','retired','drift_check') order by e.event_id desc limit 14")
        rows = []
        for r in ev.itertuples():
            d = _j(r.detail) or {}
            what = {"promoted": "promoted to champion", "kept_as_challenger": "kept as challenger", "rejected": "archived",
                    "retired": "retired", "drift_check": f"drift check: {d.get('status', '')}"}[r.action]
            why = d.get("reason") or "; ".join(d.get("messages", [])) or ""
            rows.append({"When": pd.to_datetime(r.ts).strftime("%d %b %H:%M"),
                         "Model": f"{r.task}: {r.name} v{int(r.version)}" if pd.notna(r.version) else r.task,
                         "What happened": what, "Why": why})
        c.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True, height=H + 20)
