-- Did win-back pay for itself? (organic_returns = churned customers who came back with no email at all.) Emails go out in one month, responses land later, so
-- the cumulative columns are the honest ones; the monthly ones are for timing.
with sent as (
    select run_id, date_trunc('month', sim_date)::date as month_start,
           count(*) as emails_sent, sum(cost) as spend
    from {{ ref('silver_events') }}
    where event_type = 'winback_email_sent'
    group by run_id, date_trunc('month', sim_date)
),

won as (
    select run_id, date_trunc('month', sim_date)::date as month_start,
           count(*) as reactivations, sum(mrr_after) as reactivated_mrr
    from {{ ref('silver_events') }}
    where event_type = 'subscription_started' and source = 'winback'
    group by run_id, date_trunc('month', sim_date)
),

own as (
    select run_id, date_trunc('month', sim_date)::date as month_start,
           count(*) as organic_returns, sum(mrr_after) as organic_mrr
    from {{ ref('silver_events') }}
    where event_type = 'subscription_started' and source = 'organic_return'
    group by run_id, date_trunc('month', sim_date)
),

months as (
    select run_id, month_start from sent union select run_id, month_start from won
    union select run_id, month_start from own
),

joined as (
    select
        m.run_id, m.month_start,
        coalesce(s.emails_sent, 0) as emails_sent,
        coalesce(s.spend, 0)       as spend,
        coalesce(w.reactivations, 0)    as reactivations,
        coalesce(w.reactivated_mrr, 0)  as reactivated_mrr,
        coalesce(o.organic_returns, 0)  as organic_returns,
        coalesce(o.organic_mrr, 0)      as organic_mrr
    from months m
    left join sent s using (run_id, month_start)
    left join won w using (run_id, month_start)
    left join own o using (run_id, month_start)
)

select
    *,
    sum(spend) over w                    as cum_spend,
    sum(reactivations) over w            as cum_reactivations,
    sum(reactivated_mrr) over w          as cum_reactivated_mrr,
    sum(organic_returns) over w          as cum_organic_returns,
    round(sum(spend) over w / nullif(sum(reactivations) over w, 0), 2)  as cum_cost_per_reactivation,
    round(sum(spend) over w / nullif(sum(reactivated_mrr) over w, 0), 2) as cum_payback_months
from joined
window w as (partition by run_id order by month_start)
