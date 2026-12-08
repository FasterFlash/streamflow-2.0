"""
Behaviour lab: does each lever move the business the way a real business would move?

DB-free. Runs the engine under controlled scenarios (same seeds, only one thing changed)
and prints what happened. Every number below is a measurement of the simulator, produced
by running it; nothing is typed in by hand.

  python scripts/behaviour_lab.py            # prints the report
  python scripts/behaviour_lab.py --md docs/BEHAVIOUR.md
"""
import argparse
import statistics as st
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.run import load_params   # noqa: E402
from engine.sim import Sim           # noqa: E402

START = date(2020, 1, 1)
SEEDS = (7, 8, 9)
TRIALS_ALWAYS = [(0, "trial_campaign", {"enabled": True})]


def run(decisions, days, seed, over=None):
    p = load_params()
    for block, kv in (over or {}).items():
        p[block].update(kv)
    sim = Sim(p, seed, START)
    led, ev = [], []
    for d in range(days):
        for dd, lever, par in decisions:
            if dd == d:
                sim.apply_decision(d, lever, par)
        led.append(dict(sim.step(d)))
        ev += sim.drain()
    return led, ev


def avg(fn, decisions, days, over=None, seeds=SEEDS):
    rs = [fn(*run(decisions, days, s, over)) for s in seeds]
    return {k: sum(r[k] for r in rs) / len(rs) for k in rs[0]}


def window(led, a, b, key):
    return sum(x[key] for x in led[a:b])


def price_decisions(mult, day=0):
    return [(day, "set_price", {"plan": "basic", "price": 10.0 * mult}),
            (day, "set_price", {"plan": "pro", "price": 25.0 * mult})]


