-- ML worker tables. Everything the worker learns or predicts lives here, apart from bronze/silver/gold.
create schema if not exists ml;

-- Every trained model version. One champion per task is "in production"; challengers wait their turn.
create table if not exists ml.model_registry (
    model_id    bigserial primary key,
    task        text not null,            -- churn | uplift | forecast
    name        text not null,            -- logistic | gbm | t_logistic | t_gbm | flat | trend | bridge
    version     integer not null,
    stage       text not null,            -- champion | challenger | archived
    created_at  timestamptz not null default now(),
    train_runs  jsonb,
    train_rows  integer,
    metrics     jsonb,                    -- scores on the shared holdout the model was judged on
    reference   jsonb,                    -- what the training data looked like (for drift checks)
    artifact    bytea,                    -- pickled model
    note        text
);
create index if not exists model_registry_task on ml.model_registry (task, stage);

-- Audit trail: trained, promoted, demoted, rejected, with the numbers behind each decision.
create table if not exists ml.model_events (
    event_id bigserial primary key,
    ts       timestamptz not null default now(),
    task     text not null,
    model_id bigint,
    action   text not null,
    detail   jsonb
);

-- Every candidate (and the sitting champion) scored on the SAME holdout in one training cycle.
create table if not exists ml.evaluations (
    eval_id  bigserial primary key,
    ts       timestamptz not null default now(),
    task     text not null,
    model_id bigint not null,
    holdout  jsonb,
    metrics  jsonb,
    curves   jsonb
);

-- Churn: probability each paying customer cancels in the next 30 days.
create table if not exists ml.churn_scores (
    run_id         text not null,
    snapshot_date  date not null,
    customer_id    bigint not null,
    model_id       bigint not null,
    churn_prob_30d double precision not null,
    mrr            numeric(12,2),
    expected_loss  numeric(12,2),         -- mrr * probability
    risk_decile    integer,               -- 10 = riskiest
    drivers        jsonb,                 -- what pushes this customer's risk up
    primary key (run_id, snapshot_date, customer_id)
);

-- Uplift: for each churned customer, how much does an email raise the chance they come back?
create table if not exists ml.winback_scores (
    run_id            text not null,
    as_of             date not null,
    customer_id       bigint not null,
    model_id          bigint not null,
    p_return_email    double precision,
    p_return_no_email double precision,
    uplift            double precision,
    days_since_churn  integer,
    reason            text,
    mrr_lost          numeric(12,2),
    primary key (run_id, as_of, customer_id)
);

create table if not exists ml.forecasts (
    run_id       text not null,
    as_of        date not null,
    model_id     bigint not null,
    horizon_days integer not null,
    point        numeric(14,2),
    lo           numeric(14,2),
    hi           numeric(14,2),
    primary key (run_id, as_of, model_id, horizon_days)
);

create table if not exists ml.drift_reports (
    report_id bigserial primary key,
    run_id    text not null,
    as_of     date not null,
    model_id  bigint,
    status    text not null,              -- ok | watch | alert
    report    jsonb not null,
    created_at timestamptz not null default now()
);
