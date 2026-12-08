# Data model and lineage

Four layers, each one only reads the layer before it. Nothing downstream reads the engine's private state.

```
engine (Python, seeded)
  └─ bronze   append-only facts written by the engine
       └─ silver   typed, cleaned, one row per thing
            └─ gold   business tables the dashboard and ML read
                 └─ ml   model registry, scores, forecasts, drift (written by the ML worker)
```

## bronze (engine output, Postgres)

| Table | Grain | What it holds |
|---|---|---|
| `bronze.run` | one row per run | seed, policy, and the full `params` JSON (every behaviour assumption used) |
| `bronze.run_state` | one row per run | the live clock: sim date, status (running / paused / stopped / finished) |
| `bronze.events` | one row per event | customer lifecycle log; `event_seq` gives exact order within a run |
| `bronze.decisions` | one row per CEO decision | lever, params, effective date, source (policy or dashboard), optional note |
| `bronze.ledger_daily` | one row per run-day | the engine's own bookkeeping of MRR, customers, cash: the answer key dbt must match |

Event types: `lead_created`, `trial_started`, `trial_expired`, `subscription_started`, `subscription_churned`,
`payment_succeeded`, `payment_failed`, `mrr_changed`, `plan_changed`, `usage_week`, `ticket_opened`, `ticket_resolved`,
`winback_email_sent`, `winback_holdout`. Returns without an email carry `source = organic_return`.

## silver (dbt, rebuilt from events only)

| Model | Grain | Purpose |
|---|---|---|
| `silver_events` | event | typed, flattened events with indexes |
| `silver_customers` | customer | who they are, from `lead_created` (channel, lead date) |
| `silver_customer_state_history` | customer x period | SCD type 2: state, plan, MRR with `valid_from` / `valid_to` |
| `silver_mrr_movements` | MRR change | each change classified as new / reactivation / expansion / contraction / churn from before and after values, not from an engine label |
| `silver_spells` | paying spell | subscription start to churn (or censored); a won-back customer has several spells |

## gold (dbt, what people read)

| Model | Grain | Answers |
|---|---|---|
| `gold_mrr_bridge_monthly` | month | opening + new + reactivation + expansion - contraction - churn = closing MRR |
| `gold_funnel_monthly` | month | leads, trials, paid starts, churns, organic returns, cash collected |
| `gold_trial_conversion_monthly` | trial-start month | trial to paid rate by cohort, with an `is_mature` flag |
| `gold_cohort_retention` | cohort x cycle | logo retention; a cell exists only if every member is observable |
| `gold_pnl_daily` / `gold_pnl_monthly` | day / month | revenue, marketing, win-back, infra, support, fees, profit, cash, runway |
| `gold_payments_monthly` | month | failure rate, retry rescue, cost of failures |
| `gold_tickets_monthly` | month | support load and resolution speed |
| `gold_winback_monthly` | month | emails, responses, spend, regained MRR, organic returns |
| `gold_unit_economics_monthly` | lead-month x channel | CAC, conversion, contribution after 3 / 6 / 12 months |
| `gold_churn_hazard` | tenure bucket x segment | share of customers leaving in each billing cycle, voluntary vs involuntary |
| `gold_customer_snapshot_weekly` (tag `ml`) | customer x week | as-of features for the churn model; only events up to the snapshot date |
| `gold_churn_labels_30d` (tag `ml`) | customer x week | the target, kept apart; `label_matured` is false near the end of the data |
| `gold_reconciliation` | run x month | dbt's rebuilt numbers vs the engine ledger; must be ~0 |

## ml (Python worker)

`ml.model_registry` (artifact, stage), `ml.model_events` (audit trail of promotions), `ml.evaluations`,
`ml.churn_scores`, `ml.winback_scores`, `ml.forecasts`, `ml.drift_reports`. The Predict tab reads only these.

## Tests that protect it (dbt `tests/`)

- **Reconciliation to the ledger:** `assert_reconciles_to_ledger`, `assert_pnl_reconciles_to_ledger`, `assert_snapshot_reconciles_to_ledger`, `assert_spells_reconcile_to_events`.
- **Invariants:** no negative MRR, MRR continuity, payments and usage only while the customer is active, billing cadence, every event has a known customer, retention starts at 100%, popularity in range, sane unit economics.
- **Leakage guard:** `assert_snapshot_features_match_raw` recomputes each feature from raw events by a different SQL path; `assert_snapshot_grain_and_labels` checks grain and label maturity.

## Why two sources of truth

The engine keeps its own ledger and dbt rebuilds the same numbers from events. If an event is lost, duplicated or
mis-typed, the two disagree and the build fails. That is the point of the design: the analytics are checked
against something that did not come from the analytics code.
