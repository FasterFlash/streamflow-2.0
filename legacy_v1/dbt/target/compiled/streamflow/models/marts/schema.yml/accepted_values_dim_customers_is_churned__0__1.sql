
    
    

with all_values as (

    select
        is_churned as value_field,
        count(*) as n_records

    from "streamflow"."main"."dim_customers"
    group by is_churned

)

select *
from all_values
where value_field not in (
    '0','1'
)


