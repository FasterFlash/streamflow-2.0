"""StreamFlow ML worker.

  python -m ml.worker bootstrap              build the demo worlds + dbt tables the models learn from
  python -m ml.worker train [--exclude RUN]  train churn / uplift / forecast; champion-challenger decides
  python -m ml.worker score --run RUN        write predictions for one run into the ml.* tables
  python -m ml.worker drift --run RUN        input + outcome drift check for one run
  python -m ml.worker cycle --run RUN        score + drift (+ train first if there is no champion or --retrain)
  python -m ml.worker status                 registry and recent decisions

Why it is a separate worker: training is slow, predictions are cheap, and the dashboard should read
finished results, never train inside a page load.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from . import churn as C, db, drift as D, forecast as F, metrics as M, registry as R, uplift as U

ROOT = Path(__file__).resolve().parents[1]

DEMO_WORLDS = (
    [("story_s42", "story", 42), ("steady_s11", "baseline", 11), ("steady_s12", "baseline", 12),
     ("steady_s13", "baseline", 13), ("shock_s31", "price_shock", 31)]
    + [(f"ab_s{s}", "winback_ab", s) for s in range(21, 37)]
)
SHOCK_RUN = "shock_s31"


def log(msg):
    print(f"[ml] {msg}", flush=True)


# ------------------------------------------------------------------------------ data selection
def finished_runs():
    df = db.q("select r.run_id from bronze.run r join bronze.run_state s using (run_id) "
              "where s.status in ('finished','stopped') order by r.run_id")
    return df["run_id"].tolist()


def ml_tables_ready():
    return db.table_exists("gold", "gold_customer_snapshot_weekly") and db.table_exists("gold", "gold_churn_labels_30d")


def refresh_ml_tables():
    env = dict(os.environ, DBT_PROFILES_DIR=str(ROOT / "dbt"))
    log("refreshing dbt ml tables ...")
    subprocess.run(["dbt", "run", "--select", "tag:ml"], cwd=ROOT / "dbt", env=env, check=True,
                   stdout=subprocess.DEVNULL)


# ------------------------------------------------------------------------------ generic champion / challenger
def _settle(task, cands, champ_row, champ_obj, champ_eval, compare, better, holdout, train_runs):
    """cands: list of dict(name, model, metrics, reference, curves, rows). better(a, b): True if metrics a beat b."""
    with db.connect() as c:
        c.execute("update ml.model_registry set stage='archived' where task=%s and stage='challenger'", (task,))
        c.commit()
    for k in cands:
        k["id"] = R.save(task, k["name"], k["model"], k["metrics"], k["reference"], train_runs, k["rows"])
        R.save_evaluation(task, k["id"], holdout, k["metrics"], k["curves"])
    best = cands[0]
    for k in cands[1:]:
        if better(k["metrics"], best["metrics"]):
            best = k
    decisions = {}
    if champ_row is None:
        decisions[best["id"]] = ("champion", "first model for this task: best of the candidates on the holdout")
        verdict = None
    else:
        R.save_evaluation(task, int(champ_row["model_id"]), holdout, champ_eval["metrics"], champ_eval["curves"])
        delta, lo, hi, rel = compare(best, champ_obj)
        ok, why = R.promote_decision(delta, lo, rel)
        verdict = dict(candidate=best["name"], delta=delta, ci90=[lo, hi], rel_gain=rel, promoted=ok, why=why)
        decisions[best["id"]] = ("champion" if ok else ("challenger" if delta > 0 else "archived"), why)
    for k in cands:
        if k["id"] not in decisions:
            decisions[k["id"]] = ("archived", "other candidate was better on the holdout")
    R.apply_cycle(task, champ_row, cands, decisions)
    if verdict:
        R.log(task, best["id"], "champion_vs_challenger", verdict)
    return best, verdict


# ------------------------------------------------------------------------------ churn
def train_churn(exclude=()):
    runs = [r for r in finished_runs() if r not in exclude]
    df = C.load(runs)
    df = df[df["label_matured"] == True]  # noqa: E712
    tr, te = C.split_by_time(df)
    log(f"churn: {len(runs)} runs, train {len(tr):,} rows ({tr['churned_within_30d'].mean():.1%} churn), "
        f"test {len(te):,} rows ({te['churned_within_30d'].mean():.1%} churn)")
    y = te["churned_within_30d"].astype(int).values
    ref = C.reference_profile(df)       # the whole range of conditions seen in the training worlds (train + test periods)
    cands = []
    for kind in ("logistic", "gbm"):
        m = C.fit(kind, tr)
        p = C.predict(m, te)
        cands.append(dict(name=kind, model=m, metrics=C.evaluate(p, y), reference=ref, curves=C.curves(p, y),
                          rows=len(tr), p=p))
        log(f"  {kind}: AUC {cands[-1]['metrics']['auc']:.3f}  logloss {cands[-1]['metrics']['logloss']:.4f}")
    champ_row, champ_obj = R.champion("churn")
    champ_eval, clusters = None, (te["run_id"].astype(str) + "|" + te["customer_id"].astype(str)).values
    if champ_row is not None:
        pc = C.predict(champ_obj, te)
        champ_eval = dict(metrics=C.evaluate(pc, y), curves=C.curves(pc, y), p=pc)

    def compare(best, _):
        d = M.logloss_vec(y, champ_eval["p"]) - M.logloss_vec(y, best["p"])
        mean, lo, hi = M.cluster_bootstrap_mean(d, clusters)
        return mean, lo, hi, mean / champ_eval["metrics"]["logloss"]

    holdout = dict(kind="time split", rows=int(len(te)), runs=sorted(te["run_id"].unique().tolist()),
                   train_frac=C.TRAIN_FRAC, purge_days=C.PURGE_DAYS)
    best, verdict = _settle("churn", cands, champ_row, champ_obj, champ_eval, compare,
                            lambda a, b: a["logloss"] < b["logloss"], holdout, runs)
    log(f"  -> {best['name']}: " + (verdict["why"] if verdict else "became the first champion"))
    return verdict


# ------------------------------------------------------------------------------ uplift
def uplift_worlds(exclude=()):
    df = db.q("select distinct run_id from bronze.events where event_type='winback_holdout' order by run_id")
    return [r for r in df["run_id"].tolist() if r not in exclude and r in set(finished_runs())]


def train_uplift(exclude=()):
    worlds = uplift_worlds(exclude)
    if len(worlds) < 4:
        log("uplift: needs at least 4 worlds run with a win-back holdout (python -m ml.worker bootstrap); skipped")
        return None
    units = []
    for r in worlds:
        u, dg = U.build_units(db.run_events(r), r)
        units.append(u)
    allu = pd.concat(units, ignore_index=True)
    n_test = max(1, len(worlds) // 4)
    test_runs = worlds[-n_test:]
    tr, te = allu[~allu["run_id"].isin(test_runs)], allu[allu["run_id"].isin(test_runs)]
    log(f"uplift: {len(worlds)} worlds, train {len(tr)} units ({int(tr['treated'].sum())} emailed), test {len(te)}")
    t_, y_ = te["treated"].values.astype(float), te["y"].values.astype(float)
    ref_rand = np.random.default_rng(0).random(len(te))
    heur = U.qini_stats(U.heuristic_score(te), t_, y_)
    rnd = U.qini_stats(ref_rand, t_, y_)
    cands = []
    for kind in ("t_logistic", "t_gbm"):
        m = U.TLearner(kind).fit(tr)
        s = m.predict(te)[2]
        st = U.qini_stats(s, t_, y_)
        met = dict(qini=st["qini"], top30_capture=st["top30_capture"], total_incremental=st["total_incremental"],
                   heuristic_qini=heur["qini"], random_qini=rnd["qini"], n=int(len(te)),
                   emailed_return_rate=float(y_[t_ == 1].mean()), holdout_return_rate=float(y_[t_ == 0].mean()))
        cands.append(dict(name=kind, model=m, metrics=met, reference={}, rows=len(tr), s=s,
                          curves=dict(grid=U.GRID.tolist(), curve=st["curve"], heuristic=heur["curve"], random=rnd["curve"])))
        log(f"  {kind}: qini {met['qini']:.2f}  top-30% captures {met['top30_capture']:.0%} of incremental returns")
    champ_row, champ_obj = R.champion("uplift")
    champ_eval = None
    if champ_row is not None:
        sc = champ_obj.predict(te)[2]
        st = U.qini_stats(sc, t_, y_)
        champ_eval = dict(metrics=dict(qini=st["qini"], top30_capture=st["top30_capture"],
                                       total_incremental=st["total_incremental"], heuristic_qini=heur["qini"],
                                       random_qini=rnd["qini"], n=int(len(te)),
                                       emailed_return_rate=float(y_[t_ == 1].mean()), holdout_return_rate=float(y_[t_ == 0].mean())),
                          curves=dict(grid=U.GRID.tolist(), curve=st["curve"], heuristic=heur["curve"], random=rnd["curve"]), s=sc)

    def compare(best, _):
        d, lo, hi = U.qini_bootstrap_diff(best["s"], champ_eval["s"], te)
        return d, lo, hi, d / max(abs(champ_eval["metrics"]["qini"]), 1e-9)

    holdout = dict(kind="held-out worlds", runs=test_runs, units=int(len(te)))
    best, verdict = _settle("uplift", cands, champ_row, champ_obj, champ_eval, compare,
                            lambda a, b: a["qini"] > b["qini"], holdout, worlds)
    log(f"  -> {best['name']}: " + (verdict["why"] if verdict else "became the first champion"))
    return verdict


# ------------------------------------------------------------------------------ forecast
def _fc_inputs(runs, churn_model):
    """Per run: MRR series, gain series, scored weekly snapshots."""
    out = {}
    snaps = C.load(runs)
    snaps["p"] = C.predict(churn_model, snaps)
    for r in runs:
        m, gain, start = F.mrr_series(db.run_events(r))
        s = snaps[snaps["run_id"] == r].copy()
        s["day"] = (pd.to_datetime(s["snapshot_date"]) - pd.Timestamp(start)).dt.days
        out[r] = dict(m=m, gain=gain, start=start, snap=s)
    return out


def _origins(inp, lo_day, hi_day):
    """Weekly origins with enough history and enough future, inside [lo_day, hi_day]."""
    s = inp["snap"]
    days = sorted(s["day"].unique())
    return [d for d in days if d >= F.HIST and lo_day <= d <= hi_day and d + max(F.CHECK_H) < len(inp["m"])]


def _ctx(inp, day):
    s = inp["snap"]
    sel = s["day"].values == day
    age = s["customer_age_days"].values
    p = s["p"].values
    new = sel & (age < 90)
    return dict(mrr_i=s["mrr"].values[sel].astype(float), p_i=p[sel],
                p_new=float(p[new].mean()) if new.any() else float(p[sel].mean()))


def train_forecast(exclude=()):
    crow, cmodel = R.champion("churn")
    if crow is None:
        log("forecast: needs a churn champion first; skipped")
        return None
    runs = [r for r in finished_runs() if r not in exclude]
    inputs = _fc_inputs(runs, cmodel)
    rows = {"train": [], "test": []}
    for r, inp in inputs.items():
        n = len(inp["m"])
        cut = int(n * C.TRAIN_FRAC)
        rows["train"] += [(r, o) for o in _origins(inp, F.HIST, cut - max(F.CHECK_H))]
        rows["test"] += [(r, o) for o in _origins(inp, cut, n)]

    def errs(model, part):
        ape, le, who = [], [], []
        for r, o in rows[part]:
            inp = inputs[r]
            a, l = F.backtest_errors(model, (inp["m"], inp["gain"]), [_ctx(inp, o)], [o])
            ape.append(a[0])
            le.append(l[0])
            who.append(f"{r}|{o // 45}")
        return np.array(ape), np.array(le), np.array(who)

    log(f"forecast: {len(runs)} runs, tuning origins {len(rows['train'])}, test origins {len(rows['test'])}")
    cands = []
    for name, grid in F.GRIDS.items():
        best = None
        for prm in grid:
            ape, _, _ = errs(F.Forecaster(name, prm), "train")
            sc = np.nanmean(ape)
            if best is None or sc < best[0]:
                best = (sc, prm)
        model = F.Forecaster(name, best[1])
        ape, le, who = errs(model, "test")
        model.spread = {h: (float(np.nanquantile(le[:, i], 0.10)), float(np.nanquantile(le[:, i], 0.90)))
                        for i, h in enumerate(F.CHECK_H)}
        per_h = {int(h): float(np.nanmean(ape[:, i])) for i, h in enumerate(F.CHECK_H)}
        met = dict(mape=float(np.nanmean(ape)), mape_by_horizon=per_h, n_origins=int(len(ape)), params=best[1])
        cands.append(dict(name=name, model=model, metrics=met, reference={}, rows=len(rows["train"]), ape=ape, who=who,
                          curves=dict(mape_by_horizon=per_h)))
        log(f"  {name}: MAPE {met['mape']:.1%}  (30d {per_h[30]:.1%}, 60d {per_h[60]:.1%}, 90d {per_h[90]:.1%})")
    champ_row, champ_obj = R.champion("forecast")
    champ_eval = None
    if champ_row is not None:
        ape, le, who = errs(champ_obj, "test")
        per_c = {int(h): float(np.nanmean(ape[:, i])) for i, h in enumerate(F.CHECK_H)}
        champ_eval = dict(metrics=dict(mape=float(np.nanmean(ape)), mape_by_horizon=per_c, n_origins=int(len(ape)),
                                       params=champ_obj.params), curves=dict(mape_by_horizon=per_c), ape=ape)

    def compare(best, _):
        d = np.nanmean(champ_eval["ape"], axis=1) - np.nanmean(best["ape"], axis=1)
        mean, lo, hi = M.cluster_bootstrap_mean(d, best["who"])
        return mean, lo, hi, mean / champ_eval["metrics"]["mape"]

    holdout = dict(kind="rolling-origin backtest, later 35% of each run", origins=len(rows["test"]), horizons=list(F.CHECK_H))
    best, verdict = _settle("forecast", cands, champ_row, champ_obj, champ_eval, compare,
                            lambda a, b: a["mape"] < b["mape"], holdout, runs)
    log(f"  -> {best['name']}: " + (verdict["why"] if verdict else "became the first champion"))
    return verdict


# ------------------------------------------------------------------------------ scoring
def score_churn(run_id):
    row, model = R.champion("churn")
    if row is None:
        raise SystemExit("no churn champion yet: run `python -m ml.worker train`")
    df = C.load([run_id])
    last = df["snapshot_date"].max()
    now = df[df["snapshot_date"] == last].copy()
    now["p"] = C.predict(model, now)
    ref = row["reference"] if isinstance(row["reference"], dict) else json.loads(row["reference"])
    now["decile"] = pd.qcut(now["p"].rank(method="first"), 10, labels=False) + 1
    now["drivers"] = C.drivers(model, now, ref)
    recs = [(run_id, last, int(r.customer_id), int(row["model_id"]), float(r.p), float(r.mrr), round(float(r.p * r.mrr), 2),
             int(r.decile), Jsonb(r.drivers)) for r in now.itertuples()]
    with db.connect() as c:
        c.execute("delete from ml.churn_scores where run_id=%s", (run_id,))
        c.cursor().executemany(
            "insert into ml.churn_scores (run_id, snapshot_date, customer_id, model_id, churn_prob_30d, mrr, expected_loss,"
            " risk_decile, drivers) values (%s,%s,%s,%s,%s,%s,%s,%s,%s)", recs)
        c.commit()
    log(f"churn scores: {len(recs)} customers as of {last}; expected MRR lost in 30 days ${now['p'].mul(now['mrr']).sum():,.0f}")


def score_winback(run_id):
    row, model = R.champion("uplift")
    if row is None:
        log("winback scores: no uplift champion; skipped")
        return
    ev = db.run_events(run_id)
    cand, start, t = U.candidates(ev)
    with db.connect() as c:
        c.execute("delete from ml.winback_scores where run_id=%s", (run_id,))
        c.commit()
    if cand.empty:
        log("winback scores: nobody currently reachable")
        return
    p1, p0, up = model.predict(cand)
    as_of = start + timedelta(days=int(t))
    recs = [(run_id, as_of, int(r.customer_id), int(row["model_id"]), float(a), float(b), float(a - b),
             int(r.days_since_churn), r.reason, float(r.mrr_lost))
            for r, a, b in zip(cand.itertuples(), p1, p0)]
    with db.connect() as c:
        c.cursor().executemany(
            "insert into ml.winback_scores (run_id, as_of, customer_id, model_id, p_return_email, p_return_no_email, uplift,"
            " days_since_churn, reason, mrr_lost) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", recs)
        c.commit()
    log(f"winback scores: {len(recs)} reachable churned customers as of {as_of}")


def score_forecast(run_id):
    frow, fmodel = R.champion("forecast")
    crow, cmodel = R.champion("churn")
    if frow is None or crow is None:
        log("forecast: no champion; skipped")
        return
    inp = _fc_inputs([run_id], cmodel)[run_id]
    day = int(inp["snap"]["day"].max())
    path = fmodel.path(inp["m"], day, gain=inp["gain"], **_ctx(inp, day))
    lo, hi = fmodel.band(path)
    as_of = inp["start"] + timedelta(days=day)
    recs = [(run_id, as_of, int(frow["model_id"]), h, round(float(path[h - 1]), 2), round(float(lo[h - 1]), 2),
             round(float(hi[h - 1]), 2)) for h in range(1, F.H + 1)]
    with db.connect() as c:
        c.execute("delete from ml.forecasts where run_id=%s", (run_id,))
        c.cursor().executemany(
            "insert into ml.forecasts (run_id, as_of, model_id, horizon_days, point, lo, hi) values (%s,%s,%s,%s,%s,%s,%s)", recs)
        c.commit()
    log(f"forecast ({fmodel.name}) as of {as_of}: MRR ${inp['m'][day]:,.0f} -> ${path[-1]:,.0f} in 90 days "
        f"(80% band ${lo[-1]:,.0f} to ${hi[-1]:,.0f})")


def run_drift(run_id):
    row, model = R.champion("churn")
    if row is None:
        raise SystemExit("no churn champion yet")
    ref = row["reference"] if isinstance(row["reference"], dict) else json.loads(row["reference"])
    df = C.load([run_id])
    rep = D.check(model, ref, df)
    mat = df[df["label_matured"] == True]  # noqa: E712
    mat = mat.assign(p=C.predict(model, mat))
    ser = mat.groupby("snapshot_date").agg(predicted=("p", "mean"), actual=("churned_within_30d", lambda s: s.astype(float).mean()),
                                           n=("p", "size")).reset_index()
    ser = ser[ser["n"] >= 40]            # a handful of early customers makes a meaningless rate
    rep["series"] = [dict(date=str(r.snapshot_date), predicted=float(r.predicted), actual=float(r.actual)) for r in ser.itertuples()]
    rep["model"] = dict(id=int(row["model_id"]), name=row["name"], version=int(row["version"]))
    with db.connect() as c:
        c.execute("delete from ml.drift_reports where run_id=%s", (run_id,))
        c.execute("insert into ml.drift_reports (run_id, as_of, model_id, status, report) values (%s,%s,%s,%s,%s)",
                  (run_id, rep["as_of"], int(row["model_id"]), rep["status"], Jsonb(json.loads(json.dumps(rep, default=float)))))
        c.commit()
    R.log("churn", int(row["model_id"]), "drift_check", dict(run=run_id, status=rep["status"], psi_max=rep["psi_max"],
                                                            messages=rep["messages"]))
    log(f"drift {run_id}: {rep['status'].upper()}  {'; '.join(rep['messages']) or 'inputs and outcomes match training'}")
    return rep


# ------------------------------------------------------------------------------ commands
def bootstrap(skip_dbt=False):
    db.init_schema()
    with db.connect() as c:  # fresh database: create the engine's bronze tables first
        c.execute((ROOT / "engine" / "schema.sql").read_text(encoding="utf-8"))
        c.commit()
    have = set(db.q("select run_id from bronze.run")["run_id"].tolist())
    for run_id, policy, seed in DEMO_WORLDS:
        if run_id in have:
            continue
        log(f"simulating {run_id} ({policy}, seed {seed}) ...")
        subprocess.run([sys.executable, "-m", "engine.run", "--policy", str(ROOT / "engine" / "policies" / f"{policy}.yaml"),
                        "--seed", str(seed), "--run-id", run_id, "--days", "730", "--fast"],
                       cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    if not skip_dbt:
        env = dict(os.environ, DBT_PROFILES_DIR=str(ROOT / "dbt"))
        log("dbt build (silver, gold, tests) ...")
        r = subprocess.run(["dbt", "build"], cwd=ROOT / "dbt", env=env, capture_output=True, text=True)
        if r.returncode != 0:
            lines = (r.stdout + r.stderr).splitlines()
            bad = [l for l in lines if any(k in l for k in ("ERROR", "FAIL", "Failure", "Database Error", "Compilation Error"))]
            print("\n".join(bad[:40] or lines[-40:]))
            raise SystemExit("dbt build failed (see the errors above)")


def train(exclude=(), tasks=("churn", "uplift", "forecast")):
    db.init_schema()
    if not ml_tables_ready():
        raise SystemExit("gold snapshot tables are missing: run `python -m ml.worker bootstrap` (or dbt build)")
    out = {}
    if "churn" in tasks:
        out["churn"] = train_churn(exclude)
    if "uplift" in tasks:
        out["uplift"] = train_uplift(exclude)
    if "forecast" in tasks:
        out["forecast"] = train_forecast(exclude)
    return out


def score(run_id):
    db.init_schema()
    score_churn(run_id)
    score_winback(run_id)
    score_forecast(run_id)


def cycle(run_id, retrain=False):
    db.init_schema()
    refresh_ml_tables()
    if retrain or R.champion("churn")[0] is None:
        train(exclude=(run_id,))
    score(run_id)
    return run_drift(run_id)


def status():
    db.init_schema()
    pd.set_option("display.width", 200, "display.max_colwidth", 80)
    print(R.listing()[["model_id", "task", "name", "version", "stage", "train_rows"]].to_string(index=False))
    ev = db.q("select ts, task, model_id, action, detail from ml.model_events order by event_id desc limit 12")
    print(ev.to_string(index=False))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bootstrap")
    b.add_argument("--skip-dbt", action="store_true")
    t = sub.add_parser("train")
    t.add_argument("--exclude", action="append", default=[], help="run id to keep out of training (repeatable)")
    t.add_argument("--task", action="append", choices=["churn", "uplift", "forecast"])
    for name in ("score", "drift", "cycle"):
        s = sub.add_parser(name)
        s.add_argument("--run", required=True)
        if name == "cycle":
            s.add_argument("--retrain", action="store_true")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    t0 = time.time()
    if a.cmd == "bootstrap":
        bootstrap(a.skip_dbt)
    elif a.cmd == "train":
        train(tuple(a.exclude), tuple(a.task or ("churn", "uplift", "forecast")))
    elif a.cmd == "score":
        score(a.run)
    elif a.cmd == "drift":
        run_drift(a.run)
    elif a.cmd == "cycle":
        cycle(a.run, a.retrain)
    elif a.cmd == "status":
        status()
    log(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
