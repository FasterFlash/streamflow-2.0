"""Small, dependency-light metrics and statistics shared by the three models."""
import numpy as np


def auc(y, p):
    y = np.asarray(y, float)
    p = np.asarray(p, float)
    n1, n0 = y.sum(), len(y) - y.sum()
    if n1 == 0 or n0 == 0:
        return float("nan")
    order = np.argsort(p, kind="mergesort")
    ranks = np.empty(len(p))
    ps = p[order]
    # average ranks for ties
    i = 0
    r = np.empty(len(p))
    while i < len(p):
        j = i
        while j + 1 < len(p) and ps[j + 1] == ps[i]:
            j += 1
        r[i:j + 1] = (i + j) / 2.0 + 1
        i = j + 1
    ranks[order] = r
    return float((ranks[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def logloss_vec(y, p, eps=1e-6):
    p = np.clip(np.asarray(p, float), eps, 1 - eps)
    y = np.asarray(y, float)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def brier(y, p):
    return float(np.mean((np.asarray(p, float) - np.asarray(y, float)) ** 2))


def average_precision(y, p):
    y = np.asarray(y, float)
    order = np.argsort(-np.asarray(p, float), kind="mergesort")
    ys = y[order]
    tp = np.cumsum(ys)
    prec = tp / np.arange(1, len(ys) + 1)
    return float((prec * ys).sum() / max(ys.sum(), 1))


def calibration_table(y, p, bins=10):
    """Equal-count bins of predicted risk: mean predicted vs observed rate."""
    y = np.asarray(y, float)
    p = np.asarray(p, float)
    order = np.argsort(p, kind="mergesort")
    out = []
    for chunk in np.array_split(order, bins):
        if len(chunk):
            out.append(dict(pred=float(p[chunk].mean()), obs=float(y[chunk].mean()), n=int(len(chunk))))
    return out


def decile_lift(y, p):
    """Rows: decile 1 = riskiest 10%. lift = share of churners found / share of customers."""
    y = np.asarray(y, float)
    order = np.argsort(-np.asarray(p, float), kind="mergesort")
    tot = max(y.sum(), 1)
    out = []
    for k, chunk in enumerate(np.array_split(order, 10), start=1):
        out.append(dict(decile=k, rate=float(y[chunk].mean()), share_of_churners=float(y[chunk].sum() / tot)))
    return out


def roc_points(y, p, n=40):
    y = np.asarray(y, float)
    p = np.asarray(p, float)
    order = np.argsort(-p, kind="mergesort")
    ys = y[order]
    tpr = np.concatenate([[0], np.cumsum(ys) / max(ys.sum(), 1)])
    fpr = np.concatenate([[0], np.cumsum(1 - ys) / max((1 - ys).sum(), 1)])
    idx = np.unique(np.linspace(0, len(tpr) - 1, n).astype(int))
    return dict(fpr=fpr[idx].tolist(), tpr=tpr[idx].tolist())


def cluster_bootstrap_mean(values, clusters, n_boot=400, seed=0):
    """Mean of `values` with a 90% interval that resamples whole clusters (e.g. customers), because
    several rows for the same customer are not independent evidence."""
    values = np.asarray(values, float)
    _, inv = np.unique(clusters, return_inverse=True)
    k = inv.max() + 1
    s = np.bincount(inv, weights=values, minlength=k)
    n = np.bincount(inv, minlength=k).astype(float)
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, k, size=(n_boot, k))
    means = s[draws].sum(1) / n[draws].sum(1)
    return float(values.mean()), float(np.quantile(means, 0.05)), float(np.quantile(means, 0.95))


def psi(ref_fracs, cur_fracs, eps=1e-4):
    """Population stability index between two aligned bin-share vectors."""
    a = np.clip(np.asarray(ref_fracs, float), eps, None)
    b = np.clip(np.asarray(cur_fracs, float), eps, None)
    a, b = a / a.sum(), b / b.sum()
    return float(np.sum((b - a) * np.log(b / a)))
