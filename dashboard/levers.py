"""Lever validation + a display-only replay of "what is in force". No DB, no Streamlit.

replay() mirrors engine.sim.Sim.apply_decision; tests/test_levers.py checks that the two
agree, so the dashboard cannot drift from what the engine really does.
"""
from datetime import date, timedelta

PLANS = ("basic", "pro")


def validate(lever: str, p: dict) -> dict:
    """Return a cleaned params dict or raise ValueError. The engine trusts what it is given."""
    def num(key, lo, hi, default=None):
        v = p.get(key, default)
        if v is None:
            raise ValueError(f"{key} is required")
        v = float(v)
        if not lo <= v <= hi:
            raise ValueError(f"{key} must be between {lo} and {hi}")
        return v

    if lever == "trial_campaign":
        return {"enabled": bool(p["enabled"])}
    if lever == "trial_window":
        a, b = date.fromisoformat(str(p["start"])), date.fromisoformat(str(p["end"]))
        if b < a:
            raise ValueError("trial window must end on or after its start")
        if (b - a).days > 730:
            raise ValueError("trial window is limited to two years")
        return {"start": a.isoformat(), "end": b.isoformat()}
    if lever == "set_price":
        if p.get("plan") not in PLANS:
            raise ValueError("plan must be basic or pro")
        return {"plan": p["plan"], "price": num("price", 1, 200)}
    if lever == "marketing_spend":
        return {"daily": num("daily", 0, 5000)}
    if lever == "offer_discount":
        if p.get("plan", "all") not in PLANS + ("all",):
            raise ValueError("plan must be basic, pro or all")
        out = {"plan": p.get("plan", "all"), "pct": num("pct", 0.01, 0.9),
               "audience": "new", "months": int(num("months", 1, 12, 3))}
        if p.get("days"):
            out["days"] = int(num("days", 1, 365))
        return out
    if lever in ("end_discount", "stop_winback"):
        return {}
    if lever == "winback_campaign":
        out = {"daily_spend": num("daily_spend", 0, 2000),
               "discount_pct": num("discount_pct", 0, 0.9, 0),
               "months": int(num("months", 1, 12, 3))}
        if p.get("holdout_pct"):                       # optional control group (see ml/uplift.py)
            out["holdout_pct"] = num("holdout_pct", 0, 0.9)
        return out
    raise ValueError(f"unknown lever: {lever}")


def default_state(params: dict) -> dict:
    return {"trial_windows": [],      # [(first_date, last_date or None for open-ended)]
            "prices": dict(params["catalog"]["list"]),
            "marketing_spend": float(params["leads"]["baseline_marketing_spend_per_day"]),
            "offers": [], "winback": None}


def apply(state: dict, lever: str, p: dict, on_date):
    if lever == "trial_campaign":
        if p["enabled"]:
            state["trial_windows"].append((on_date, None))
        else:
            state["trial_windows"].clear()
    elif lever == "trial_window":
        state["trial_windows"].append(
            (max(on_date, date.fromisoformat(str(p["start"]))), date.fromisoformat(str(p["end"]))))
    elif lever == "set_price":
        state["prices"][p["plan"]] = float(p["price"])
    elif lever == "marketing_spend":
        state["marketing_spend"] = float(p["daily"])
    elif lever == "offer_discount":
        d = p.get("days")
        state["offers"].append({
            "plan": p.get("plan", "all"), "pct": float(p["pct"]),
            "months": int(p.get("months", 3)),
            "until": None if d is None else on_date + timedelta(days=int(d))})
    elif lever == "end_discount":
        state["offers"].clear()
    elif lever == "winback_campaign":
        spend = float(p.get("daily_spend", 0))
        state["winback"] = None if spend <= 0 else {
            "spend": spend, "pct": float(p.get("discount_pct", 0)),
            "months": int(p.get("months", 3)),
            "holdout": float(p.get("holdout_pct", 0))}
    elif lever == "stop_winback":
        state["winback"] = None
    return state


def replay(params: dict, applied: list, today=None) -> dict:
    """applied: [(applied_date, lever, params)] in the order the engine applied them."""
    st = default_state(params)
    for on_date, lever, p in applied:
        apply(st, lever, p, on_date)
    if today is not None:
        st["trial_on"] = trial_on(st, today)
        st["trial_windows"] = [w for w in st["trial_windows"] if w[1] is None or w[1] >= today]
        st["offers"] = [o for o in st["offers"] if o["until"] is None or today < o["until"]]
    return st


def trial_on(state: dict, day) -> bool:
    return any(a <= day and (b is None or day <= b) for a, b in state["trial_windows"])
