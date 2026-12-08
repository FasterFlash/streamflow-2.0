"""Win-back uplift: WHO does an email actually change?

A plain response model would pick the people most likely to come back, but many of those come back anyway
(organic return). Uplift asks the causal question: P(return | email) - P(return | no email), per person.

Training data comes from campaigns run with a HOLDOUT: the moment a churned customer becomes reachable, a
coin flip decides "email group" or "holdout" (never emailed, logged as winback_holdout). That is a real
randomised experiment. One unit per churn: treated = first email sent, control = holdout; outcome = came
back (by any route, emailed or not) within 30 days of that moment.

Models are "T-learners": one model of return odds for treated units, one for untreated, uplift = difference.
"""
import math
from collections import defaultdict

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, OrdinalEncoder, StandardScaler

WINDOW = 30           # outcome window in days after the contact moment
NUM = ["days_since_churn", "recency", "involuntary", "log_mrr", "log_tenure", "log_sessions", "log_base"]
CAT = ["plan", "channel"]


def _feat(day, c0, invol, mrr, plan, channel, tenure, sessions, base=0):
    d = day - c0
    return dict(days_since_churn=d, recency=math.exp(-d / 30.0), involuntary=float(invol),
                log_mrr=math.log1p(mrr), log_tenure=math.log1p(max(tenure, 0)),
                log_sessions=math.log1p(sessions), log_base=math.log1p(base), plan=plan, channel=channel)


def _index(events):
    """Collect per-customer facts from engine-style event tuples (seq, date, customer_id, type, payload)."""
    start = min(e[1] for e in events)
    day = lambda d: (d - start).days
    lead, chan = {}, {}
    sess = defaultdict(list)
    churns = defaultdict(list)      # cid -> [(day, reason, mrr, plan)]
    starts = defaultdict(list)      # cid -> [(day, source)]
    emails = defaultdict(list)      # cid -> [day]
    holds = defaultdict(list)       # cid -> [day]
    for _, d, cid, et, p in events:
        t = day(d)
        if et == "lead_created":
            lead[cid] = t
            chan[cid] = p["channel"]
        elif et == "usage_week":
            sess[cid].append((t, p["sessions"]))
        elif et == "subscription_churned":
            churns[cid].append((t, p["reason"], p["mrr_before"], p["plan"]))
        elif et == "subscription_started":
            starts[cid].append((t, p["source"]))
        elif et == "winback_email_sent":
            emails[cid].append(t)
        elif et == "winback_holdout":
            holds[cid].append(t)
    last_day = day(max(e[1] for e in events))
    net = np.zeros(last_day + 2)                    # paying customers: +1 at each start, -1 at each churn
    for cl in churns.values():
        for c in cl:
            net[c[0]] -= 1
    for sl in starts.values():
        for t_, _s in sl:
            net[t_] += 1
    base = np.cumsum(net)
    return dict(base=base, lead=lead, chan=chan, sess=sess, churns=churns, starts=starts, emails=emails,
                holds=holds, last_day=last_day, start=start)


def _spells(ix):
    """Yield (cid, churn_day, reason, mrr, plan, return_day or None) for every churn."""
    for cid, cl in ix["churns"].items():
        st = sorted(ix["starts"].get(cid, []))
        for (c0, reason, mrr, plan) in cl:
            ret = next((t for t, _ in st if t > c0), None)
            yield cid, c0, reason, mrr, plan, ret


def _sessions_before(ix, cid, c0):
    return sum(s for t, s in ix["sess"].get(cid, []) if c0 - 28 < t <= c0)


def build_units(events, run_id=""):
    """One row per churn that entered the experiment. Returns (DataFrame, diagnostics)."""
    if not events:
        return pd.DataFrame(), dict(emails=0, holdouts=0, units=0)
    ix = _index(events)
    rows = []
    for cid, c0, reason, mrr, plan, ret in _spells(ix):
        nxt = ret if ret is not None else 10 ** 9
        hold = [t for t in ix["holds"].get(cid, []) if c0 <= t < nxt]
        mail = [t for t in ix["emails"].get(cid, []) if c0 <= t < nxt]
        if hold and mail:
            raise ValueError(f"customer {cid} is both held out and emailed")
        if not (hold or mail):
            continue
        t0 = min(hold or mail)
        if t0 + WINDOW > ix["last_day"]:                      # outcome not observable yet
            continue
        r = _feat(t0, c0, reason == "involuntary", mrr, plan, ix["chan"].get(cid, "organic"),
                  c0 - ix["lead"].get(cid, c0), _sessions_before(ix, cid, c0), ix["base"][t0])
        r.update(run_id=run_id, customer_id=cid, day=t0, treated=int(bool(mail)),
                 y=int(ret is not None and t0 < ret <= t0 + WINDOW))
        rows.append(r)
    df = pd.DataFrame(rows)
    diag = dict(emails=sum(len(v) for v in ix["emails"].values()),
                holdouts=sum(len(v) for v in ix["holds"].values()), units=len(df),
                treated=int(df["treated"].sum()) if len(df) else 0)
    return df, diag


