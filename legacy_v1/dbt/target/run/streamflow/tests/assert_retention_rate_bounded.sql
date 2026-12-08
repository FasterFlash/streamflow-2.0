
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  -- Retention rate must be between 0 and 100
-- A value over 100 means cohort_size calculation is wrong

select cohort_month, months_since_signup, retention_rate_pct
from "streamflow"."main"."fct_cohort_retention"
where retention_rate_pct < 0
   or retention_rate_pct > 100
  
  
      
    ) dbt_internal_test