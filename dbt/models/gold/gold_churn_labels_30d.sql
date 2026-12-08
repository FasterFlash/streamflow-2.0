{{ config(tags=['ml']) }}
-- The target, kept apart from the features: did this paying customer churn in the 30 days
-- AFTER the snapshot? A label is only known once 30 days have passed, so it is NULL
-- (label_matured = false) near the end of the data. Training must filter label_matured.
with wm as (
    select run_id, max(sim_date) as last_event_date
    from {{ ref('silver_events') }} group by run_id
),

paying as (
    select run_id, snapshot_date, customer_id
    from {{ ref('gold_customer_snapshot_weekly') }}
    where state = 'paying'
)

select
    p.run_id, p.snapshot_date, p.customer_id,
    (p.snapshot_date + 30 <= wm.last_event_date)                           as label_matured,
    case when p.snapshot_date + 30 <= wm.last_event_date
         then coalesce(bool_or(e.event_seq is not null), false) end        as churned_within_30d
from paying p
join wm using (run_id)
left join {{ ref('silver_events') }} e
    on  e.run_id = p.run_id and e.customer_id = p.customer_id
    and e.event_type = 'subscription_churned'
    and e.sim_date >  p.snapshot_date and e.sim_date <= p.snapshot_date + 30
group by p.run_id, p.snapshot_date, p.customer_id, wm.last_event_date
