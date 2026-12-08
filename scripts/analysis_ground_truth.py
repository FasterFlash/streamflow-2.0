"""
Ground-truth analyses. The simulator can replay the SAME world (same seed, same random draws per
customer/day) with one decision changed, so the true causal effect of a decision is measurable.
An analyst on real data never gets that. Here we use it to grade the usual shortcuts.

  python scripts/analysis_ground_truth.py            # all studies, prints + writes docs/analysis_results.json
  python scripts/analysis_ground_truth.py --only price   # one of: discount spend winback price

  A. Did the 20% new-customer discount actually add customers?
       shortcut 1  "customers who signed up with the discount"  (attribution)
       shortcut 2  "signups in the offer window vs the 90 days before" (before/after)
       truth       paired replay: same seed with and without the offer
  B. Which constant marketing spend maximises profit (not signups)?
  C. Did win-back pay for itself?   D. Price elasticity: naive before/after vs true paired effect.
"""
import json
import math
import statistics as st
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import behaviour_lab as lab   # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SEEDS_A = tuple(range(101, 113))      # 12 paired worlds
SEEDS_B = tuple(range(201, 206))      # 5 worlds per spend level
T_CRIT = {4: 2.78, 7: 2.36, 11: 2.20}  # two-sided 95% t, df = n-1
SEEDS_C = tuple(range(301, 309))      # 8 paired worlds for the win-back study
SEEDS_D = tuple(range(401, 409))      # 8 paired worlds for the price study


def profit_series(led):
    return [x["revenue_collected"] - x["infra_cost"] - x["support_cost"] - x["payment_fees"]
            - x["marketing_spend"] - x["winback_spend"] for x in led]


def ci(diffs):
    n = len(diffs)
    m = st.mean(diffs)
    h = T_CRIT[n - 1] * st.stdev(diffs) / math.sqrt(n)
    return m, h


def discount_study(pct=0.2, start=90, length=90, months=3, horizon=540):
    offer = [(start, "offer_discount", {"plan": "all", "pct": pct, "audience": "new",
                                        "months": months, "days": length})]
    rows = []
    for seed in SEEDS_A:
        c_led, c_ev = lab.run(lab.TRIALS_ALWAYS, horizon, seed)
        t_led, t_ev = lab.run(lab.TRIALS_ALWAYS + offer, horizon, seed)
        lo, hi = start, start + length
        disc_signups = sum(1 for e in t_ev if e[3] == "subscription_started"
                           and e[4].get("discount_pct", 0) > 0)
        new_w = lambda led, a, b: sum(x["new_customers"] for x in led[a:b])
        rows.append(dict(
            attributed=disc_signups,
            before=new_w(t_led, lo - length, lo), during=new_w(t_led, lo, hi),
            ctrl_during=new_w(c_led, lo, hi), treat_during=new_w(t_led, lo, hi),
            d_new_window=new_w(t_led, lo, hi) - new_w(c_led, lo, hi),
            d_new_total=new_w(t_led, lo, horizon) - new_w(c_led, lo, horizon),
            d_profit=sum(profit_series(t_led)) - sum(profit_series(c_led)),
            d_mrr_end=t_led[-1]["mrr"] - c_led[-1]["mrr"],
            d_pop_end_offer=t_led[hi - 1]["popularity"] - c_led[hi - 1]["popularity"],
        ))
    col = lambda k: [r[k] for r in rows]
    mean = lambda k: st.mean(col(k))
    out = dict(
        design=f"{pct:.0%} off for new customers, {length} days from day {start}, each discount lasts {months} months; "
               f"{len(SEEDS_A)} paired worlds, {horizon} days",
        attributed_signups=mean("attributed"),
        naive_before_after=mean("during") - mean("before"),
        truth_new_in_window=ci(col("d_new_window")),
        truth_new_total=ci(col("d_new_total")),
        truth_profit=ci(col("d_profit")),
        truth_mrr_end=ci(col("d_mrr_end")),
        truth_popularity=ci(col("d_pop_end_offer")),
        control_new_in_window=mean("ctrl_during"),
    )
    out["incremental_share"] = out["truth_new_in_window"][0] / out["attributed_signups"]
    return out


