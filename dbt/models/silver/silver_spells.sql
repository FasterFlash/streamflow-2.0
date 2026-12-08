-- One row per paying spell: subscription_started -> the next subscription_churned of the same
-- customer (or still paying = censored at the run's last date). A customer who is won back has
-- several spells. Everything is rebuilt from events, nothing from the engine ledger.
with starts as (
    select run_id, customer_id, sim_date as start_date, source, plan,
           (payload ->> 'discount_pct')::numeric as start_discount_pct,
           row_number() over (partition by run_id, customer_id order by event_seq) as n
    from {{ ref('silver_events') }}
    where event_type = 'subscription_started'
),
ends as (
    select run_id, customer_id, sim_date as end_date, reason,
           row_number() over (partition by run_id, customer_id order by event_seq) as n
    from {{ ref('silver_events') }}
    where event_type = 'subscription_churned'
),
maxd as (
    select run_id, max(sim_date) as max_date from {{ ref('silver_events') }} group by run_id
)
select
    s.run_id,
    s.customer_id,
    s.n                                           as spell_no,
    c.channel,
    s.plan,
    s.source,
    s.start_date,
    s.start_discount_pct,
    s.start_discount_pct > 0                      as started_discounted,
    e.end_date,
    e.reason                                      as end_reason,
    e.end_date is null                            as is_censored,
    coalesce(e.end_date, m.max_date)              as observed_until,
    coalesce(e.end_date, m.max_date) - s.start_date as tenure_days
from starts s
left join ends e  on e.run_id = s.run_id and e.customer_id = s.customer_id and e.n = s.n
join maxd m       on m.run_id = s.run_id
left join {{ ref('silver_customers') }} c on c.run_id = s.run_id and c.customer_id = s.customer_id
