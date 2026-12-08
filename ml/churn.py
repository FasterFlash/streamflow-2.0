"""Churn hazard model: P(a paying customer cancels in the next 30 days), from as-of features.

Data: gold_customer_snapshot_weekly (features known on the snapshot date, proven leak-free by a dbt test)
joined to gold_churn_labels_30d (the target, only where the 30 days have passed).

Validation is by TIME, never by random rows: the earliest part of each run trains, a 30-day gap is
skipped (so no training label peeks past the cut), and the later part tests. Random row splits would
leak, because the same customer appears in many weekly snapshots.
"""
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OrdinalEncoder, OneHotEncoder, StandardScaler

from . import db, metrics as M

NUM = ["log_mrr", "log_age", "log_in_state", "cycles", "log_sessions", "sess_ratio",
       "tickets_30d", "payment_failures_56d", "early", "recent_churn"]
LAG_DAYS = 35          # a snapshot's 30-day label is only knowable 30 days later; 35 keeps a week of slack
DEFAULT_RECENT = 0.07
CAT = ["plan", "channel", "autopay"]
TRAIN_FRAC = 0.65
PURGE_DAYS = 30


def load(run_ids=None):
    sql = """
        select s.run_id, s.snapshot_date, s.customer_id, s.plan, s.mrr::float as mrr, s.channel,
               s.autopay::text as autopay, s.customer_age_days, s.days_in_state, s.payments_to_date,
               s.sessions_28d, s.sessions_prev_28d, s.tickets_30d, s.payment_failures_56d,
               l.label_matured, l.churned_within_30d
        from gold.gold_customer_snapshot_weekly s
        join gold.gold_churn_labels_30d l using (run_id, snapshot_date, customer_id)
        where s.state = 'paying' {where}
        order by s.run_id, s.snapshot_date, s.customer_id"""
    df = (db.q(sql.format(where="and s.run_id = any(%s)"), (list(run_ids),)) if run_ids
          else db.q(sql.format(where="")))
    return add_recent_churn(df)


def add_recent_churn(df):
    """Business-level context: the churn rate the company actually OBSERVED among customers who were
    snapshotted LAG_DAYS earlier (their 30-day outcome has played out by now, so using it is not leakage).
    It lets the model notice that the whole business has got better or worse (price change, bad month)."""
    df = df.copy()
    d = pd.to_datetime(df["snapshot_date"])
    df["_d"] = d
    rate = (df.assign(_y=df["churned_within_30d"].astype(float))
              .groupby(["run_id", "_d"])["_y"].mean().rename("recent_churn").reset_index())
    rate["_d"] = rate["_d"] + pd.Timedelta(days=LAG_DAYS)
    df = df.merge(rate, on=["run_id", "_d"], how="left")
    df["recent_churn"] = df["recent_churn"].fillna(DEFAULT_RECENT)
    return df.drop(columns="_d")


def featurize(df):
    f = pd.DataFrame(index=df.index)
    f["log_mrr"] = np.log1p(df["mrr"].astype(float))
    f["log_age"] = np.log1p(df["customer_age_days"].astype(float))
    f["log_in_state"] = np.log1p(df["days_in_state"].astype(float))
    f["cycles"] = df["payments_to_date"].astype(float).clip(upper=24)
    f["log_sessions"] = np.log1p(df["sessions_28d"].astype(float))
    f["sess_ratio"] = ((df["sessions_28d"].astype(float) + 1) / (df["sessions_prev_28d"].astype(float) + 1)).clip(0, 5)
    f["tickets_30d"] = df["tickets_30d"].astype(float)
    f["payment_failures_56d"] = df["payment_failures_56d"].astype(float)
    f["early"] = (df["customer_age_days"] < 60).astype(float)
    f["recent_churn"] = df["recent_churn"].astype(float)
    for c in CAT:
        f[c] = df[c].astype(str)
    return f[NUM + CAT]


