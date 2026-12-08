# 📊 StreamFlow Analytics

<div align="center">

![dbt](https://img.shields.io/badge/dbt-1.11-FF694B?style=for-the-badge&logo=dbt&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-0.10-FCD703?style=for-the-badge&logo=duckdb&logoColor=black)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Containerized-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![scikit-learn](https://img.shields.io/badge/scikit--learn-Churn%20Prediction-F7931E?style=for-the-badge&logo=scikit-learn&logoColor=white)

**End-to-end SaaS subscription analytics — from raw synthetic data to churn prediction —
built entirely with dbt, DuckDB, advanced SQL, and Python.**

[Business Questions](#-business-questions-answered) •
[Key Findings](#-key-findings) •
[Stack](#-stack) •
[Project Structure](#-project-structure) •
[SQL Techniques](#-advanced-sql-techniques) •
[Churn Model](#-churn-prediction-model) •
[Data Notes](#-data-quality--integrity)

</div>

---

## 🎯 Project Overview

StreamFlow is a synthetic freemium SaaS business modeled over **24 months** with
**~5,700 customers** across four subscription tiers — Trial, Basic, Pro, and
Usage-Based. Each tier carries distinct churn behavior, billing mechanics, and
product engagement patterns, deliberately modeled to mirror real-world SaaS dynamics.

This project was built to answer three analytical questions that appear in virtually
every SaaS analytics role, using the modern data stack those roles actually run on.

> **Framing principle:** dbt and SQL are the method. The headline is always
> the business question being answered — not the pipeline that answers it.

---

## ❓ Business Questions Answered

### 1. Where is our MRR growing or leaking?
Monthly recurring revenue decomposed into **new, expansion, contraction, and churn**
components month-over-month, with running cumulative MRR and growth rate calculations.
Built using window functions, CASE-WHEN pivoting, and LAG-based growth rate logic
in the `fct_mrr_movements` mart.

### 2. Which customer cohorts retain best — and which fall off early?
A **24-cohort retention matrix** tracks what percentage of each signup cohort
remains active at months 1, 3, 6, and 12 post-signup. Reveals which acquisition
periods produced the stickiest customers and where early-life churn is concentrated.
Built using DATE_TRUNC bucketing and cohort self-join logic in `fct_cohort_retention`.

### 3. Which customers are most likely to churn, and what signals predict it?
Logistic Regression and Gradient Boosted Classifier trained on **20 behavioral and
demographic features** engineered from the dbt mart layer. Outputs per-customer churn
probability scores and segments the customer base into Low / Medium / High risk buckets
with actionable business interpretation.

---

## 💡 Key Findings

### Acquisition Channel Quality

| Channel | Churn Rate | vs. Baseline |
|---|---|---|
| Referral | 16.0% | 🟢 −8.6% below average |
| Organic Search | 15.4% | 🟢 −9.2% below average |
| Partnership | 16.5% | 🟢 Slightly below average |
| Content | 20.9% | 🟡 Near average |
| **Paid Ads** | **24.6%** | 🔴 **+45% above referral** |

> **Business implication:** Paid-ads-acquired customers churn at 1.5× the rate of
> referral-acquired customers. Scaling paid acquisition without fixing early retention
> actively destroys MRR. Referral and organic channels produce structurally better
> customers — worth investing in referral incentive programs.

---

### Tier-Level Churn Behavior

| Tier | Churn Rate | Avg Tenure | Behavior Pattern |
|---|---|---|---|
| Basic | 20.2% | Long | Sticky post-month-3; front-loaded churn risk months 1–3 |
| Pro | **28.0%** | Moderate | High churn + 3%/month downgrade-to-Basic pathway |
| Usage-Based | 0% (flag) | Variable | Modeled via 60+ day activity gaps — not monthly churn |
| Trial | N/A | 30 days | 10% → Basic, 3% → Pro, 87% drop-off |

> **Business implication:** Pro tier customers churn at 38% higher rate than Basic.
> This signals a time-to-value problem — Pro customers are not reaching the "aha moment"
> before their first renewal decision. Onboarding investment for Pro tier has the
> highest ROI of any retention lever available.

---

### Churn Risk Segmentation

| Risk Segment | Customers | Actual Churn Rate | Avg Tenure | Avg Usage (30d) |
|---|---|---|---|---|
| 🟢 Low Risk | 1,428 | 0.0% | 17.2 months | 0 events |
| 🟡 Medium Risk | — | — | — | — |
| 🔴 High Risk | 558 | 100% | 5.1 months | 4.0 events |

> **28.1% of the active customer base** is in the high-risk segment.
> Average tenure of 5.1 months confirms the early-tenure risk window we identified
> in the Basic-tier churn curve (elevated churn in months 1–3).

---

## 🛠 Stack

| Layer | Tool | Purpose |
|---|---|---|
| Data Generation | Python 3.11 + Faker | Synthetic 5-table SaaS dataset, ~500K+ rows |
| Containerization | Docker + docker-compose | Reproducible environment, zero host dependencies |
| Warehouse | DuckDB (file-based) | Zero-infrastructure columnar engine; reads CSVs natively |
| Transformation | dbt-core 1.11 + dbt-duckdb | Staging → Intermediate → Marts with tests and docs |
| Advanced SQL | DuckDB SQL dialect | Window functions, CTEs, cohort logic, EXCEPT/INTERSECT |
| Prediction | scikit-learn | Logistic Regression + Gradient Boosting churn classifier |
| Visualization | matplotlib + seaborn | Feature importance, ROC curves, risk segment charts |

---

## 📁 Project Structure

```
streamflow/
│
├── data/                                  # Raw synthetic CSV sources
│   ├── customers.csv                      # 5,714 rows — signup metadata
│   ├── subscriptions.csv                  # 6,270 rows — event-driven periods
│   ├── billing_transactions.csv           # 19,898 rows — CUST-XXXXX ID format
│   ├── usage_events.csv                   # ~495,000 rows — daily activity
│   └── support_tickets.csv                # 924 rows — sparse, churn signal
│
├── dbt/
│   ├── models/
│   │   ├── staging/                       # 5 models — cleanup + ID reconciliation
│   │   │   ├── stg_customers.sql
│   │   │   ├── stg_subscriptions.sql
│   │   │   ├── stg_billing_transactions.sql   ← ID mismatch resolved here
│   │   │   ├── stg_usage_events.sql
│   │   │   └── stg_support_tickets.sql
│   │   │
│   │   ├── intermediate/                  # 3 models — business logic layer
│   │   │   ├── int_billing_reconciliation.sql  ← EXCEPT/INTERSECT validation
│   │   │   ├── int_customer_churn_features.sql ← 20 engineered features
│   │   │   └── int_mrr_monthly.sql
│   │   │
│   │   └── marts/                         # 4 models — analytical output tables
│   │       ├── fct_subscriptions.sql      ← LAG plan-change detection
│   │       ├── fct_mrr_movements.sql      ← running MRR + growth rate
│   │       ├── fct_cohort_retention.sql   ← 24-cohort retention matrix
│   │       └── dim_customers.sql          ← churn feature store
│   │
│   ├── tests/                             # 4 custom singular SQL assertions
│   │   ├── assert_no_billing_orphans.sql
│   │   ├── assert_no_usage_after_churn.sql
│   │   ├── assert_mrr_not_negative.sql
│   │   └── assert_retention_rate_bounded.sql
│   │
│   ├── dbt_project.yml
│   ├── profiles.yml
│   └── churn_model.py                     # Prediction model script
│
├── Dockerfile
├── docker-compose.yml
└── README.md
```

---

## 🔗 dbt Lineage Graph

![Lineage Graph](lineage.png)

> Raw CSV sources (green) → Staging models → Intermediate logic layer →
> Analytical mart tables → dbt tests validating every critical junction.
> Full lineage visible via `dbt docs generate`.

---

## 🧠 Advanced SQL Techniques

### Window Functions
```sql
-- Plan-change detection using LAG in fct_subscriptions
lag(s.tier) over (
    partition by s.customer_id
    order by s.start_date
) as previous_tier
```
Used in `fct_subscriptions` to classify each subscription period as
new / renewal / upgrade / downgrade / conversion without any procedural logic.

---

```sql
-- Cumulative MRR using running window SUM in fct_mrr_movements
sum(net_mrr_movement) over (
    order by mrr_month
    rows between unbounded preceding and current row
) as cumulative_mrr
```

---

### Set Operations — ID Reconciliation Validation
```sql
-- Customers in billing but NOT in customers table (should be zero after staging)
select customer_id from billing_ids
except
select customer_id from customer_ids
```
The billing source uses `CUST-00231` string format; all other tables use integer
`customer_id`. The staging model `stg_billing_transactions` strips the prefix and
casts to integer. This `EXCEPT` query in `int_billing_reconciliation` confirms
zero orphaned IDs post-reconciliation — a real, common cross-system data quality problem.

---

### Cohort Retention Logic
```sql
-- Cohort assignment + months-since-signup calculation
datediff('month',
    cast(c.cohort_month || '-01' as date),
    s.start_date
) as months_since_signup
```
Drives the 24-cohort × N-month retention matrix in `fct_cohort_retention`.
Each cell = `active_customers / cohort_size` — the standard SaaS retention heatmap.

---

### CTE Chains
Every model is structured as named CTE chains — no nested subqueries.
Example from `int_customer_churn_features`:

```sql
with customers as (select * from {{ ref('stg_customers') }}),
     subscriptions as (select * from {{ ref('stg_subscriptions') }}),
     tickets as (select * from {{ ref('stg_support_tickets') }}),
     usage as (select * from {{ ref('stg_usage_events') }}),
     billing as (select * from {{ ref('stg_billing_transactions') }}),
     tenure as (...),
     usage_trend as (...),
     failed_payments as (...),
     ticket_features as (...)
select ... from customers
left join tenure          using (customer_id)
left join usage_trend     using (customer_id)
left join failed_payments using (customer_id)
left join ticket_features using (customer_id)
```

---

## 🤖 Churn Prediction Model

### Approach
Trained on behavioral and demographic features from `dim_customers` —
the dbt mart layer acts as the feature store. Fixed observation cutoff
(Dec 2024) used to predict churn in the subsequent window, preventing
any data leakage from post-churn activity periods.

### Features Used (20 total)

| Feature | Type | Business Rationale |
|---|---|---|
| Usage last 30 days | Behavioral | Direct engagement signal |
| Usage trend % change | Behavioral | Declining usage = disengagement |
| Usage prior 30 days | Behavioral | Baseline for trend calculation |
| Customer tenure months | Temporal | Early-life risk window |
| Autopay enabled | Contractual | Friction to cancel = retention |
| Failed payment count | Financial | Payment friction = churn precursor |
| Unresolved tickets | Support | Poor experience signal |
| Cancellation request filed | Intent | Strongest explicit signal |
| Early tenure flag (<3mo) | Temporal | High-risk onboarding window |
| Acquisition channel | Acquisition | Channel quality varies significantly |
| Subscription tier | Product | Pro has structural churn problem |
| Region | Demographic | Regional behavior differences |

### Results

| Model | AUC-ROC | Accuracy | Notes |
|---|---|---|---|
| Logistic Regression | **0.772** | 63% | Better AUC; high recall on churners |
| Gradient Boosting | 0.733 | 81% | Better accuracy; misses churners |

> **LR preferred** for this use case — class imbalance (18.6% churn rate) means
> recall on the minority class matters more than overall accuracy.
> A 0.772 AUC on an 18.6% base rate is a strong result for behavioral churn prediction.

### Top Predictors (Gradient Boosting Feature Importance)

```
Usage in last 30 days           ████████████████████████████  0.267
Usage trend % change            ████████████████████████      0.223
Usage in prior 30 days          █████████████                 0.134
Customer tenure (months)        ██████████                    0.095
Failed payment count            ████                          0.035
Acquired via paid ads           ████                          0.022
On Pro tier                     ███                           0.027
Autopay enabled                 ███                           0.031
```

### Data Leakage — Caught and Documented

> Initial model run returned AUC = 1.0. Root cause identified: usage features
> were computed relative to each customer's churn date, directly encoding the
> target variable. Fixed by applying a fixed observation cutoff (Dec 2024) and
> predicting churn in months 13–24 only for customers active at the cutoff.
> The leakage catch is documented here as production-grade analytical discipline —
> shipping a 1.0 AUC model without investigation would be the wrong call.

---

## ✅ dbt Tests — 19/19 Passing

| Test Type | Count | Examples |
|---|---|---|
| `unique` | 4 | `customer_id`, `subscription_id`, `mrr_month` |
| `not_null` | 7 | All PK and critical dimension fields |
| `accepted_values` | 3 | `status`, `is_churned`, `acquisition_channel` |
| `relationships` | 1 | `fct_subscriptions.customer_id → dim_customers` |
| Custom singular | 4 | See below |

**Custom singular tests:**

| Test | Assertion |
|---|---|
| `assert_no_billing_orphans` | Every billing customer_id resolves to a known customer post-reconciliation |
| `assert_no_usage_after_churn` | No usage events exist after a customer's churn date |
| `assert_mrr_not_negative` | New and expansion MRR are never negative |
| `assert_retention_rate_bounded` | Retention rate stays between 0–100% |

---

## 📦 Data Quality & Integrity

### Deliberate Source Mismatch (Real-World Pattern)
The `billing_transactions` source uses `CUST-00231` string format for customer IDs
while all other tables use integer `customer_id`. This is a common cross-system
integration problem in real SaaS companies (billing system vs. product database).

**Resolution:** `stg_billing_transactions` strips the `CUST-` prefix and casts to
integer. `int_billing_reconciliation` uses `EXCEPT` to confirm zero orphaned IDs
post-cleanup. The raw string is preserved as `customer_id_raw` for auditability.

### Usage-Based Tier — Gap Detection, Not Churn Flag
Usage-based customers don't have a meaningful monthly churn status — they're active
when they use the product and inactive when they don't. A 60+ day activity gap
defines "churned" for this segment. This requires different SQL logic (gap detection
via date arithmetic) rather than a simple `status = 'churned'` filter.

### Synthetic Data Volume

| Table | Rows | Notes |
|---|---|---|
| customers | 5,714 | Staggered signups, 24 cohorts |
| subscriptions | 6,270 | Event-driven; ~1.1 rows/customer avg |
| billing_transactions | 19,898 | Flat-fee tiers only; usage-based separate |
| usage_events | ~495,000 | Daily granularity; decline baked in pre-churn |
| support_tickets | 924 | ~12% of customers; cancellation tickets lower resolve rate |

---

## 🚀 Running This Project

**Prerequisites:** Docker Desktop installed and running.

```bash
# Clone the repo
git clone https://github.com/YOURUSERNAME/streamflow-analytics.git
cd streamflow-analytics

# Build and start the container
docker compose build
docker compose up -d

# Shell into the container
docker compose exec dbt bash

# Run the full dbt pipeline
dbt run
dbt test

# Generate lineage docs
dbt docs generate

# Run churn prediction model
python3 churn_model.py
```

---

## 📌 Resume Bullet Reference

> *For personal reference — not part of the public README*

- Built end-to-end SaaS analytics pipeline using dbt-core and DuckDB;
  modeled 500K+ rows across 5 source tables into staging, intermediate,
  and mart layers with 19/19 dbt tests passing
- Engineered 24-cohort retention matrix and MRR movement decomposition
  (new/expansion/contraction/churn) using window functions, CTEs, and
  DATE_TRUNC cohort logic in advanced SQL
- Identified paid-ads acquisition channel as highest-churn segment (24.6%
  vs 16.0% referral) through cohort analysis; built logistic regression churn
  model achieving AUC-ROC 0.772 on 18.6% base churn rate
- Resolved deliberate cross-system ID format mismatch between billing source
  (CUST-XXXXX) and product database (integer) at the dbt staging layer;
  validated reconciliation using EXCEPT set operation

---

<div align="center">

Built by **Tarun** · Data Analyst Portfolio Project · 2024–2025

</div>
