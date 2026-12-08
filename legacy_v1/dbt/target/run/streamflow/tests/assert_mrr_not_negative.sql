
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  -- New and expansion MRR should never be negative
-- Negative values would indicate data corruption in billing source

select mrr_month, new_mrr, expansion_mrr
from "streamflow"."main"."fct_mrr_movements"
where new_mrr < 0
   or expansion_mrr < 0
  
  
      
    ) dbt_internal_test