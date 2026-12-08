
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  -- No usage events should exist after a customer's churn date
-- Validates temporal integrity of the dataset

select
    u.customer_id,
    u.event_date,
    s.churn_date
from "streamflow"."main"."stg_usage_events" u
inner join (
    select
        customer_id,
        max(case when status = 'churned' then end_date end) as churn_date
    from "streamflow"."main"."stg_subscriptions"
    group by customer_id
) s using (customer_id)
where s.churn_date is not null
  and u.event_date > s.churn_date
  
  
      
    ) dbt_internal_test