def split_by_time(df, frac=TRAIN_FRAC, purge=PURGE_DAYS):
    """Per run: train = snapshots up to the `frac` point of that run's timeline; test = later than cut + purge."""
    tr, te = [], []
    for _, g in df.groupby("run_id"):
        d = pd.to_datetime(g["snapshot_date"])
        lo, hi = d.min(), d.max()
        cut = lo + (hi - lo) * frac
        tr.append(g[d <= cut])
        te.append(g[d > cut + pd.Timedelta(days=purge)])
    return pd.concat(tr), pd.concat(te)


def _pipeline(kind):
    if kind == "logistic":
        pre = ColumnTransformer([("n", StandardScaler(), NUM),
                                 ("c", OneHotEncoder(handle_unknown="ignore"), CAT)])
        return Pipeline([("pre", pre), ("m", LogisticRegression(C=0.5, max_iter=1000))])
    pre = ColumnTransformer([("n", "passthrough", NUM),
                             ("c", OrdinalEncoder(handle_unknown="use_encoded_value", unknown_value=-1), CAT)])
    gbm = HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=220, min_samples_leaf=60,
                                         l2_regularization=2.0, random_state=0)
    return Pipeline([("pre", pre), ("m", gbm)])


def fit(kind, train):
    X = featurize(train)
    y = train["churned_within_30d"].astype(int).values
    return _pipeline(kind).fit(X, y)


def predict(model, df):
    return model.predict_proba(featurize(df))[:, 1]


def reference_profile(train):
    """What 'normal' looked like at training time: decile edges and shares per numeric feature, category shares."""
    X = featurize(train)
    ref = {}
    for c in NUM:
        v = X[c].values
        edges = np.unique(np.quantile(v, np.linspace(0, 1, 11)[1:-1]))
        counts = np.bincount(np.searchsorted(edges, v, side="right"), minlength=len(edges) + 1)
        ref[c] = dict(kind="num", edges=edges.tolist(), fracs=(counts / counts.sum()).tolist())
    for c in CAT:
        vc = X[c].value_counts(normalize=True)
        ref[c] = dict(kind="cat", fracs={str(k): float(v) for k, v in vc.items()})
    ref["_base_rate"] = float(train["churned_within_30d"].astype(int).mean())
    return ref


def evaluate(model_preds, y):
    p = np.asarray(model_preds, float)
    y = np.asarray(y, int)
    ll = M.logloss_vec(y, p)
    lift = M.decile_lift(y, p)
    return dict(auc=M.auc(y, p), avg_precision=M.average_precision(y, p), logloss=float(ll.mean()),
                brier=M.brier(y, p), base_rate=float(y.mean()), mean_pred=float(p.mean()),
                top_decile_lift=lift[0]["rate"] / max(float(y.mean()), 1e-9),
                top_decile_share=lift[0]["share_of_churners"], n=int(len(y)))


def curves(model_preds, y):
    return dict(roc=M.roc_points(y, model_preds), calibration=M.calibration_table(y, model_preds),
                deciles=M.decile_lift(y, model_preds))


def drivers(model, df, ref, k=2):
    """Per customer: the features whose move to a 'typical' value would lower predicted risk the most."""
    X = featurize(df)
    base = model.predict_proba(X)[:, 1]
    gains = {}
    for c in NUM + CAT:
        Xc = X.copy()
        if c in NUM:
            edges = ref[c]["edges"]
            mid = edges[len(edges) // 2] if edges else 0.0
            Xc[c] = mid
        else:
            fr = ref[c]["fracs"]
            Xc[c] = max(fr, key=fr.get)
        gains[c] = base - model.predict_proba(Xc)[:, 1]
    G = pd.DataFrame(gains)
    names = {"log_mrr": "plan price", "log_age": "customer age", "log_in_state": "time on this plan",
             "cycles": "billing cycles paid", "log_sessions": "low usage", "sess_ratio": "usage falling",
             "tickets_30d": "recent support tickets", "payment_failures_56d": "recent failed payments",
             "early": "new customer", "recent_churn": "business-wide churn trend", "plan": "plan", "channel": "signup channel", "autopay": "no autopay"}
    out = []
    for i in range(len(G)):
        row = G.iloc[i].sort_values(ascending=False)
        out.append([names[c] for c, v in row.items() if v > 0.002][:k])
    return out