def candidates(events, as_of_day=None):
    """Churned customers who could get a first email on `as_of_day` (default: last day of the log)."""
    ix = _index(events)
    t = ix["last_day"] if as_of_day is None else as_of_day
    out = []
    for cid, c0, reason, mrr, plan, ret in _spells(ix):
        if c0 > t or (ret is not None and ret <= t) or t - c0 > MAX_DAYS:
            continue
        if any(c0 <= x <= t for x in ix["emails"].get(cid, [])):
            continue
        r = _feat(t, c0, reason == "involuntary", mrr, plan, ix["chan"].get(cid, "organic"),
                  c0 - ix["lead"].get(cid, c0), _sessions_before(ix, cid, c0), ix["base"][t])
        r.update(customer_id=cid, reason=reason, mrr_lost=mrr, churn_day=c0)
        out.append(r)
    return pd.DataFrame(out), ix["start"], t


MAX_DAYS = 120   # the engine stops emailing 120 days after churn

# ----------------------------------------------------------------------------- models
def _pipe(kind):
    if kind == "t_logistic":
        pre = ColumnTransformer([("n", StandardScaler(), NUM), ("c", OneHotEncoder(handle_unknown="ignore"), CAT)])
        return Pipeline([("pre", pre), ("m", LogisticRegression(C=0.3, max_iter=1000))])
    pre = ColumnTransformer([("n", "passthrough", NUM),
                             ("c", OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=-1), CAT)])
    return Pipeline([("pre", pre), ("m", HistGradientBoostingClassifier(
        max_depth=3, learning_rate=0.05, max_iter=120, min_samples_leaf=80, l2_regularization=5.0, random_state=0))])


class TLearner:
    def __init__(self, kind):
        self.kind = kind

    def fit(self, units):
        t = units[units["treated"] == 1]
        c = units[units["treated"] == 0]
        self.m1 = _pipe(self.kind).fit(t[NUM + CAT], t["y"])
        self.m0 = _pipe(self.kind).fit(c[NUM + CAT], c["y"])
        return self

    def predict(self, X):
        p1 = self.m1.predict_proba(X[NUM + CAT])[:, 1]
        p0 = self.m0.predict_proba(X[NUM + CAT])[:, 1]
        return p1, p0, p1 - p0


# ----------------------------------------------------------------------------- evaluation
GRID = np.linspace(0.05, 1.0, 20)


def _qini_curve(score, t, y, w):
    """Incremental returns if we emailed the top-f share by `score`, using randomised treated/untreated units."""
    order = np.argsort(-score, kind="mergesort")
    t, y, w = t[order], y[order], w[order]
    nt, nc = np.cumsum(w * t), np.cumsum(w * (1 - t))
    yt, yc = np.cumsum(w * t * y), np.cumsum(w * (1 - t) * y)
    inc = yt - yc * np.where(nc > 0, nt / np.maximum(nc, 1e-9), 0)
    cum = np.cumsum(w)
    idx = np.searchsorted(cum, GRID * cum[-1], side="left").clip(0, len(cum) - 1)
    return inc[idx], inc[-1]


def qini_stats(score, t, y, w=None):
    w = np.ones(len(score)) if w is None else w
    curve, total = _qini_curve(np.asarray(score, float), np.asarray(t, float), np.asarray(y, float), np.asarray(w, float))
    qini = float(np.mean(curve - GRID * total))
    top30 = float(curve[np.searchsorted(GRID, 0.30)] / total) if total > 0 else float("nan")
    return dict(qini=qini, total_incremental=float(total), top30_capture=top30, curve=(curve).tolist())


def qini_bootstrap_diff(score_a, score_b, units, n_boot=300, seed=1):
    """Paired cluster bootstrap (by customer) of qini(a) - qini(b)."""
    t, y = units["treated"].values.astype(float), units["y"].values.astype(float)
    key = (units["run_id"].astype(str) + "|" + units["customer_id"].astype(str)).values
    _, inv = np.unique(key, return_inverse=True)
    k = inv.max() + 1
    rng = np.random.default_rng(seed)
    diffs = []
    for _ in range(n_boot):
        cnt = np.bincount(rng.integers(0, k, k), minlength=k).astype(float)
        w = cnt[inv]
        diffs.append(qini_stats(score_a, t, y, w)["qini"] - qini_stats(score_b, t, y, w)["qini"])
    base = qini_stats(score_a, t, y)["qini"] - qini_stats(score_b, t, y)["qini"]
    return float(base), float(np.quantile(diffs, 0.05)), float(np.quantile(diffs, 0.95))


def heuristic_score(units):
    """What a sensible marketer does without a model: email the most recent churners first."""
    return -units["days_since_churn"].values.astype(float)
