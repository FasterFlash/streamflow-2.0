{{ config(tags=['ml']) }}
-- As-of feature table for ML. One row per (run, snapshot_date, active customer), every 7th day.
-- RULE: a feature may only use events with sim_date <= snapshot_date. Nothing about the future
-- lives here; the thing to be predicted lives in gold_churn_labels_30d.
-- tests/assert_snapshot_features_match_raw.sql recomputes features from bronze to prove no leakage.
with bounds as (
    select run_id, min(sim_date) as d0, max(sim_date) as d1
    from {{ ref('silver_events') }} group by run_id
),

snap_dates as (
    select b.run_id, d::date as snapshot_date
    from bounds b cross join lateral generate_series(b.d0, b.d1, interval '7 days') as d
),

active as (
    select s.run_id, s.snapshot_date, h.customer_id, h.state, h.plan, h.mrr,
           h.valid_from as state_since
    from snap_dates s
    join {{ ref('silver_customer_state_history') }} h
        on  h.run_id = s.run_id
        and h.state in ('paying', 'trial')
        and h.valid_from <= s.snapshot_date
        and (h.valid_to is null or h.valid_to > s.snapshot_date)
),

static as (          -- known at signup, never changes
    select run_id, customer_id,
           min(sim_date)                                           as first_seen,
           (array_agg(channel order by event_seq))[1]              as channel,
           (array_agg((payload ->> 'autopay')::boolean order by event_seq)
                filter (where event_type = 'lead_created'))[1]     as autopay
    from {{ ref('silver_events') }}
    group by run_id, customer_id
),

cde as (             -- per customer per day activity
    select run_id, customer_id, sim_date,
           coalesce(sum(sessions) filter (where event_type = 'usage_week'), 0)      as sessions,
           count(*) filter (where event_type = 'ticket_opened')                     as tickets,
           count(*) filter (where event_type = 'payment_failed')                    as pay_fail,
           count(*) filter (where event_type = 'payment_succeeded')                 as pay_ok
    from {{ ref('silver_events') }}
    where event_type in ('usage_week', 'ticket_opened', 'payment_failed', 'payment_succeeded')
    group by run_id, customer_id, sim_date
)

select
    a.run_id, a.snapshot_date, a.customer_id, a.state, a.plan, a.mrr,
    st.channel, st.autopay,
    (a.snapshot_date - st.first_seen)                                                     as customer_age_days,
    (a.snapshot_date - a.state_since)                                                     as days_in_state,
    coalesce(sum(c.pay_ok), 0)                                                            as payments_to_date,
    coalesce(sum(c.sessions) filter (where c.sim_date >  a.snapshot_date - 28), 0)        as sessions_28d,
    coalesce(sum(c.sessions) filter (where c.sim_date <= a.snapshot_date - 28
                                       and c.sim_date >  a.snapshot_date - 56), 0)        as sessions_prev_28d,
    coalesce(sum(c.tickets)  filter (where c.sim_date >  a.snapshot_date - 30), 0)        as tickets_30d,
    coalesce(sum(c.pay_fail) filter (where c.sim_date >  a.snapshot_date - 56), 0)        as payment_failures_56d
from active a
join static st using (run_id, customer_id)
left join cde c
    on  c.run_id = a.run_id and c.customer_id = a.customer_id and c.sim_date <= a.snapshot_date
group by a.run_id, a.snapshot_date, a.customer_id, a.state, a.plan, a.mrr, a.state_since,
         st.channel, st.autopay, st.first_seen