def table(title, header, rows, note=""):
    out = [f"### {title}", "", "| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    if note:
        out += ["", note]
    return "\n".join(out) + "\n"


def vol_churn(ev, a, b, start=START):
    lo, hi = (start.toordinal() + a), (start.toordinal() + b)
    return sum(1 for e in ev if e[3] == "subscription_churned" and e[4]["reason"] == "voluntary"
               and lo <= e[1].toordinal() < hi)


def s_price_from_launch():
    rows = []
    for m in (0.5, 0.75, 1.0, 1.5, 2.0, 3.0):
        def f(led, ev):
            trials = window(led, 0, 365, "trials_started")
            return dict(new=window(led, 0, 365, "new_customers"), trials=trials,
                        pay=led[-1]["active_paying"], pop=led[-1]["popularity"],
                        arpu=led[-1]["mrr"] / max(led[-1]["active_paying"], 1),
                        churn=vol_churn(ev, 0, 365) / max(sum(x["active_paying"] for x in led) / 30, 1) * 100)
        r = avg(f, TRIALS_ALWAYS + price_decisions(m), 365)
        rows.append((f"x{m:g}  (${10 * m:g} / ${25 * m:g})", f"{r['new']:.0f}", f"{r['pay']:.0f}",
                     f"{r['churn']:.1f}%", f"{r['pop']:.0f}"))
    return table("1. Price level set at launch (trials on all year, 365 days, avg of 3 seeds)",
                 ["Basic / Pro price", "New paying customers", "Paying at day 365",
                  "Voluntary churn per 100 paying-months", "Popularity at day 365"], rows,
                 "Cheaper prices bring more customers and more popularity; dear prices bring few "
                 "customers, little word of mouth, and the ones who do join churn more.")


def s_price_shock():
    rows = []
    for m in (1.0, 1.5, 2.0, 3.0):
        def f(led, ev):
            paying0 = led[269]["active_paying"]
            return dict(new=window(led, 270, 360, "new_customers"),
                        churn=vol_churn(ev, 270, 360) / max(paying0, 1) * 100,
                        pop0=led[269]["popularity"], pop1=led[359]["popularity"],
                        mrr=(led[359]["mrr"] / max(led[269]["mrr"], 1) - 1) * 100)
        r = avg(f, TRIALS_ALWAYS + price_decisions(m, 270), 360)
        rows.append((f"x{m:g}", f"{r['new']:.0f}", f"{r['churn']:.1f}%", f"{r['pop0']:.0f} -> {r['pop1']:.0f}",
                     f"{r['mrr']:+.0f}%"))
    return table("2. Price change on an established business (change at day 270, 90 days after)",
                 ["Price vs normal", "New paying (90d)", "Existing customers lost (90d, % of base)",
                  "Popularity", "MRR change"], rows,
                 "A drastic rise makes existing customers leave, nearly stops new sign-ups, and popularity "
                 "falls. Note: revenue can still rise for a while on the customers who stay at the higher price.")


def s_marketing():
    rows = []
    for s in (0, 20, 80, 200, 500, 1000, 2000, 4000, 5000):
        def f(led, ev):
            paid = sum(1 for e in ev if e[3] == "lead_created" and e[4]["channel"] == "paid_ads")
            new = window(led, 0, 365, "new_customers")
            return dict(paid=paid / 365, new=new, pop=led[-1]["popularity"], pay=led[-1]["active_paying"],
                        cost=(s * 365 / new) if new else float("nan"))
        r = avg(f, TRIALS_ALWAYS + [(0, "marketing_spend", {"daily": s})], 365)
        rows.append((f"${s}/day", f"{r['paid']:.0f}", f"{r['new']:.0f}", f"{r['pay']:.0f}",
                     f"${r['cost']:.0f}" if r["cost"] == r["cost"] else "n/a", f"{r['pop']:.0f}"))
    return table("3. Paid marketing spend per day (constant all year, trials on)",
                 ["Spend", "Paid leads / day", "New paying (365d)", "Paying at day 365",
                  "Marketing $ per new paying customer", "Popularity"], rows,
                 "A bell curve: no spend loses the paid channel, moderate spend works, and heavy spend "
                 "wastes money (cold audiences, ad fatigue) and even hurts the brand.")


def s_trials():
    rows = []
    scen = {"no trials ever": [],
            "trials days 0-89 only": [(0, "trial_window", {"start": "2020-01-01", "end": "2020-03-30"})],
            "trials all year": TRIALS_ALWAYS}
    for name, dec in scen.items():
        def f(led, ev):
            return dict(tr=window(led, 0, 365, "trials_started"), new=window(led, 0, 365, "new_customers"),
                        pay=led[-1]["active_paying"], pop=led[-1]["popularity"])
        r = avg(f, dec, 365)
        rows.append((name, f"{r['tr']:.0f}", f"{r['new']:.0f}", f"{r['pay']:.0f}", f"{r['pop']:.0f}"))
    return table("4. Free-trial campaign (365 days)",
                 ["Scenario", "Trials started", "New paying", "Paying at day 365", "Popularity"], rows,
                 "Trials are what turn leads into customers at scale; without them only a ~1% direct-buy trickle remains.")


def s_discounts():
    rows = []
    for pct in (0.0, 0.2, 0.4):
        dec = TRIALS_ALWAYS + ([(90, "offer_discount", {"plan": "all", "pct": pct, "audience": "new",
                                                        "months": 3, "days": 90})] if pct else [])

        def f(led, ev):
            nm = window(led, 90, 180, "new_customers")
            return dict(new=nm, arpu=window(led, 90, 180, "new_mrr") / max(nm, 1),
                        popw=led[179]["popularity"], pop0=led[89]["popularity"],
                        churn_after=vol_churn(ev, 180, 270) / max(led[179]["active_paying"], 1) * 100,
                        mrr=led[269]["mrr"])
        r = avg(f, dec, 270)
        rows.append((f"{pct:.0%} off for new customers, days 90-180", f"{r['new']:.0f}", f"${r['arpu']:.1f}",
                     f"{r['pop0']:.0f} -> {r['popw']:.0f}", f"{r['churn_after']:.1f}%", f"${r['mrr']:.0f}"))
    return table("5. Discounts (offered to new signups for 90 days from day 90, lasting 3 months each)",
                 ["Scenario", "New paying (in window)", "Avg MRR per new customer", "Popularity (start -> end of offer)",
                  "Customers lost in 90d after offer", "MRR at day 270"], rows,
                 "Discounts buy sign-ups and a popularity lift, at a lower price per customer; when they expire "
                 "some of those customers leave.")


def s_winback():
    rows = []
    for spend, pct in ((0, 0), (40, 0), (40, 0.25), (40, 0.5), (150, 0.25)):
        dec = TRIALS_ALWAYS + ([(270, "winback_campaign", {"daily_spend": spend, "discount_pct": pct, "months": 3})]
                               if spend else [])

        def f(led, ev):
            emails = sum(1 for e in ev if e[3] == "winback_email_sent")
            won = sum(1 for e in ev if e[3] == "subscription_started" and e[4]["source"] == "winback")
            spend_t = window(led, 270, 450, "winback_spend")
            return dict(emails=emails, won=won, cost=spend_t / won if won else float("nan"))
        r = avg(f, dec, 450)
        rows.append((f"${spend}/day, {pct:.0%} off" if spend else "none", f"{r['emails']:.0f}", f"{r['won']:.0f}",
                     f"${r['cost']:.0f}" if r["cost"] == r["cost"] else "n/a",
                     f"{r['won'] / r['emails'] * 100:.1f}%" if r["emails"] else "n/a"))
    return table("6. Win-back campaigns (start day 270, 180 days)",
                 ["Campaign", "Emails sent", "Customers won back", "Cost per win-back", "Response rate"], rows,
                 "A discount lifts response; spending more per day soon runs out of fresh, willing churned "
                 "customers (cooldowns, 3-email cap, email fatigue), so cost per win-back rises.")


def s_popularity():
    rows = []
    for name, dec in {"cheap 5 / 10 for 6 months": price_decisions(0.5) + [(0, "set_price", {"plan": "pro", "price": 10.0})],
                      "normal 10 / 25": [],
                      "dear 18 / 30": [(0, "set_price", {"plan": "basic", "price": 18.0}),
                                       (0, "set_price", {"plan": "pro", "price": 30.0})]}.items():
        def f(led, ev):
            return dict(p90=led[89]["popularity"], p180=led[179]["popularity"], pay=led[179]["active_paying"],
                        churn=vol_churn(ev, 0, 180) / max(sum(x["active_paying"] for x in led[:180]) / 30, 1) * 100)
        r = avg(f, TRIALS_ALWAYS + dec, 180)
        rows.append((name, f"{r['p90']:.0f}", f"{r['p180']:.0f}", f"{r['pay']:.0f}", f"{r['churn']:.1f}%"))
    table1 = table("7. Popularity under a stable price for 6 months",
                   ["Price policy", "Popularity day 90", "Popularity day 180", "Paying at day 180",
                    "Voluntary churn per 100 paying-months"], rows)
    # raise price from cheap to dear mid-way
    rows2 = []
    dec = TRIALS_ALWAYS + [(0, "set_price", {"plan": "basic", "price": 5.0}),
                           (0, "set_price", {"plan": "pro", "price": 10.0}),
                           (180, "set_price", {"plan": "basic", "price": 18.0}),
                           (180, "set_price", {"plan": "pro", "price": 30.0})]

    def g(led, ev):
        return dict(p180=led[179]["popularity"], p270=led[269]["popularity"], p360=led[359]["popularity"],
                    ch1=vol_churn(ev, 90, 180) / max(led[179]["active_paying"], 1) * 100,
                    ch2=vol_churn(ev, 180, 270) / max(led[179]["active_paying"], 1) * 100)
    r = avg(g, dec, 360)
    rows2.append((f"{r['p180']:.0f}", f"{r['p270']:.0f}", f"{r['p360']:.0f}", f"{r['ch1']:.1f}%", f"{r['ch2']:.1f}%"))
    table2 = table("7b. Cheap 5/10 for 6 months, then raised to 18/30",
                   ["Popularity day 180", "day 270", "day 360", "Lost in days 90-180 (% of base)",
                    "Lost in days 180-270 (% of base)"], rows2,
                   "Popularity climbs while the product is a bargain; after the rise it falls and churn jumps.")
    return table1 + "\n" + table2


def s_randomness():
    """Is the arrival of customers random? With popularity frozen, daily trial starts should look Poisson."""
    over = {"popularity": {"start": 50.0, "rate_per_day": 0.0}}
    led, _ = run(TRIALS_ALWAYS, 200, 7, over)
    xs = [x["trials_started"] for x in led[30:200]]
    m, v = st.mean(xs), st.variance(xs)
    return table("8. Randomness of trial starts (popularity frozen at 50, days 30-200)",
                 ["Mean per day", "Variance", "Variance / mean", "Min", "Max"],
                 [(f"{m:.1f}", f"{v:.1f}", f"{v / m:.2f}", min(xs), max(xs))],
                 "Variance close to the mean is the signature of random (Poisson-like) arrivals; "
                 "a fixed schedule would show variance near 0.")


def s_billing():
    led, ev = run(TRIALS_ALWAYS, 400, 7)
    last = {}
    gaps, per_day = [], defaultdict(int)
    for e in ev:
        if e[3] == "payment_succeeded":
            d = e[1].toordinal()
            if e[2] in last:
                gaps.append(d - last[e[2]])
            last[e[2]] = d
            per_day[(e[2], d)] += 1
    gaps.sort()
    exact = sum(1 for g in gaps if g == 30) / len(gaps) * 100
    return table("9. Billing cadence (400 days)",
                 ["Gaps between a customer's payments", "Median", "Exactly 30 days", "Shortest", "Longest",
                  "Customers charged twice in one day"],
                 [(len(gaps), st.median(gaps), f"{exact:.1f}%", gaps[0], gaps[-1],
                   sum(1 for v in per_day.values() if v > 1))],
                 "Customers are charged once per 30-day cycle. Gaps other than 30 come from retries after a failed "
                 "charge (retry on day +3 / +7, next cycle stays anchored to the original due date, so the cycle "
                 "after a retry is 23 to 27 days).")


SECTIONS = [s_price_from_launch, s_price_shock, s_marketing, s_trials, s_discounts, s_winback,
            s_popularity, s_randomness, s_billing]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md")
    a = ap.parse_args()
    out = ["# Behaviour lab: does each lever do what a business would expect?", "",
           "Generated by `python scripts/behaviour_lab.py`. Simulated numbers from controlled runs "
           "(seeds 7, 8, 9, averaged; only one thing changed per row). Every behaviour is an assumption in "
           "`engine/params.yaml`; this report checks the *directions and shapes*, not real-world magnitudes.", ""]
    for fn in SECTIONS:
        print(f"... {fn.__name__}", file=sys.stderr)
        out.append(fn())
    text = "\n".join(out)
    if a.md:
        Path(a.md).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
