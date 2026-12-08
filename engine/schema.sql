-- Bronze layer: append-only facts written by the simulation engine.
create schema if not exists bronze;

-- One row per simulation run. params = full market model used (assumptions).
create table if not exists bronze.run (
    run_id      text primary key,
    seed        integer not null,
    policy      text,
    params      jsonb not null,
    started_at  timestamptz not null default now()
);

-- Live clock. The dashboard reads this to know "what day is it" in the sim and
-- can set status = 'paused' / 'stopped'.
create table if not exists bronze.run_state (
    run_id          text primary key,
    sim_date        date not null,
    day_index       integer not null,
    status          text not null,          -- running | paused | stopped | finished
    seconds_per_day numeric not null,
    updated_at      timestamptz not null default now()
);

-- Every customer lifecycle event. event_seq is a per-run monotonic counter, so
-- event order within a run is exact.
create table if not exists bronze.events (
    run_id      text not null,
    event_seq   bigint not null,
    sim_date    date not null,
    customer_id bigint not null,
    event_type  text not null,
    payload     jsonb not null,
    primary key (run_id, event_seq)
);
create index if not exists events_run_date on bronze.events (run_id, sim_date);
create index if not exists events_run_cust on bronze.events (run_id, customer_id);

-- CEO decisions. Policy files and (later) the dashboard both insert here.
-- effective_date NULL = "as soon as the engine sees it".
create table if not exists bronze.decisions (
    decision_id    bigserial primary key,
    run_id         text not null,
    effective_date date,
    lever          text not null,
    params         jsonb not null default '{}'::jsonb,
    source         text not null default 'policy',   -- policy | dashboard
    created_at     timestamptz not null default now(),
    applied_date   date
);
alter table bronze.decisions add column if not exists note text;   -- why the CEO did it
create index if not exists decisions_pending on bronze.decisions (run_id) where applied_date is null;

-- Engine's own truth, kept by incremental bookkeeping (NOT derived from events).
-- dbt must reproduce these numbers from events alone; mismatches fail the build.
create table if not exists bronze.ledger_daily (
    run_id                text not null,
    sim_date              date not null,
    day_index             integer not null,
    leads                 integer,
    trials_started        integer,
    new_customers         integer,
    reactivated_customers integer,
    churned_customers     integer,
    active_paying         integer,
    active_trials         integer,
    mrr                   numeric(14,2),
    new_mrr               numeric(14,2),
    reactivation_mrr      numeric(14,2),
    expansion_mrr         numeric(14,2),
    contraction_mrr       numeric(14,2),
    churn_mrr             numeric(14,2),
    revenue_collected     numeric(14,2),
    marketing_spend       numeric(14,2),
    winback_spend         numeric(14,2),
    infra_cost            numeric(14,2),
    support_cost          numeric(14,2),
    payment_fees          numeric(14,2),
    tickets_opened        integer,
    payment_failures      integer,
    popularity            numeric(6,2),
    primary key (run_id, sim_date)
);
alter table bronze.ledger_daily add column if not exists popularity numeric(6,2);
