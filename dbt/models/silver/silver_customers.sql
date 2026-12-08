-- One row per customer (per run): who they are, from their lead_created event.
select
    run_id,
    customer_id,
    sim_date                                    as lead_date,
    date_trunc('month', sim_date)::date         as lead_month,
    payload ->> 'channel'                       as channel,
    payload ->> 'plan_intent'                   as plan_intent,
    (payload ->> 'autopay')::boolean            as autopay
from {{ source('bronze', 'events') }}
where event_type = 'lead_created'
