
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select mrr_month
from "streamflow"."main"."fct_mrr_movements"
where mrr_month is null



  
  
      
    ) dbt_internal_test