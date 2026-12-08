"""Data access + process control for the dashboard. No Streamlit imports, so it is testable."""
import os
import subprocess
import sys
import time
from pathlib import Path

import json

import pandas as pd
import psycopg
from psycopg.rows import dict_row

import levers

ROOT = Path(__file__).resolve().parents[1]
DSN = os.environ.get(
    "DATABASE_URL", "postgresql://streamflow:streamflow@localhost:5433/streamflow")


def q(sql: str, params=None) -> pd.DataFrame:
    """Run a read query and return a DataFrame (Decimals -> float)."""
    with psycopg.connect(DSN, row_factory=dict_row) as conn:
        cur = conn.execute(sql, params)
        cols = [d.name for d in cur.description]
        rows = cur.fetchall()
    df = pd.DataFrame(rows, columns=cols)
    for c in df.columns:
        if df[c].dtype == object and len(df) and df[c].map(
                lambda v: v.__class__.__name__ == "Decimal").any():
            df[c] = df[c].astype(float)
    return df


def execute(sql: str, params=None):
    with psycopg.connect(DSN) as conn:
        conn.execute(sql, params)
        conn.commit()


def ensure_schema():
    """Create the bronze tables if the database is empty (idempotent)."""
    with psycopg.connect(DSN) as conn:
        conn.execute((ROOT / "engine" / "schema.sql").read_text(encoding="utf-8"))
        conn.commit()


def table_exists(schema: str, name: str) -> bool:
    df = q("select 1 from information_schema.tables where table_schema=%s and table_name=%s",
           (schema, name))
    return len(df) > 0


def list_runs() -> pd.DataFrame:
    return q("""select r.run_id, r.policy, r.seed, s.status, s.sim_date, s.day_index,
                       s.seconds_per_day::float as seconds_per_day, s.updated_at
                from bronze.run r left join bronze.run_state s using (run_id)
                order by r.started_at desc""")


def run_state(run_id: str) -> dict:
    df = q("select * from bronze.run_state where run_id=%s", (run_id,))
    if df.empty:
        return {}
    d = df.iloc[0].to_dict()
    d["seconds_per_day"] = float(d["seconds_per_day"])
    return d


def set_status(run_id: str, status: str):
    execute("update bronze.run_state set status=%s, updated_at=now() "
            "where run_id=%s and status in ('running','paused')", (status, run_id))


def ledger(run_id: str) -> pd.DataFrame:
    return q("select * from bronze.ledger_daily where run_id=%s order by sim_date", (run_id,))


def gold(table: str, run_id: str) -> pd.DataFrame:
    if not table_exists("gold", table):
        return pd.DataFrame()
    return q(f"select * from gold.{table} where run_id=%s order by 2", (run_id,))


def decisions(run_id: str) -> pd.DataFrame:
    return q("""select decision_id, effective_date, applied_date, lever, params, source, note
                from bronze.decisions where run_id=%s order by decision_id""", (run_id,))


# ---- process control -------------------------------------------------------------

def run_params(run_id: str) -> dict:
    df = q("select params from bronze.run where run_id=%s", (run_id,))
    p = df.iloc[0]["params"]
    return json.loads(p) if isinstance(p, str) else p


def start_live_run(policy: str, seconds_per_day: float, days: int = 730,
                   initial: list | None = None, starting_cash: float | None = None,
                   bankruptcy: bool = False) -> str:
    """Spawn the engine as its own process. policy: 'none' or a file stem in engine/policies.
    initial: day-0 decisions [{lever, params, note}] (the launch form)."""
    run_id = f"live_{time.strftime('%d%H%M%S')}"
    cmd = [sys.executable, "-m", "engine.run", "--run-id", run_id, "--days", str(days),
           "--live", "--seconds-per-day", str(seconds_per_day)]
    if starting_cash is not None:
        cmd += ["--starting-cash", str(starting_cash)]
    if bankruptcy:
        cmd += ["--bankruptcy"]
    if initial:
        cmd += ["--decisions-json", json.dumps(
            [{"lever": d["lever"], "params": levers.validate(d["lever"], d["params"]),
              "note": d.get("note")} for d in initial])]
    if policy != "none":
        cmd += ["--policy", str(ROOT / "engine" / "policies" / f"{policy}.yaml")]
    log = open(ROOT / f"engine_{run_id}.log", "w")
    _engines.append(subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT))
    return run_id