def spend_study(horizon=730, grid=(0, 20, 50, 80, 150, 250, 400, 600, 900, 1500, 2500)):
    rows = []
    for s in grid:
        runs = []
        for seed in SEEDS_B:
            led, ev = lab.run(lab.TRIALS_ALWAYS + [(0, "marketing_spend", {"daily": s})], horizon, seed)
            runs.append(dict(profit=sum(profit_series(led)), mrr=led[-1]["mrr"],
                             paying=led[-1]["active_paying"], pop=led[-1]["popularity"],
                             new=sum(x["new_customers"] for x in led)))
        rows.append(dict(spend=s, **{k: st.mean(r[k] for r in runs) for k in runs[0]},
                         profit_sd=st.stdev(r["profit"] for r in runs),
                         profits=[r["profit"] for r in runs]))
    best = max(rows, key=lambda r: r["profit"])
    # same seeds at every spend level => compare paired: which spends are NOT distinguishable from the best?
    plateau = []
    for r in rows:
        d = [a - b for a, b in zip(r["profits"], best["profits"])]
        if r is best:
            plateau.append(r["spend"])
            continue
        m, h = ci(d)
        r["paired_diff_vs_best"] = (m, h)
        if m + h >= 0:
            plateau.append(r["spend"])
    growth = max(rows, key=lambda r: r["new"])
    for a, b in zip(rows, rows[1:]):
        b["marginal_profit_per_dollar"] = (b["profit"] - a["profit"]) / ((b["spend"] - a["spend"]) * horizon)
    return dict(horizon=horizon, rows=rows, profit_max_spend=best["spend"], growth_max_spend=growth["spend"],
                plateau_spends=plateau)


def winback_study(start=270, length=180, horizon=630,
                  grid=((5, 0.25), (40, 0.0), (40, 0.25), (40, 0.5))):
    """Win-back emails only reach CHURNED customers, but churned customers also come back on their own
    (organic return, about one in ten). So 'won back' on the dashboard is NOT the same as 'extra
    customers because of the emails': some of those people were coming anyway. Paired replay (same
    world with and without the campaign) counts the true extra returns; the dashboard figure
    (spend / MRR regained) also ignores re-churn, the discount's cost and running costs."""
    out = []
    for spend, pct in grid:
        camp = [(start, "winback_campaign", {"daily_spend": spend, "discount_pct": pct, "months": 3}),
                (start + length, "stop_winback", {})]
        rows = []
        for seed in SEEDS_C:
            c_led, _ = lab.run(lab.TRIALS_ALWAYS, horizon, seed)
            t_led, t_ev = lab.run(lab.TRIALS_ALWAYS + camp, horizon, seed)
            won = {e[2]: e[1] for e in t_ev if e[3] == "subscription_started" and e[4]["source"] == "winback"}
            rechurn = {e[2] for e in t_ev if e[3] == "subscription_churned" and e[2] in won and e[1] > won[e[2]]}
            spent = sum(x["winback_spend"] for x in t_led)
            regained = sum(e[4]["mrr_after"] for e in t_ev
                           if e[3] == "subscription_started" and e[4]["source"] == "winback")   # what the dashboard credits to emails
            rows.append(dict(
                spend=spent, won=len(won), regained_mrr=regained,
                naive_payback_months=spent / regained if regained else float("nan"),
                rechurn_share=len(rechurn) / len(won) if won else float("nan"),
                d_profit=sum(profit_series(t_led)) - sum(profit_series(c_led)),
                d_mrr_end=t_led[-1]["mrr"] - c_led[-1]["mrr"],
                d_paying_end=t_led[-1]["active_paying"] - c_led[-1]["active_paying"],
                d_reactivated=sum(x["reactivated_customers"] for x in t_led)
                              - sum(x["reactivated_customers"] for x in c_led)))
        m = lambda k: st.mean(r[k] for r in rows)
        out.append(dict(spend_per_day=spend, discount_pct=pct, spent=m("spend"), won=m("won"),
                        cost_per_win=m("spend") / m("won") if m("won") else float("nan"),
                        extra_share=m("d_reactivated") / m("won") if m("won") else float("nan"),
                        cost_per_extra=m("spend") / m("d_reactivated") if m("d_reactivated") > 0 else float("nan"),
                        regained_mrr=m("regained_mrr"), naive_payback_months=m("naive_payback_months"),
                        rechurn_share=m("rechurn_share"),
                        true_d_reactivated=m("d_reactivated"),
                        true_profit=ci([r["d_profit"] for r in rows]),
                        true_mrr_end=ci([r["d_mrr_end"] for r in rows]),
                        true_paying_end=ci([r["d_paying_end"] for r in rows]),
                        true_roi=m("d_profit") / m("spend")))
    return dict(design=f"win-back emails for {length} days from day {start}, discount lasts 3 months; "
                       f"{len(SEEDS_C)} paired worlds, {horizon} days", rows=out)


