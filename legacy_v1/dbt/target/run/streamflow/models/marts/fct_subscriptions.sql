
  
    
    

    create  table
      "streamflow"."main"."fct_subscriptions__dbt_tmp"
  
    as (
      -- Fact table: one row per subscription period with enriched customer context
-- Primary analytical table for cohort retention and churn analysis

with subscriptions as (
    select * from "streamflow"."main"."stg_subscriptions"
),

customers as (
    select * from "streamflow"."main"."stg_customers"
),

-- detect plan changes using LAG window function
with_plan_changes as (
    select
        s.*,
        lag(s.tier) over (
            partition by s.customer_id
            order by s.start_date
        )                                                       as previous_tier,
        row_number() over (
            partition by s.customer_id
            order by s.start_date
        )                                                       as sub_sequence
    from subscriptions s
),

final as (
    select
        s.subscription_id,
        s.customer_id,
        c.acquisition_channel,
        c.region,
        c.cohort_month,
        c.initial_tier,
        s.tier                                                  as current_tier,
        s.previous_tier,
        s.sub_sequence,
        case
            when s.sub_sequence = 1             then 'new'
            when s.tier = s.previous_tier       then 'renewal'
            when s.tier = 'pro'
             and s.previous_tier = 'basic'      then 'upgrade'
            when s.tier = 'basic'
             and s.previous_tier = 'pro'        then 'downgrade'
            when s.previous_tier = 'trial'      then 'conversion'
            else 'other'
        end                                                     as movement_type,
        s.start_date,
        s.end_date,
        s.status,
        s.autopay_flag,
        datediff('day', s.start_date,
            coalesce(s.end_date, current_date))                 as duration_days,
        datediff('month', s.start_date,
            coalesce(s.end_date, current_date))                 as duration_months
    from with_plan_changes s
    left join customers c using (customer_id)
)

select * from final
    );
  
  