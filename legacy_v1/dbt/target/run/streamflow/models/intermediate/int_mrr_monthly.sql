
  
  create view "streamflow"."main"."int_mrr_monthly__dbt_tmp" as (
    -- Builds month-by-month MRR movement table
-- new / expansion / contraction / churn / recurring broken out per month

with billing as (
    select * from "streamflow"."main"."stg_billing_transactions"
),

monthly as (
    select
        date_trunc('month', transaction_date)::date     as mrr_month,
        customer_id,
        mrr_movement_type,
        sum(amount)                                     as amount
    from billing
    where payment_status = 'success'
      and mrr_movement_type != 'recurring'              -- recurring is not MRR movement
    group by 1, 2, 3
)

select
    mrr_month,
    sum(case when mrr_movement_type = 'new'         then amount else 0 end)  as new_mrr,
    sum(case when mrr_movement_type = 'expansion'   then amount else 0 end)  as expansion_mrr,
    sum(case when mrr_movement_type = 'contraction' then amount else 0 end)  as contraction_mrr,
    sum(case when mrr_movement_type = 'churn'       then amount else 0 end)  as churned_mrr,
    sum(amount)                                                               as net_mrr_movement,
    count(distinct customer_id)                                               as customers_with_movement
from monthly
group by mrr_month
order by mrr_month
  );
