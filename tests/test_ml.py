"""DB-free tests of the ML worker's logic: leakage rules, statistics, the uplift design, the registry rule."""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.run import load_params                           # noqa: E402
from engine.sim import Sim                                   # noqa: E402
from ml import churn as C, drift as D, forecast as F, metrics as M, registry as R, uplift as U   # noqa: E402

START = date(2020, 1, 1)


def world(days=520, seed=3, holdout=0.4):
    p = load_params()
    sim = Sim(p, seed, START)
    sim.apply_decision(0, "trial_campaign", {"enabled": True})
    ev = []
    for d in range(days):
        if d == 120:
            sim.apply_decision(d, "winback_campaign", {"daily_spend": 40, "discount_pct": 0.25, "months": 3,
                                                        "holdout_pct": holdout})
        sim.step(d)
        ev += sim.drain()
    return ev


# ---------------------------------------------------------------- metrics
def test_auc_matches_hand_example_and_handles_ties():
    assert M.auc([0, 0, 1, 1], [0.1, 0.4, 0.35, 0.8]) == 0.75          # textbook example
    assert M.auc([0, 1], [0.5, 0.5]) == 0.5
    assert abs(M.auc([0, 1, 0, 1], [0.1, 0.9, 0.2, 0.8]) - 1.0) < 1e-12


def test_psi_is_zero_for_same_and_grows_with_shift():
    a = [0.1] * 10
    assert M.psi(a, a) == 0
    assert M.psi(a, [0.0, 0.0, 0.05, 0.05, 0.1, 0.1, 0.2, 0.2, 0.15, 0.15]) > 0.25


def test_cluster_bootstrap_interval_covers_mean_and_widens_with_clustering():
    rng = np.random.default_rng(0)
    v = rng.normal(0.5, 1, 2000)
    m, lo, hi = M.cluster_bootstrap_mean(v, np.arange(2000))
    assert lo < m < hi
    _, lo2, hi2 = M.cluster_bootstrap_mean(v, np.repeat(np.arange(20), 100))     # same data, 20 big clusters
    assert (hi2 - lo2) > (hi - lo)


# ---------------------------------------------------------------- churn validation
def _frame():
    rows = []
    for run in ("a", "b"):
        for k, d in enumerate(pd.date_range("2020-01-01", periods=60, freq="7D")):
            for cid in range(20):
                rows.append(dict(run_id=run, snapshot_date=d.date(), customer_id=cid, churned_within_30d=bool(cid % 5 == 0)))
    return pd.DataFrame(rows)


def test_time_split_has_a_purge_gap_and_no_overlap():
    df = _frame()
    tr, te = C.split_by_time(df)
    for run in ("a", "b"):
        t, e = tr[tr["run_id"] == run], te[te["run_id"] == run]
        gap = (pd.to_datetime(e["snapshot_date"]).min() - pd.to_datetime(t["snapshot_date"]).max()).days
        assert gap > C.PURGE_DAYS                  # a training label (30 days ahead) cannot reach into the test period


def test_recent_churn_feature_only_uses_outcomes_already_known():
    df = _frame()
    df["churned_within_30d"] = df["snapshot_date"] < date(2020, 6, 1)      # outcome flips on 1 June
    out = C.add_recent_churn(df)
    d = pd.to_datetime(out["snapshot_date"])
    # a snapshot's feature comes from a snapshot LAG_DAYS earlier, never from its own or later outcomes
    early = out[d < pd.Timestamp("2020-01-01") + pd.Timedelta(days=C.LAG_DAYS)]
    assert (early["recent_churn"] == C.DEFAULT_RECENT).all()
    late = out[(d >= pd.Timestamp("2020-06-01")) & (d < pd.Timestamp("2020-06-01") + pd.Timedelta(days=C.LAG_DAYS))]
    assert (late["recent_churn"] == 1.0).all()          # the label of the snapshot 35 days earlier, still in May


# ---------------------------------------------------------------- uplift design
def test_uplift_units_match_the_engine_experiment():
    ev = world()
    units, diag = U.build_units(ev, "w")
    held = sum(1 for e in ev if e[3] == "winback_holdout")
    mailed_first = units["treated"].sum()
    assert diag["holdouts"] == held
    assert len(units) > 40 and (units["treated"] == 0).sum() > 10 and mailed_first > 10
    assert set(units["y"]) <= {0, 1}
    # randomised: held-out and emailed churners look alike on what we can see
    g = units.groupby("treated")[["involuntary", "log_sessions", "log_mrr"]].mean()
    assert (g.loc[1] - g.loc[0]).abs().max() < 0.35
    # and the email really does raise the return rate
    r = units.groupby("treated")["y"].mean()
    assert r[1] > r[0] + 0.05


def test_qini_prefers_a_score_that_knows_the_truth():
    rng = np.random.default_rng(1)
    n = 6000
    x = rng.random(n)                              # true uplift is x
    t = rng.integers(0, 2, n)
    y = (rng.random(n) < 0.05 + 0.5 * x * t).astype(int)
    good = U.qini_stats(x, t, y)["qini"]
    junk = U.qini_stats(rng.random(n), t, y)["qini"]
    assert good > 3 * abs(junk) and good > 0


# ---------------------------------------------------------------- forecasting
def test_flat_trend_and_bridge_behave():
    m = np.linspace(1000, 2000, 200)
    gain = np.full(200, 10.0)
    assert (F.f_flat(m, 150) == m[150]).all()
    tr = F.f_trend(m, 150, window=56, phi=1.0)
    assert tr[-1] > m[150] and abs(tr[0] - (m[150] + (m[150] - m[94]) / 56)) < 1e-9
    b = F.f_bridge(m, 150, gain=gain, mrr_i=np.full(100, 10.0), p_i=np.full(100, 0.05), p_new=0.05, gain_window=28)
    # zero arrivals and zero churn would be flat at the existing MRR; with churn and arrivals it moves sensibly
    assert 700 < b[-1] < 1800 and b[0] < 1000 + 10
    z = F.f_bridge(m, 150, gain=np.zeros(200), mrr_i=np.full(100, 10.0), p_i=np.full(100, 0.0), p_new=0.0)
    assert np.allclose(z, 1000.0)


def test_mrr_series_rebuilds_the_ledger_from_events():
    p = load_params()
    sim = Sim(p, 4, START)
    sim.apply_decision(0, "trial_campaign", {"enabled": True})
    ev, led = [], []
    for d in range(300):
        led.append(dict(sim.step(d)))
        ev += sim.drain()
    m, gain, _ = F.mrr_series(ev)
    assert abs(m[-1] - led[-1]["mrr"]) < 0.01
    assert abs(m[200] - led[200]["mrr"]) < 0.01


# ---------------------------------------------------------------- registry rule + drift status
def test_promotion_rule():
    assert R.promote_decision(0.01, 0.002, 0.02)[0]
    assert not R.promote_decision(-0.01, -0.02, -0.1)[0]
    assert not R.promote_decision(0.01, -0.001, 0.02)[0]          # interval includes zero
    assert not R.promote_decision(0.0001, 0.00005, 0.0005)[0]     # real but trivial


def test_drift_status_thresholds():
    assert D.status_of(0.05, 1.0, 100) == "ok"
    assert D.status_of(0.15, 1.0, 100) == "watch"
    assert D.status_of(0.30, 1.0, 100) == "alert"
    assert D.status_of(0.05, 1.6, 100) == "alert"                 # actual churn 60% above prediction
    assert D.status_of(0.05, 1.3, 100) == "watch"
    assert D.status_of(0.05, 3.0, 5) == "ok"                      # too few events to judge