_engines: list = []
_dbt_proc = {"p": None, "started": 0.0}


def dbt_running() -> bool:
    p = _dbt_proc["p"]
    return p is not None and p.poll() is None


def refresh_gold() -> bool:
    """Start `dbt run` in the background unless one is already running."""
    if dbt_running():
        return False
    env = dict(os.environ, DBT_PROFILES_DIR=str(ROOT / "dbt"))
    log = open(ROOT / "dbt_refresh.log", "w")
    _dbt_proc["p"] = subprocess.Popen(
        ["dbt", "run", "--exclude", "tag:ml"], cwd=ROOT / "dbt", env=env, stdout=log, stderr=subprocess.STDOUT)
    _dbt_proc["started"] = time.time()
    return True


def dbt_last_exit():
    p = _dbt_proc["p"]
    return None if p is None else p.poll()


# ---- decisions from the action console ------------------------------------------

def add_decision(run_id: str, lever: str, params: dict, note: str = ""):
    """Queue a decision. The engine applies it at the start of the next sim day."""
    st = run_state(run_id)
    if st.get("status") not in ("running", "paused"):
        raise ValueError("this run is not live")
    clean = levers.validate(lever, params)
    execute("insert into bronze.decisions (run_id, effective_date, lever, params, source, note) "
            "values (%s,NULL,%s,%s,'dashboard',%s)",
            (run_id, lever, json.dumps(clean), note.strip() or None))


def lever_state(run_id: str) -> dict:
    """What is in force now, replayed from the applied decisions (display only)."""
    run = q("select params from bronze.run where run_id=%s", (run_id,))
    params = run.iloc[0]["params"]
    if isinstance(params, str):
        params = json.loads(params)
    d = q("""select applied_date, lever, params from bronze.decisions
             where run_id=%s and applied_date is not null
             order by applied_date, decision_id""", (run_id,))
    applied = [(r.applied_date, r.lever, r.params if isinstance(r.params, dict)
                else json.loads(r.params)) for r in d.itertuples()]
    today = run_state(run_id).get("sim_date")
    return levers.replay(params, applied, today)


def wipe_all():
    """Back to nothingness: stop engines, empty every bronze table, drop silver and gold."""
    for p in _engines:
        if p.poll() is None:
            p.terminate()
    if dbt_running():
        _dbt_proc["p"].terminate()
    execute("update bronze.run_state set status='stopped' where status in ('running','paused')")
    time.sleep(2)   # let any engine started before this dashboard session notice and exit
    with psycopg.connect(DSN) as conn:
        conn.execute("drop schema if exists gold cascade")
        conn.execute("drop schema if exists silver cascade")
        conn.execute("truncate bronze.events, bronze.decisions, bronze.ledger_daily, "
                     "bronze.run_state, bronze.run")
        conn.commit()
    for f in ROOT.glob("engine_live_*.log"):
        f.unlink(missing_ok=True)


# ---- ML worker (predictions live in the ml schema; training happens in a separate process) ---------------------

def ml_ready() -> bool:
    return table_exists("ml", "model_registry")


def ml_q(sql: str, params=None) -> pd.DataFrame:
    return q(sql, params) if ml_ready() else pd.DataFrame()


_ml_proc = {"p": None}


def ml_running() -> bool:
    p = _ml_proc["p"]
    return p is not None and p.poll() is None


def start_ml_cycle(run_id: str, retrain: bool = False) -> bool:
    """Run `python -m ml.worker cycle --run <id>` in the background (refresh ml tables, score, drift check)."""
    if ml_running():
        return False
    env = dict(os.environ, DBT_PROFILES_DIR=str(ROOT / "dbt"))
    cmd = [sys.executable, "-m", "ml.worker", "cycle", "--run", run_id] + (["--retrain"] if retrain else [])
    _ml_proc["p"] = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=open(ROOT / "ml_cycle.log", "w"),
                                     stderr=subprocess.STDOUT)
    return True
