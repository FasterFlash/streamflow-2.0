
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  -- Every customer_id in billing must exist in customers
-- If this returns any rows, the ID reconciliation in stg_billing_transactions failed

select b.customer_id
from "streamflow"."main"."stg_billing_transactions" b
left join "streamflow"."main"."stg_customers" c using (customer_id)
where c.customer_id is null
  
  
      
    ) dbt_internal_test