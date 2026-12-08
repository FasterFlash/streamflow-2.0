
  
    
    

    create  table
      "streamflow"."main"."fct_mrr_movements__dbt_tmp"
  
    as (
      -- Final MRR movement mart with running totals
-- answers: what is our MRR trend month over month?

with monthly as (
    select * from "streamflow"."main"."int_mrr_monthly"
)

select
    mrr_month,
    new_mrr,
    expansion_mrr,
    contraction_mrr,
    churned_mrr,
    net_mrr_movement,
    customers_with_movement,
    sum(net_mrr_movement) over (
        order by mrr_month
        rows between unbounded preceding and current row
    )                                                           as cumulative_mrr,
    lag(net_mrr_movement) over (
        order by mrr_month
    )                                                           as prev_month_net_mrr,
    round(
        (net_mrr_movement - lag(net_mrr_movement) over (order by mrr_month))
        / nullif(abs(lag(net_mrr_movement) over (order by mrr_month)), 0) * 100
    , 2)                                                        as mrr_growth_pct
from monthly
    );
  
  