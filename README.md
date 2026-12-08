# StreamFlow 2.0 — a decision-driven SaaS simulator

A synthetic SaaS business (Basic / Pro subscriptions, free trials, win-back campaigns) where
**your decisions change customer behaviour**, and every number on the dashboards is rebuilt
from an append-only event log with dbt and reconciled against an independent engine ledger.

![Overview](photos/1.png)

**What it is:** a seeded event-sourced engine, a Postgres + dbt (silver/gold) warehouse that must reproduce the
engine's own ledger, a Streamlit CEO dashboard where you pull levers (price, marketing, trials, discounts, win-back),
and an ML worker (churn, win-back uplift, MRR forecast) with a model registry and drift monitoring.

**What it demonstrates:**
- Analytics engineering: layered dbt models, 15 data tests, reconciliation against an independent source of truth, a leakage guard for ML features.
- Causal analysis with ground truth: because it is a simulator, "what would have happened" can be replayed with the same random numbers. The memo shows where naive before/after analysis fails.
- ML done honestly: time-split validation, baselines, confidence intervals, promotion rules, drift checks, and results that are reported even when the model does not win.

**Headline findings** (simulated data; see [`docs/ANALYSIS.md`](docs/ANALYSIS.md)):
- Paid ads barely pay back: LTV:CAC about 1.03 after 12 months.
- A 20% new-customer discount looked twice as good as it was; 58% of discounted signups would have come anyway.
- More marketing is not more profit: profit plateaus at $150-250/day.
- Before/after price analysis "found" elasticities from +2.9 to -6.5; the true value is -1.6 to -2.5.
- ML: churn AUC about 0.68; uplift targeting beats random but not a simple "most recent churners first" rule ([`docs/ML.md`](docs/ML.md)).

**Docs:** [`docs/ANALYSIS.md`](docs/ANALYSIS.md) findings memo · [`docs/ML.md`](docs/ML.md) ML worker · [`docs/DATA_MODEL.md`](docs/DATA_MODEL.md) tables and lineage · [`docs/BEHAVIOUR.md`](docs/BEHAVIOUR.md) behaviour model checks.

| Actions | Finance & Ops |
|---|---|
| ![Actions](photos/2.png) | ![Finance](photos/3.png) |
| **Analysis** | **Predict** |
| ![Analysis](photos/4.png) | ![Predict](photos/5.png) |

## Read this first: what the numbers mean

All data is **simulated**. Every behaviour (conversion, churn, price sensitivity, win-back
response) comes from assumptions in [`engine/params.yaml`](engine/params.yaml), stored with each run
in `bronze.run.params`. Findings are *consequences of those assumptions*, not discoveries about real
customers. This is a decision sandbox and analytics/ML testbed, not evidence about the real world.

## Status

| Phase | Scope | State |
|---|---|---|
| 1 | Engine + event log + dbt (silver/gold) + reconciliation + tests | **Done, verified** |
| 2 | Streamlit CEO dashboard with live sim clock (5 min = 30 sim-days) | **Done** (view + pause/resume/stop; levers come in Phase 3) |
| 3 | Action console: levers write to `bronze.decisions`, engine applies them | **Done** |
| 4 | P&L + cash + runway, payments / tickets / win-back models, ML snapshot + labels | **Done** |
| 5 | ML worker: churn hazard, win-back uplift, MRR forecast; registry, champion/challenger, drift | **Done** (see `docs/ML.md`) |

## Architecture

```
params.yaml + policy.yaml -> engine (pure Python, seeded)
   -> bronze.events / decisions / ledger_daily / run_state   (Postgres, append-only)
   -> dbt: silver (typed events, customers, SCD2 state history, MRR movements)
        -> gold (MRR bridge, funnel, trial conversion, cohort retention, reconciliation)
```

- **Counter-based RNG** (splitmix64 of seed, customer id, day, purpose): same seed under different
  policies gives paired comparisons (common random numbers).
- **Reconciliation**: the engine keeps its own ledger; dbt rebuilds MRR, active customers and cash
  from events only. `gold_reconciliation` must show ~0 diffs.
- **Levers**: `trial_campaign`, `set_price`, `marketing_spend`, `offer_discount`, `end_discount`,
  `winback_campaign`, `stop_winback`.

## Run it (from nothing)

```powershell
docker compose down -v            # optional: throw away any old database volume
docker compose up -d --build
docker compose exec app streamlit run dashboard/app.py --server.address 0.0.0.0
```

Open http://localhost:8501. The database is empty; the dashboard creates its tables on first load and shows
blank charts. Click **+ New product launch** and everything starts from that moment (day 0 = 1 Jan 2020).
dbt builds itself from the first sim-month on; you never run it by hand. The sidebar **Reset** wipes all
runs and dbt tables again without touching Docker.

Optional, for the engineering checks:

```powershell
docker compose exec app bash -c "cd dbt && dbt build"                    # needs a finished run
docker compose exec app python -m engine.run --policy engine/policies/story.yaml --days 730 --fast --replace
docker compose exec app python scripts/mutation_check.py --run-id story_s42
docker compose exec app pytest -q
```

## Behaviour model v2 (levers act like a business would expect)

