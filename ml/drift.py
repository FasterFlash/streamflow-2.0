"""Is the world still the one the model was trained on?  Two separate questions:

  1. INPUT drift   - do today's customers look different from the training customers?
                     (population stability index per feature: <0.10 fine, 0.10-0.25 watch, >0.25 alert)
  2. OUTCOME drift - does the model's predicted churn still match what actually happened lately?
                     (actual / predicted churn rate on snapshots whose 30 days have played out)
"""
import numpy as np
import pandas as pd

from . import churn as C, metrics as M

PSI_WATCH, PSI_ALERT = 0.10, 0.25
CAL_WATCH, CAL_ALERT = (0.80, 1.25), (0.67, 1.50)
MIN_EVENTS = 25
NOT_AN_INPUT = {"recent_churn"}      # derived from past outcomes; the outcome check below covers it


def feature_psi(ref, X):
    out = {}
    for c, r in ref.items():
        if c.startswith("_") or c in NOT_AN_INPUT:
            continue
        if r["kind"] == "num":
            counts = np.bincount(np.searchsorted(np.array(r["edges"]), X[c].values, side="right"),
                                 minlength=len(r["fracs"]))
            out[c] = M.psi(r["fracs"], counts / max(counts.sum(), 1))
        else:
            cats = sorted(set(r["fracs"]) | set(X[c].astype(str).unique()))
            ref_f = [r["fracs"].get(k, 0.0) for k in cats]
            cur = X[c].astype(str).value_counts(normalize=True)
            out[c] = M.psi(ref_f, [float(cur.get(k, 0.0)) for k in cats])
    return out


def status_of(psi_max, cal_ratio, n_events):
    s = "ok"
    if psi_max >= PSI_ALERT:
        s = "alert"
    elif psi_max >= PSI_WATCH:
        s = "watch"
    if n_events >= MIN_EVENTS:
        if not (CAL_ALERT[0] <= cal_ratio <= CAL_ALERT[1]):
            s = "alert"
        elif not (CAL_WATCH[0] <= cal_ratio <= CAL_WATCH[1]) and s == "ok":
            s = "watch"
    return s


def check(model, ref, df, recent_snapshots=4, outcome_weeks=12):
    """df: churn frame (with labels where matured) for ONE run. Returns a JSON-able report."""
    dates = sorted(df["snapshot_date"].unique())
    cur = df[df["snapshot_date"].isin(dates[-recent_snapshots:])]
    psi = feature_psi(ref, C.featurize(cur))
    matured = df[df["label_matured"] == True]  # noqa: E712
    md = sorted(matured["snapshot_date"].unique())[-outcome_weeks:]
    recent = matured[matured["snapshot_date"].isin(md)]
    rep = dict(as_of=str(dates[-1]), psi={k: round(v, 4) for k, v in psi.items()},
               psi_max=round(max(psi.values()), 4), psi_worst=max(psi, key=psi.get))
    if len(recent):
        y = recent["churned_within_30d"].astype(int).values
        p = C.predict(model, recent)
        ratio = float(y.mean() / max(p.mean(), 1e-9))
        rep.update(outcome=dict(n=int(len(y)), events=int(y.sum()), actual=float(y.mean()), predicted=float(p.mean()),
                                ratio=ratio, auc=M.auc(y, p), weeks=len(md)),
                   train_base_rate=ref.get("_base_rate"))
        rep["status"] = status_of(rep["psi_max"], ratio, int(y.sum()))
    else:
        rep["outcome"] = None
        rep["status"] = status_of(rep["psi_max"], 1.0, 0)
    msgs = []
    if rep["psi_max"] >= PSI_WATCH:
        msgs.append(f"inputs moved: {rep['psi_worst']} has PSI {rep['psi_max']:.2f}")
    o = rep.get("outcome")
    if o and o["events"] >= MIN_EVENTS and not (CAL_WATCH[0] <= o["ratio"] <= CAL_WATCH[1]):
        msgs.append(f"actual churn is {o['ratio']:.2f}x what the model predicted")
    rep["messages"] = msgs
    rep["recommendation"] = {"ok": "No action. Keep the champion.",
                             "watch": "Watch it. Retrain if this holds next week.",
                             "alert": "Retrain on recent data and let a challenger prove itself."}[rep["status"]]
    return rep
