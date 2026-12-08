"""
Run the simulation and write bronze tables to Postgres.

  python -m engine.run --policy engine/policies/story.yaml --days 730 --fast
  python -m engine.run --policy engine/policies/story.yaml --live      # 10 s per sim-day

Decisions come from the policy file (inserted into bronze.decisions) and from
anything else that inserts into bronze.decisions while the run is going (the
dashboard, later). The engine applies each decision on its effective day.
"""
import argparse
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import psycopg
import yaml

from .sim import Sim

HERE = Path(__file__).resolve().parent
LEDGER_COLS = [
    "run_id", "sim_date", "day_index", "leads", "trials_started", "new_customers",
    "reactivated_customers", "churned_customers", "active_paying", "active_trials",
    "mrr", "new_mrr", "reactivation_mrr", "expansion_mrr", "contraction_mrr",
    "churn_mrr", "revenue_collected", "marketing_spend", "winback_spend",
    "infra_cost", "support_cost", "payment_fees", "tickets_opened", "payment_failures",
    "popularity",
]


def dsn() -> str:
    return os.environ.get(
        "DATABASE_URL", "postgresql://streamflow:streamflow@localhost:5433/streamflow")


def load_params(path=None) -> dict:
    with open(path or HERE / "params.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_policy(path) -> list:
    if not path:
        return []
    with open(path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    return doc.get("decisions", [])


def init_schema(conn):
    conn.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
    conn.commit()


def flush(conn, run_id, events, ledger_row):
    with conn.cursor() as cur:
        if events:
            with cur.copy(
                "COPY bronze.events (run_id, event_seq, sim_date, customer_id, event_type, payload) "
                "FROM STDIN"
            ) as cp:
                for seq, d, cid, et, payload in events:
                    cp.write_row((run_id, seq, d, cid, et, json.dumps(payload)))
        row = dict(ledger_row)
        row["run_id"] = run_id
        cols = ", ".join(LEDGER_COLS)
        ph = ", ".join(f"%({c})s" for c in LEDGER_COLS)
        cur.execute(f"INSERT INTO bronze.ledger_daily ({cols}) VALUES ({ph})", row)


def pending_decisions(conn, run_id, today):
    return conn.execute(
        """select decision_id, lever, params from bronze.decisions
           where run_id = %s and applied_date is null
             and (effective_date is null or effective_date <= %s)
           order by decision_id""",
        (run_id, today),
    ).fetchall()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id")
    ap.add_argument("--policy", help="YAML file with scheduled decisions")
    ap.add_argument("--params", help="override params.yaml")
    ap.add_argument("--starting-cash", type=float, help="override finance.starting_cash")
    ap.add_argument("--bankruptcy", action="store_true",
                    help="end the run (status 'bankrupt') when cash goes below zero")
    ap.add_argument("--decisions-json", help="JSON list of {lever, params, note} applied on day 0 "
                                             "(used by the dashboard's launch form)")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--days", type=int, default=730)
    ap.add_argument("--live", action="store_true", help="pace the clock in real time")
    ap.add_argument("--seconds-per-day", type=float)
    ap.add_argument("--fast", action="store_true", help="no pacing (backfill)")
    ap.add_argument("--replace", action="store_true", help="delete an existing run with this id")
    a = ap.parse_args(argv)

    params = load_params(a.params)
    if a.starting_cash is not None:
        params["finance"]["starting_cash"] = a.starting_cash
    if a.bankruptcy:
        params["finance"]["bankruptcy_enabled"] = True
    seed = a.seed if a.seed is not None else params["run"]["seed"]
    start = params["run"]["start_date"]
    if not isinstance(start, date):
        start = date.fromisoformat(str(start))
    spd = 0.0 if a.fast else (
        a.seconds_per_day if a.seconds_per_day is not None else params["sim"]["seconds_per_day"])
    if not a.live and a.seconds_per_day is None:
        spd = 0.0
    policy_name = Path(a.policy).stem if a.policy else "none"
    run_id = a.run_id or f"{policy_name}_s{seed}"

    with psycopg.connect(dsn()) as conn:
        init_schema(conn)
        exists = conn.execute("select 1 from bronze.run where run_id=%s", (run_id,)).fetchone()
        if exists:
            if not a.replace:
                sys.exit(f"run_id '{run_id}' already exists. Use --replace or a new --run-id.")
            for t in ("events", "decisions", "ledger_daily", "run_state", "run"):
                conn.execute(f"delete from bronze.{t} where run_id=%s", (run_id,))
        conn.execute(
            "insert into bronze.run (run_id, seed, policy, params) values (%s,%s,%s,%s)",
            (run_id, seed, policy_name, json.dumps(params, default=str)))
        for d in load_policy(a.policy):
            conn.execute(
                "insert into bronze.decisions (run_id, effective_date, lever, params, source) "
                "values (%s,%s,%s,%s,'policy')",
                (run_id, d["date"], d["lever"], json.dumps(d.get("params", {}), default=str)))
        for d in json.loads(a.decisions_json or "[]"):
            conn.execute(
                "insert into bronze.decisions (run_id, effective_date, lever, params, source, note) "
                "values (%s,%s,%s,%s,'dashboard',%s)",
                (run_id, start, d["lever"], json.dumps(d.get("params", {}), default=str), d.get("note")))
        conn.execute(
            "insert into bronze.run_state (run_id, sim_date, day_index, status, seconds_per_day) "
            "values (%s,%s,0,'running',%s)", (run_id, start, spd))
        conn.commit()

        sim = Sim(params, seed, start)
        cash = float(params["finance"]["starting_cash"])
        bankruptcy = bool(params["finance"]["bankruptcy_enabled"])
        wall0 = time.monotonic()
        batch = 30 if spd == 0 else 1
        print(f"[engine] run_id={run_id} seed={seed} days={a.days} pace={'fast' if spd == 0 else f'{spd}s/day'}")

        for day in range(a.days):
            today = sim.date_of(day)
            # pause / stop control from the dashboard
            while True:
                status = conn.execute(
                    "select status from bronze.run_state where run_id=%s", (run_id,)).fetchone()[0]
                if status == "paused":
                    time.sleep(1.0)
                    wall0 += 1.0   # paused time must not count toward the pacing schedule
                    continue
                break
            if status == "stopped":
                print("[engine] stopped by control table")
                break

            for did, lever, p in pending_decisions(conn, run_id, today):
                sim.apply_decision(day, lever, p)
                conn.execute("update bronze.decisions set applied_date=%s where decision_id=%s",
                             (today, did))
            ledger = sim.step(day)
            flush(conn, run_id, sim.drain(), ledger)
            cash += (ledger["revenue_collected"] - ledger["marketing_spend"] - ledger["winback_spend"]
                     - ledger["infra_cost"] - ledger["support_cost"] - ledger["payment_fees"])
            broke = bankruptcy and cash < 0
            conn.execute(
                "update bronze.run_state set sim_date=%s, day_index=%s, updated_at=now() "
                "where run_id=%s", (today, day, run_id))
            if (day + 1) % batch == 0:
                conn.commit()
            if spd > 0:
                conn.commit()
                wait = wall0 + (day + 1) * spd - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
            if broke:
                conn.execute("update bronze.run_state set status='bankrupt', updated_at=now() "
                             "where run_id=%s", (run_id,))
                conn.commit()
                print(f"[engine] BANKRUPT on {today}: cash {cash:,.2f}")
                break
            if (day + 1) % 90 == 0:
                print(f"[engine] {today}  paying={ledger['active_paying']}  mrr={ledger['mrr']:.2f}")

        conn.execute("update bronze.run_state set status='finished', updated_at=now() "
                     "where run_id=%s and status='running'", (run_id,))
        conn.commit()
        print("[engine] done")


if __name__ == "__main__":
    main()