def price_study(change_day=270, horizon=630, window=90, mults=(0.4, 0.5, 0.6, 0.75, 0.9, 1.1, 1.25, 1.5, 2.0)):
    """Price elasticity on an established business. Same seed with and without a price change on day 270.
    Shortcut an analyst has: compare the 90 days after the change with the 90 days before, in the one
    world they observed. Truth: paired replay. Both prices (basic and pro) are scaled together and the
    new price also applies to existing customers."""
    lo, hi = change_day, change_day + window
    new_w = lambda led, a, b: sum(x["new_customers"] for x in led[a:b])
    churn_rate = lambda led, ev, a, b: 100 * lab.vol_churn(ev, a, b) / max(led[a - 1]["active_paying"], 1)
    per = {m: [] for m in mults}
    for seed in SEEDS_D:
        c_led, c_ev = lab.run(lab.TRIALS_ALWAYS, horizon, seed)
        c_profit = profit_series(c_led)
        for m in mults:
            dec = lab.TRIALS_ALWAYS + lab.price_decisions(m, change_day)
            t_led, t_ev = lab.run(dec, horizon, seed)
            t_profit = profit_series(t_led)
            lm = math.log(m)
            nb, na = new_w(t_led, lo - window, lo), new_w(t_led, lo, hi)
            nbb = new_w(t_led, lo - 2 * window, lo - window)        # the 90 days before that: gives the pre-change trend
            expected = nb * nb / max(nbb, 1)                         # carry the pre-change growth rate forward
            nc, nt = new_w(c_led, lo, hi), new_w(t_led, lo, hi)
            per[m].append(dict(
                eps_naive=math.log(max(na, 1) / max(nb, 1)) / lm,
                eps_trend=math.log(max(na, 1) / max(expected, 1)) / lm,
                eps_true=math.log(max(nt, 1) / max(nc, 1)) / lm,
                new_before=nb, new_after=na, new_ctrl=nc,
                churn_before=churn_rate(t_led, t_ev, lo - window, lo), churn_after=churn_rate(t_led, t_ev, lo, hi),
                d_churn_pp=churn_rate(t_led, t_ev, lo, hi) - churn_rate(c_led, c_ev, lo, hi),
                d_mrr_90=t_led[hi - 1]["mrr"] - c_led[hi - 1]["mrr"],
                d_mrr_end=t_led[-1]["mrr"] - c_led[-1]["mrr"],
                d_profit_90=sum(t_profit[lo:hi]) - sum(c_profit[lo:hi]),
                d_profit_end=sum(t_profit[lo:]) - sum(c_profit[lo:]),
                d_pop_end=t_led[-1]["popularity"] - c_led[-1]["popularity"]))
    rows = []
    for m in mults:
        r = per[m]
        g = lambda k: ci([x[k] for x in r])
        rows.append(dict(mult=m, eps_naive=g("eps_naive"), eps_trend=g("eps_trend"), eps_true=g("eps_true"),
                         new_before=st.mean(x["new_before"] for x in r), new_after=st.mean(x["new_after"] for x in r),
                         new_ctrl=st.mean(x["new_ctrl"] for x in r),
                         churn_before=st.mean(x["churn_before"] for x in r), churn_after=st.mean(x["churn_after"] for x in r),
                         d_churn_pp=g("d_churn_pp"), d_mrr_90=g("d_mrr_90"), d_mrr_end=g("d_mrr_end"),
                         d_profit_90=g("d_profit_90"), d_profit_end=g("d_profit_end"), d_pop_end=g("d_pop_end"),
                         profits=[x["d_profit_end"] for x in r]))
    best = max(rows + [dict(mult=1.0, d_profit_end=(0.0, 0.0), profits=[0.0] * len(SEEDS_D))],
               key=lambda r: r["d_profit_end"][0])
    plateau = [best["mult"]]
    for r in rows:
        if r is best:
            continue
        m_, h_ = ci([a - b for a, b in zip(r["profits"], best["profits"])])
        if m_ + h_ >= 0:
            plateau.append(r["mult"])
    if best["mult"] != 1.0:
        m_, h_ = ci(best["profits"])            # is the best really better than leaving the price alone?
        best_beats_status_quo = m_ - h_ > 0
    else:
        best_beats_status_quo = False
    return dict(design=f"price of both plans multiplied on day {change_day} (existing customers too); "
                       f"{len(SEEDS_D)} paired worlds, {horizon - change_day} days after the change; "
                       f"'naive' = {window} days after vs {window} days before in the treated world; 'trend-adjusted' also "
                       f"carries the growth of the 90 days before that forward",
                rows=rows, best_mult=best["mult"], plateau_mults=sorted(plateau),
                best_beats_status_quo=best_beats_status_quo)


