-- Payment health: how often charges fail, how many retries rescue, what failure costs.
with pay as (
    select
        run_id,
        date_trunc('month', sim_date)::date                                            as month_start,
        count(*) filter (where event_type = 'payment_succeeded')                       as payments_succeeded,
        count(*) filter (where event_type = 'payment_failed')                          as payment_failures,
        count(*) filter (where event_type = 'payment_succeeded' and attempt > 1)       as recovered_by_retry,
        coalesce(sum(amount) filter (where event_type = 'payment_succeeded'), 0)       as cash_collected
    from {{ ref('silver_events') }}
    where event_type in ('payment_succeeded', 'payment_failed')
    group by run_id, date_trunc('month', sim_date)
),

invol as (
    select
        run_id,
        date_trunc('month', sim_date)::date                                            as month_start,
        count(*)                                                                       as involuntary_churned,
        coalesce(sum(mrr_before), 0)                                                   as involuntary_churn_mrr
    from {{ ref('silver_events') }}
    where event_type = 'subscription_churned' and reason = 'involuntary'
    group by run_id, date_trunc('month', sim_date)
)

select
    p.run_id, p.month_start,
    p.payments_succeeded, p.payment_failures, p.recovered_by_retry, p.cash_collected,
    round(p.payment_failures::numeric / nullif(p.payments_succeeded + p.payment_failures, 0), 4)
                                                                                       as failure_rate,
    coalesce(i.involuntary_churned, 0)                                                 as involuntary_churned,
    coalesce(i.involuntary_churn_mrr, 0)                                               as involuntary_churn_mrr
from pay p
left join invol i using (run_id, month_start)
