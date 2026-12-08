
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select is_churned
from "streamflow"."main"."dim_customers"
where is_churned is null



  
  
      
    ) dbt_internal_test