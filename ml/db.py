"""Database helpers for the ML worker (same DSN convention as the engine and dashboard)."""
import os
from pathlib import Path

import pandas as pd
import psycopg
from psycopg.rows import dict_row

HERE = Path(__file__).resolve().parent


def dsn() -> str:
    return os.environ.get("DATABASE_URL", "postgresql://streamflow:streamflow@localhost:5433/streamflow")


def connect():
    return psycopg.connect(dsn())


def init_schema():
    with connect() as c:
        c.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
        c.commit()


def q(sql, params=None) -> pd.DataFrame:
    with psycopg.connect(dsn(), row_factory=dict_row) as c:
        cur = c.execute(sql, params)
        cols = [d.name for d in cur.description]
        rows = cur.fetchall()
    df = pd.DataFrame(rows, columns=cols)
    for col in df.columns:
        if df[col].dtype == object and len(df) and df[col].map(lambda v: v.__class__.__name__ == "Decimal").any():
            df[col] = df[col].astype(float)
    return df


def table_exists(schema, name) -> bool:
    return len(q("select 1 from information_schema.tables where table_schema=%s and table_name=%s",
                 (schema, name))) > 0


def run_events(run_id):
    """All events of a run as engine-style tuples (seq, date, customer_id, type, payload)."""
    with connect() as c:
        rows = c.execute("select event_seq, sim_date, customer_id, event_type, payload "
                         "from bronze.events where run_id=%s order by event_seq", (run_id,)).fetchall()
    return rows
