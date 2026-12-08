-- Monthly P&L. "Revenue" is cash collected (payments), not accounting revenue recognised.
--   gross_profit     = revenue - infra - support - payment fees
--   operating_profit = gross_profit - marketing - win-back spend
select
    run_id,
    date_trunc('month', sim_date)::date                         as month_start,
    sum(revenue)                                                as revenue,
    sum(infra_cost)                                             as infra_cost,
    sum(support_cost)                                           as support_cost,
    sum(payment_fees)                                           as payment_fees,
    sum(revenue - infra_cost - support_cost - payment_fees)     as gross_profit,
    sum(marketing_spend)                                        as marketing_spend,
    sum(winback_spend)                                          as winback_spend,
    sum(profit)                                                 as operating_profit,
    (array_agg(cash order by sim_date desc))[1]                 as closing_cash,
    (array_agg(runway_days order by sim_date desc))[1]          as runway_days_at_month_end,
    round(avg(active_paying), 0)                                as avg_paying_customers,
    count(*)                                                    as days_in_data
from {{ ref('gold_pnl_daily') }}
group by run_id, date_trunc('month', sim_date)
