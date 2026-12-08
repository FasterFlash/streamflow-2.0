
  
  create view "streamflow"."main"."stg_support_tickets__dbt_tmp" as (
    with source as (
    select * from read_csv_auto('/data/support_tickets.csv', header=true)
)

select
    ticket_id,
    customer_id,
    cast(ticket_date as date)   as ticket_date,
    category,
    cast(resolved_flag as boolean)  as resolved_flag,
    resolution_days
from source
  );
