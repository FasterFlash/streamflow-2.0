
  
  create view "streamflow"."main"."stg_subscriptions__dbt_tmp" as (
    with source as (
    select * from read_csv_auto('/data/subscriptions.csv', header=true)
)

select
    subscription_id,
    customer_id,
    tier,
    cast(start_date as date)            as start_date,
    cast(end_date as date)              as end_date,
    status,
    autopay_flag,
    previous_subscription_id
from source
  );
