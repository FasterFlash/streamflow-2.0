"""MRR forecast, 30 / 60 / 90 days ahead, judged by rolling-origin backtests (forecast from a past date,
compare with what really happened). Three candidates, from dumb to structural:

  flat    next 90 days look like today
  trend   today's MRR plus the recent slope, damped so it does not run away
  bridge  who is still here + who arrives: existing MRR decays with each customer's own churn
          probability (from the churn model), new MRR keeps arriving at the recent pace and decays too

The interval is empirical: the spread of log(actual / forecast) the model showed in the backtest.
"""
import numpy as np

H = 90
CHECK_H = (30, 60, 90)
HIST = 90


def mrr_series(events):
    """Daily MRR and daily MRR gained from new/returning customers, from the event log alone."""
    start = min(e[1] for e in events)
    last = max(e[1] for e in events)
    n = (last - start).days + 1
    delta = np.zeros(n)
    gain = np.zeros(n)
    for _, d, _, et, p in events:
        if "mrr_after" in p and "mrr_before" in p:
            i = (d - start).days
            dm = p["mrr_after"] - p["mrr_before"]
            delta[i] += dm
            if et == "subscription_started":
                gain[i] += dm
    return np.cumsum(delta), gain, start


def f_flat(m, o, hz=H, **_):
    return np.full(hz, m[o])


def f_trend(m, o, hz=H, window=56, phi=0.98, **_):
    slope = (m[o] - m[max(o - window, 0)]) / min(window, max(o, 1))
    steps = np.cumsum(phi ** np.arange(1, hz + 1))
    return m[o] + slope * steps


def f_bridge(m, o, hz=H, gain=None, mrr_i=None, p_i=None, p_new=0.05, gain_window=56, growth=0.0, **_):
    """growth = monthly growth of the arrival pace (a young business keeps getting better at acquiring)."""
    h = np.arange(1, hz + 1)
    existing = (mrr_i[:, None] * (1 - p_i[:, None]) ** (h[None, :] / 30.0)).sum(0)
    g = gain[max(o - gain_window + 1, 0):o + 1].sum() / min(gain_window, o + 1)
    arrivals = g * (1 + growth) ** (h / 30.0)                    # MRR arriving on future day k
    s_new = (1 - p_new) ** (np.arange(hz) / 30.0)               # share of a new customer's MRR left after j days
    return existing + np.convolve(arrivals, s_new)[:hz]


GRIDS = {
    "flat": [dict()],
    "trend": [dict(window=w, phi=f) for w in (28, 56, 84) for f in (0.95, 0.98, 1.0)],
    "bridge": [dict(gain_window=w, growth=g) for w in (28, 56, 84) for g in (0.0, 0.05, 0.10, 0.15)],
}
FUNCS = {"flat": f_flat, "trend": f_trend, "bridge": f_bridge}


class Forecaster:
    """What gets pickled in the registry: a method name, its tuned settings and its error spread."""

    def __init__(self, name, params, spread=None, bias=None):
        self.name, self.params, self.spread, self.bias = name, params, spread or {}, bias or {}

    def path(self, m, o, **ctx):
        p = FUNCS[self.name](m, o, **{**ctx, **self.params})
        if self.bias:                      # remove the typical over/under-shoot seen on the tuning origins
            h = np.arange(1, len(p) + 1)
            p = p * np.exp(np.interp(h, [0] + list(CHECK_H), [0.0] + [self.bias.get(k, 0.0) for k in CHECK_H]))
        return p

    def band(self, point):
        """80% interval from backtest log-errors, interpolated across horizons."""
        hs = [0] + list(CHECK_H)
        lo = [0.0] + [self.spread.get(h, (0, 0))[0] for h in CHECK_H]
        hi = [0.0] + [self.spread.get(h, (0, 0))[1] for h in CHECK_H]
        h = np.arange(1, len(point) + 1)
        return point * np.exp(np.interp(h, hs, lo)), point * np.exp(np.interp(h, hs, hi))


def origin_context(snap_df, p_scores, o_date):
    """Customer-level inputs for the bridge at one origin date."""
    sel = snap_df["snapshot_date"].values == o_date
    return dict(mrr_i=snap_df["mrr"].values[sel].astype(float), p_i=p_scores[sel],
                p_new=float(np.mean(p_scores[sel & (snap_df["customer_age_days"].values < 90)])
                            if (sel & (snap_df["customer_age_days"].values < 90)).any() else np.mean(p_scores[sel])))


def backtest_errors(model, series, origins_ctx, origins, horizons=CHECK_H):
    """Absolute % error (rows = origins, cols = horizons) and signed log errors."""
    m, gain = series
    ape, logerr = [], []
    for o, ctx in zip(origins, origins_ctx):
        path = model.path(m, o, gain=gain, **ctx)
        a, l = [], []
        for hz in horizons:
            if o + hz >= len(m):
                a.append(np.nan)
                l.append(np.nan)
                continue
            act, fc = m[o + hz], path[hz - 1]
            a.append(abs(fc - act) / max(act, 1.0))
            l.append(np.log(max(act, 1.0) / max(fc, 1.0)))
        ape.append(a)
        logerr.append(l)
    return np.array(ape), np.array(logerr)