- **Popularity (0-100)**: starts at ~6 and drifts toward a target set by value for price (discounts count at half weight), paid-marketing reach, word of mouth (paying base), retention and support backlog. It scales lead volume, trial-start rate and willingness to pay, and feeds churn.
- **Willingness to pay**: each customer has a draw around a reference price; signup and churn react to `ln(wtp / price)`. Drastic price rises stop sign-ups and push existing customers out; cuts do the opposite.
- **Paid marketing is a bell curve**: little does nothing, moderate works, heavy spend saturates and lowers lead quality.
- **Free trials are a date window** (from/to) so they stop on their own; arrivals are random (Poisson-like, variance/mean ~1).
- **Win-back** response depends on recency, discount, churn reason, engagement, email fatigue (max 3 emails) and popularity.
- **Organic return**: about 1 in 10 churned customers comes back with no email. Each churn schedules one "should I go back?" moment (median ~10 days after a card failure, ~55 days after a chosen exit), decided by price vs willingness to pay, engagement and popularity on that day. Events carry `source = organic_return`.
- **Win-back holdout** (optional, `holdout_pct` in a policy): that share of reachable churners is never emailed and logged as `winback_holdout`. It is the randomised control group the uplift model learns from.
- **Billing** is one charge per 30-day cycle; retries at +3/+7 days (dbt test `assert_billing_cadence`).

Measured directions and shapes: `docs/BEHAVIOUR.md` (regenerate with `python scripts/behaviour_lab.py --md docs/BEHAVIOUR.md`). These are assumptions in `engine/params.yaml`, not real-world calibration.

## Analysis

`docs/ANALYSIS.md` is the findings memo. The numbers come from three new dbt models (`silver_spells`, `gold_churn_hazard`,
`gold_unit_economics_monthly`) and from `scripts/analysis_ground_truth.py` (paired-replay experiments: discount incrementality,
profit-maximising marketing spend, win-back payback and price elasticity; about 12 minutes, or `--only price` etc. for one). The dashboard has an **Analysis** tab for both.

## ML worker (Phase 5)

```powershell
docker compose exec app python -m ml.worker bootstrap     # simulates the demo worlds + dbt build (a few minutes, once)
docker compose exec app python -m ml.worker train --exclude shock_s31
docker compose exec app python -m ml.worker cycle --run story_s42     # score + drift for one run
docker compose exec app python -m ml.worker status
```

Three models (churn hazard, win-back uplift, MRR forecast), each with a registry, a champion and challengers, and a
drift check. Training is time-split and never random; promotion needs a paired 90% interval above zero. The dashboard's
**Predict** tab only reads the finished results (button **Score this run** starts a cycle). Details and honest limits: `docs/ML.md`.

## Dashboard

```powershell
docker compose exec app streamlit run dashboard/app.py --server.address 0.0.0.0
```

Click **+ New product launch** for the launch screen (Day 0 = 1 Jan 2020, no customers): set opening
prices, marketing and the trial campaign, pick the clock (10 s per sim-day = 5 min per 30 days) and launch.
Past runs are hidden unless you tick "Show archived runs". Sidebar also has pause / resume / stop and dbt refresh.

**Actions tab:** this-month panel (leads, trials, new paying, spend, cost per paying customer), the levers in
force, and forms for trials, prices, marketing spend, discounts and win-back, each with an optional note.
Every submit is a row in `bronze.decisions` (source `dashboard`) that the engine applies on the next sim day.
Dotted lines on the MRR chart mark where your decisions landed. Top half is live from the engine ledger (every 2 s); bottom half
is rebuilt by dbt from events (MRR bridge, funnel, trial conversion, cohorts) and refreshes each sim-month.

## Verification (seed 42, 730 days)

- `dbt build`: 51/51 pass (models + tests); every run reconciles exactly to the engine ledger (MRR, customers, cash, and each P&L cost line, day by day).
- `pytest`: 50/50 (determinism, invariants, lever directions, organic return, win-back holdout, ML leakage and statistics).
- Mutation check (run before the organic-return and ML changes; re-run it with `scripts/mutation_check.py --run-id story_s42`): 8 deliberate corruptions of the event log (lost churn, corrupted MRR, duplicated
  payment, payment after churn, usage after loss, orphan event, duplicated ticket, lost win-back email);
  all 8 caught, data restored.
- Leakage guard: the ML snapshot's features are recomputed from raw events with a different SQL path.
  Deliberately leaking 7 days of future into one feature made that test fail on 23,703 rows; restored, it passes.

## Finance, ops and ML tables (dbt gold)

- `gold_pnl_daily / monthly`: revenue (cash collected), marketing (replayed from your decisions), win-back,
  infra, support, payment fees, profit, cash, 30-day runway.
- `gold_payments_monthly`, `gold_tickets_monthly`, `gold_winback_monthly`.
- `gold_customer_snapshot_weekly` (as-of features, tag `ml`) and `gold_churn_labels_30d` (the target, kept
  apart, with `label_matured` so training never uses labels that are not yet knowable).
- Dashboard auto-refresh skips the `ml` tag; `dbt build` builds everything.
- Cash: `finance.starting_cash` in `params.yaml`; optional bankruptcy rule ends the run with status `bankrupt`.

## Known limits

- Organic return is one decision per churn with a fixed delay distribution; no reminders, no seasonality.
- The ML models are trained on simulated worlds from the same rules, so they show how the machinery behaves, not how it would do on real customers.
- Behaviour parameters are assumptions, not fitted to real data.
- Lead volume and channels are simplified; no seasonality yet.
- `legacy_v1/` is the earlier DuckDB project; its post-mortem is pending.

## Dashboard design

Light-only "ocean" theme, one colour per tab: Overview deep-sea blue, Actions crystal teal, Finance moss, Analysis twilight indigo, Predict coral reef.
Every chart has titled axes with units; charts and decision forms sit on aligned cards. The categorical palette was checked for
colour-blind separation (moss and coral are the weakest pair, so lines also differ by position and legend).
Theme code lives in `dashboard/theme.py` and `.streamlit/config.toml`. Run Streamlit from the repo root so the config is picked up:

    streamlit run dashboard/app.py
