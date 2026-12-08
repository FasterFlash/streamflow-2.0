
  
  create view "streamflow"."main"."stg_customers__dbt_tmp" as (
    with source as (
    select * from read_csv_auto('/data/customers.csv', header=true)
)

select
    customer_id,
    cast(signup_date as date)   as signup_date,
    acquisition_channel,
    region,
    initial_tier,
    cohort_month
from source
  );
