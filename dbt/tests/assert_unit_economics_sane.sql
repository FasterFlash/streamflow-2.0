-- Unit economics sanity: converted customers never exceed leads, realised revenue per customer
-- can only grow with the horizon, and total revenue attributed to the d90 window can never
-- exceed all cash the business actually collected.
with bad_cohort as (
    select run_id, lead_month, channel, 'converted > leads' as why
    from {{ ref('gold_unit_economics_monthly') }} where converted > leads
    union all
    select run_id, lead_month, channel, 'revenue not monotone in horizon'
    from {{ ref('gold_unit_economics_monthly') }}
    where revenue_per_customer_d180 < revenue_per_customer_d90
       or revenue_per_customer_d365 < revenue_per_customer_d180
    union all
    select run_id, lead_month, channel, 'cac without paid spend'
    from {{ ref('gold_unit_economics_monthly') }}
    where channel <> 'paid_ads' and acquisition_spend <> 0
),
over_collected as (
    select u.run_id, null::date, null::text, 'd90 revenue exceeds cash collected'
    from {{ ref('gold_unit_economics_monthly') }} u
    group by u.run_id
    having sum(u.revenue_per_customer_d90 * u.converted)
         > (select sum(revenue) from {{ ref('gold_pnl_daily') }} p where p.run_id = u.run_id)
)
select * from bad_cohort union all select * from over_collected
