
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    

with all_values as (

    select
        acquisition_channel as value_field,
        count(*) as n_records

    from "streamflow"."main"."dim_customers"
    group by acquisition_channel

)

select *
from all_values
where value_field not in (
    'organic_search','referral','content','partnership','paid_ads'
)



  
  
      
    ) dbt_internal_test