def print_price(P):
    print("D. PRICE:", P["design"])
    f = lambda t, d=0: f"{t[0]:+,.{d}f} +/- {t[1]:,.{d}f}"
    for r in P["rows"]:
        print(f"  x{r['mult']:<5} signup elasticity naive {f(r['eps_naive'], 2)} | trend-adjusted {f(r['eps_trend'], 2)} | TRUE {f(r['eps_true'], 2)}   "
              f"signups/90d before {r['new_before']:.0f} after {r['new_after']:.0f} (no change would be {r['new_ctrl']:.0f})")
        print(f"        TRUE churn change {f(r['d_churn_pp'], 1)} pp   MRR +90d {f(r['d_mrr_90'])}  MRR end {f(r['d_mrr_end'])}   "
              f"profit +90d {f(r['d_profit_90'])}  profit end {f(r['d_profit_end'])}  popularity {f(r['d_pop_end'], 1)}")
    print(f"  profit-best multiplier x{P['best_mult']}; tied with it (paired 95%): {P['plateau_mults']}; "
          f"beats leaving price alone: {P['best_beats_status_quo']}")


def print_winback(W):
    print("C. WIN-BACK:", W["design"])
    for r in W["rows"]:
        f = lambda t: f"{t[0]:+,.0f} +/- {t[1]:,.0f}"
        print(f"  ${r['spend_per_day']}/day, {r['discount_pct']:.0%} off: spent ${r['spent']:,.0f}, won {r['won']:.0f} "
              f"(${r['cost_per_win']:.1f} each), dashboard payback {r['naive_payback_months']:.2f} months, "
              f"{r['rechurn_share']:.0%} churned again")
        print(f"      only {r['extra_share']:.0%} of 'won back' were truly extra; cost per TRULY extra return "
              f"${r['cost_per_extra']:.1f} (dashboard says ${r['cost_per_win']:.1f})")
        print(f"      TRUE: extra profit {f(r['true_profit'])}  extra MRR at end {f(r['true_mrr_end'])}  "
              f"extra paying at end {f(r['true_paying_end'])}  profit per $ spent {r['true_roi']:+.2f}")


STUDIES = {"discount": (discount_study, None), "spend": (spend_study, None),
           "winback": (winback_study, print_winback), "price": (price_study, print_price)}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    path = ROOT / "docs" / "analysis_results.json"
    (ROOT / "docs").mkdir(exist_ok=True)
    res = json.loads(path.read_text()) if path.exists() else {}
    names = [a for a in argv if a in STUDIES] if "--only" in argv else list(STUDIES)
    for n in names:
        fn, pr = STUDIES[n]
        res[n] = fn()
        path.write_text(json.dumps(res, indent=1, default=str))      # save after each study
        if pr:
            pr(res[n])
        elif n == "discount":
            print_discount(res[n])
        elif n == "spend":
            print_spend(res[n])


def print_discount(A):
    f = lambda t: f"{t[0]:+.1f} +/- {t[1]:.1f}"
    print("A. DISCOUNT:", A["design"])
    print(f"  signups that used the discount (attribution claim): {A['attributed_signups']:.1f}")
    print(f"  naive before/after in the offer window:            {A['naive_before_after']:+.1f}")
    print(f"  TRUE extra signups in window (paired replay):       {f(A['truth_new_in_window'])}")
    print(f"  TRUE extra signups to end of horizon:               {f(A['truth_new_total'])}")
    print(f"  TRUE extra operating profit to end ($):             {f(A['truth_profit'])}")
    print(f"  TRUE extra MRR at end ($):                          {f(A['truth_mrr_end'])}")
    print(f"  TRUE popularity change at end of offer:             {f(A['truth_popularity'])}")
    print(f"  incremental share of attributed signups:            {A['incremental_share']:.0%}")


def print_spend(B):
    print("B. SPEND:")
    for r in B["rows"]:
        print(f"  ${r['spend']:>5}/day  new={r['new']:7.0f}  profit={r['profit']:>10,.0f} (sd {r['profit_sd']:,.0f})  "
              f"MRR={r['mrr']:7.0f}  pop={r['pop']:3.0f}")
    print(f"  profit-max ${B['profit_max_spend']}/day   growth-max ${B['growth_max_spend']}/day")
    print(f"  spends statistically tied with the best (paired 95%): {B['plateau_spends']}")


if __name__ == "__main__":
    main()
