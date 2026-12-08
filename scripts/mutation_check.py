"""
Mutation check: prove the dbt tests can FAIL.

For each mutation we corrupt bronze.events in a specific way (the kind of thing
real pipelines suffer: lost events, duplicates, bad values, impossible
sequences), rebuild with dbt, and assert the expected tests go red. Then we
restore the data and assert everything is green again.

  python scripts/mutation_check.py --run-id story_s42

A test that never fails in this script is not protecting anything.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
DBT = ROOT / "dbt"

DSN = os.environ.get("DATABASE_URL", "postgresql://streamflow:streamflow@localhost:5433/streamflow")

# name -> (sql to corrupt, tests that MUST fail)
MUTATIONS = {
    "lost_churn_event": (
        """delete from bronze.events where run_id = %(r)s and event_seq = (
               select min(event_seq) from bronze.events
               where run_id = %(r)s and event_type = 'subscription_churned')""",
        # Only the ledger reconciliation is guaranteed to see this. Continuity
        # compares each MRR event with the one before it, so losing a customer's
        # LAST MRR event leaves nothing to compare against. That blind spot is
        # exactly why the engine keeps an independent ledger.
        {"assert_reconciles_to_ledger"},
    ),
    "corrupted_mrr_value": (
        """update bronze.events set payload = jsonb_set(payload, '{mrr_after}', '999')
           where run_id = %(r)s and event_seq = (
               select min(event_seq) from bronze.events
               where run_id = %(r)s and event_type = 'subscription_started')""",
        {"assert_reconciles_to_ledger", "assert_mrr_continuity"},
    ),
    "duplicated_payment": (
        """insert into bronze.events (run_id, event_seq, sim_date, customer_id, event_type, payload)
           select run_id, (select max(event_seq) + 1 from bronze.events where run_id = %(r)s),
                  sim_date, customer_id, event_type, payload
           from bronze.events
           where run_id = %(r)s and event_type = 'payment_succeeded'
           order by event_seq limit 1""",
        {"assert_reconciles_to_ledger"},
    ),
    "payment_from_a_churned_customer": (
        """insert into bronze.events (run_id, event_seq, sim_date, customer_id, event_type, payload)
           select e.run_id, (select max(event_seq) + 1 from bronze.events where run_id = %(r)s),
                  e.sim_date + 1, e.customer_id, 'payment_succeeded',
                  '{"amount": 10.0, "attempt": 1, "kind": "renewal"}'::jsonb
           from bronze.events e
           where e.run_id = %(r)s and e.event_type = 'subscription_churned'
           order by e.event_seq limit 1""",
        {"assert_payments_only_while_paying", "assert_reconciles_to_ledger"},
    ),
    "usage_for_a_lost_customer": (
        """insert into bronze.events (run_id, event_seq, sim_date, customer_id, event_type, payload)
           select e.run_id, (select max(event_seq) + 1 from bronze.events where run_id = %(r)s),
                  e.sim_date + 3, e.customer_id, 'usage_week', '{"sessions": 5}'::jsonb
           from bronze.events e
           where e.run_id = %(r)s and e.event_type = 'trial_expired'
           order by e.event_seq limit 1""",
        {"assert_usage_only_while_active"},
    ),
    "orphan_event_without_lead": (
        """insert into bronze.events (run_id, event_seq, sim_date, customer_id, event_type, payload)
           select %(r)s, (select max(event_seq) + 1 from bronze.events where run_id = %(r)s),
                  date '2020-06-01', 999999999, 'usage_week', '{"sessions": 3}'::jsonb""",
        {"assert_every_event_has_a_known_customer"},
    ),
    "duplicated_ticket": (
        """insert into bronze.events (run_id, event_seq, sim_date, customer_id, event_type, payload)
           select run_id, (select max(event_seq) + 1 from bronze.events where run_id = %(r)s),
                  sim_date, customer_id, event_type, payload
           from bronze.events
           where run_id = %(r)s and event_type = 'ticket_opened'
           order by event_seq limit 1""",
        {"assert_pnl_reconciles_to_ledger"},      # support cost no longer matches the ledger
    ),
    "lost_winback_email": (
        """delete from bronze.events where run_id = %(r)s and event_seq = (
               select min(event_seq) from bronze.events
               where run_id = %(r)s and event_type = 'winback_email_sent')""",
        {"assert_pnl_reconciles_to_ledger"},      # win-back spend no longer matches the ledger
    ),
}


def dbt(*args):
    env = dict(os.environ, DBT_PROFILES_DIR=str(DBT))
    return subprocess.run(["dbt", *args, "--project-dir", str(DBT)], cwd=DBT, env=env,
                          capture_output=True, text=True)


def build_and_test():
    """dbt run then dbt test (separately, so one red test cannot skip the others)."""
    # the ML snapshot tables (tag ml) are heavy and have their own leakage test in `dbt build`; skip them here
    r = dbt("run", "--exclude", "tag:ml")
    if r.returncode != 0:
        print(r.stdout[-2000:], r.stderr[-1000:])
        sys.exit("dbt run failed")
    dbt("test", "--exclude", "tag:ml")
    res = json.loads((DBT / "target" / "run_results.json").read_text())["results"]
    failed = {x["unique_id"].split(".")[-1] for x in res if x["status"] in ("fail", "error")}
    return failed, len(res)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    a = ap.parse_args()
    ok = True

    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("drop table if exists bronze._events_snapshot")
        conn.execute("create table bronze._events_snapshot as select * from bronze.events where run_id = %s",
                     (a.run_id,))

        failed, n = build_and_test()
        print(f"[baseline] {n} tests, failing: {sorted(failed) or 'none'}")
        if failed:
            sys.exit("Baseline is not green. Fix that first.")

        for name, (sql, must_fail) in MUTATIONS.items():
            conn.execute(sql, {"r": a.run_id})
            failed, _ = build_and_test()
            caught = must_fail <= failed
            ok &= caught
            print(f"[{'CAUGHT' if caught else 'MISSED':6}] {name:34} failing tests: {sorted(failed)}"
                  + ("" if caught else f"   expected at least {sorted(must_fail)}"))
            conn.execute("delete from bronze.events where run_id = %s", (a.run_id,))
            conn.execute("insert into bronze.events select * from bronze._events_snapshot")

        failed, n = build_and_test()
        print(f"[restored] {n} tests, failing: {sorted(failed) or 'none'}")
        ok &= not failed
        conn.execute("drop table bronze._events_snapshot")

    print("RESULT:", "all mutations caught, data restored" if ok else "SOME MUTATIONS WERE MISSED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
