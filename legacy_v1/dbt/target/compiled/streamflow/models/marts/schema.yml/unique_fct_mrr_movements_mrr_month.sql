
    
    

select
    mrr_month as unique_field,
    count(*) as n_records

from "streamflow"."main"."fct_mrr_movements"
where mrr_month is not null
group by mrr_month
having count(*) > 1


