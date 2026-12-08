
  
  create view "streamflow"."main"."stg_usage_events__dbt_tmp" as (
    with source as (
    select * from read_csv_auto('/data/usage_events.csv', header=true)
)

select
    event_id,
    customer_id,
    cast(event_date as date)    as event_date,
    event_type,
    usage_units
from source
  );
