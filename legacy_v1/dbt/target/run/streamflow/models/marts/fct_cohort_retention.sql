
  
    
    

    create  table
      "streamflow"."main"."fct_cohort_retention__dbt_tmp"
  
    as (
      -- Cohort retention matrix: for each signup cohort, what % are still active
-- at month 1, 2, 3... N after signup?
-- This is the single most impressive analytical output in this project

with subscriptions as (
    select * from "streamflow"."main"."stg_subscriptions"
),

customers as (
    select * from "streamflow"."main"."stg_customers"
),

-- assign cohort month and calculate months since signup at each subscription period
cohort_activity as (
    select
        c.customer_id,
        c.cohort_month,
        datediff('month',
            cast(c.cohort_month || '-01' as date),
            s.start_date
        )                                                       as months_since_signup,
        s.status
    from customers c
    inner join subscriptions s using (customer_id)
    where s.tier != 'trial'                                     -- exclude trial periods from retention
),

-- cohort sizes (month 0 = total who converted from trial or joined directly)
cohort_sizes as (
    select
        cohort_month,
        count(distinct customer_id)                             as cohort_size
    from customers
    group by cohort_month
),

-- count active customers per cohort per month offset
retention_counts as (
    select
        cohort_month,
        months_since_signup,
        count(distinct customer_id)                             as active_customers
    from cohort_activity
    where status in ('active', 'converted')
      and months_since_signup >= 0
    group by cohort_month, months_since_signup
),

final as (
    select
        r.cohort_month,
        r.months_since_signup,
        r.active_customers,
        cs.cohort_size,
        round(r.active_customers::decimal / nullif(cs.cohort_size, 0) * 100, 2)
                                                                as retention_rate_pct
    from retention_counts r
    left join cohort_sizes cs using (cohort_month)
)

select * from final
order by cohort_month, months_since_signup
    );
  
  