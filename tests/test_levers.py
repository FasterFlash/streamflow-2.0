"""The dashboard's 'in force' display must agree with what the engine really holds."""
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))

import pytest  # noqa: E402

import levers  # noqa: E402
from engine.run import load_params  # noqa: E402
from engine.sim import Sim  # noqa: E402

SEQ = [
    (0, "trial_campaign", {"enabled": True}),
    (3, "set_price", {"plan": "basic", "price": 12.0}),
    (5, "marketing_spend", {"daily": 150}),
    (8, "offer_discount", {"plan": "basic", "pct": 0.3, "audience": "new", "months": 3}),
    (9, "offer_discount", {"plan": "all", "pct": 0.1, "audience": "new", "months": 2, "days": 20}),
    (20, "winback_campaign", {"daily_spend": 40, "discount_pct": 0.25, "months": 3}),
    (25, "end_discount", {}),
    (30, "stop_winback", {}),
    (31, "trial_campaign", {"enabled": False}),
    (40, "trial_window", {"start": "2020-03-01", "end": "2020-03-31"}),
    (45, "trial_window", {"start": "2020-02-01", "end": "2020-02-20"}),   # start in the past: clipped to today
]


def test_replay_matches_engine_state():
    params = load_params()
    sim = Sim(params, 42, date(2020, 1, 1))
    applied = []
    for day, lever, p in SEQ:
        clean = levers.validate(lever, p)
        sim.apply_decision(day, lever, clean)
        applied.append((date(2020, 1, 1) + timedelta(days=day), lever, clean))
        shown = levers.replay(params, applied)
        for d in range(day, day + 90, 7):               # same answer on every future day
            assert levers.replay(params, applied, today=date(2020, 1, 1) + timedelta(days=d))["trial_on"] \
                == sim.trial_active(d), (day, d)
        assert shown["prices"] == sim.prices
        assert shown["marketing_spend"] == sim.marketing_spend
        assert len(shown["offers"]) == len(sim.offers)
        assert [o["pct"] for o in shown["offers"]] == [o["pct"] for o in sim.offers]
        assert (shown["winback"] is None) == (sim.winback is None)


@pytest.mark.parametrize("lever,p", [
    ("set_price", {"plan": "gold", "price": 10}),
    ("set_price", {"plan": "basic", "price": 0}),
    ("set_price", {"plan": "basic", "price": 5000}),
    ("marketing_spend", {"daily": -1}),
    ("offer_discount", {"plan": "basic", "pct": 1.5}),
    ("winback_campaign", {"daily_spend": 99999}),
    ("trial_window", {"start": "2020-03-10", "end": "2020-03-01"}),
    ("teleport", {}),
])
def test_validation_rejects_nonsense(lever, p):
    with pytest.raises(ValueError):
        levers.validate(lever, p)
