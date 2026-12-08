-- Support load and speed, by month.
with opened as (
    select run_id, date_trunc('month', sim_date)::date as month_start,
           count(*) as tickets_opened,
           count(*) filter (where payload ->> 'category' = 'technical') as technical,
           count(*) filter (where payload ->> 'category' = 'billing')   as billing,
           count(*) filter (where payload ->> 'category' = 'how_to')    as how_to,
           count(*) filter (where payload ->> 'category' = 'account')   as account
    from {{ ref('silver_events') }}
    where event_type = 'ticket_opened'
    group by run_id, date_trunc('month', sim_date)
),

resolved as (
    select run_id, date_trunc('month', sim_date)::date as month_start,
           count(*) as tickets_resolved,
           round(avg((payload ->> 'days')::numeric), 2) as avg_days_to_resolve
    from {{ ref('silver_events') }}
    where event_type = 'ticket_resolved'
    group by run_id, date_trunc('month', sim_date)
),

base as (
    select run_id, month_start, avg_paying_customers from {{ ref('gold_pnl_monthly') }}
)

select
    b.run_id, b.month_start,
    coalesce(o.tickets_opened, 0)   as tickets_opened,
    coalesce(r.tickets_resolved, 0) as tickets_resolved,
    r.avg_days_to_resolve,
    coalesce(o.technical, 0) as technical, coalesce(o.billing, 0) as billing,
    coalesce(o.how_to, 0) as how_to, coalesce(o.account, 0) as account,
    round(coalesce(o.tickets_opened, 0) * 100.0 / nullif(b.avg_paying_customers, 0), 1)
                                    as tickets_per_100_paying
from base b
left join opened o using (run_id, month_start)
left join resolved r using (run_id, month_start)
