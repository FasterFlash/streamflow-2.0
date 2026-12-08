
  
  create view "streamflow"."main"."int_customer_churn_features__dbt_tmp" as (
    -- Builds one row per customer with all churn-prediction features
-- This becomes the input table for the churn prediction model later

with customers as (
    select * from "streamflow"."main"."stg_customers"
),

subscriptions as (
    select * from "streamflow"."main"."stg_subscriptions"
),

tickets as (
    select * from "streamflow"."main"."stg_support_tickets"
),

usage as (
    select * from "streamflow"."main"."stg_usage_events"
),

billing as (
    select * from "streamflow"."main"."stg_billing_transactions"
),

-- tenure in months per customer (from first sub start to end or today)
tenure as (
    select
        customer_id,
        min(start_date)                                             as first_sub_date,
        max(coalesce(end_date, current_date))                       as last_active_date,
        datediff('month', min(start_date), date '2024-12-31')       as tenure_months,
        max(case when status = 'churned'
                  and end_date > '2024-12-31'
                 then 1 else 0 end)                                 as is_churned,
        max(case when status = 'churned'
                  and end_date > '2024-12-31'
                 then end_date end)                                 as churn_date,
        max(autopay_flag::int)                                      as has_autopay
    from subscriptions
    group by customer_id
),

-- usage in last 30 days vs 31-60 days -> decline signal
usage_trend as (
    select
        customer_id,
        count(case when event_date between '2024-12-01' and '2024-12-31'
                   then 1 end)                          as usage_last_30d,
        count(case when event_date between '2024-11-01' and '2024-11-30'
                   then 1 end)                          as usage_prior_30d
    from usage
    group by customer_id
),

-- failed payments flag
failed_payments as (
    select
        customer_id,
        count(case when payment_status = 'failed' then 1 end)   as failed_payment_count
    from billing
    group by customer_id
),

-- unresolved tickets + cancellation request flag
ticket_features as (
    select
        customer_id,
        count(*)                                                        as total_tickets,
        count(case when resolved_flag = false then 1 end)              as unresolved_tickets,
        max(case when category = 'cancellation_request' then 1 else 0
            end)                                                        as has_cancellation_request
    from tickets
    group by customer_id
)

select
    c.customer_id,
    c.acquisition_channel,
    c.region,
    c.initial_tier,
    c.cohort_month,
    t.tenure_months,
    t.is_churned,                                           -- TARGET variable for prediction
    t.churn_date,
    t.has_autopay,
    t.first_sub_date,
    coalesce(ut.usage_last_30d, 0)                          as usage_last_30d,
    coalesce(ut.usage_prior_30d, 0)                         as usage_prior_30d,
    case
        when coalesce(ut.usage_prior_30d, 0) = 0 then null
        else round((ut.usage_last_30d - ut.usage_prior_30d)
            / ut.usage_prior_30d::decimal * 100, 2)
    end                                                     as usage_change_pct,
    coalesce(fp.failed_payment_count, 0)                    as failed_payment_count,
    coalesce(tk.total_tickets, 0)                           as total_tickets,
    coalesce(tk.unresolved_tickets, 0)                      as unresolved_tickets,
    coalesce(tk.has_cancellation_request, 0)                as has_cancellation_request,
    case when t.tenure_months < 3 then 1 else 0 end         as is_early_tenure
from customers c
left join tenure t          using (customer_id)
left join usage_trend ut    using (customer_id)
left join failed_payments fp using (customer_id)
left join ticket_features tk using (customer_id)
  );
