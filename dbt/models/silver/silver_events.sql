{{ config(post_hook=["create index on {{ this }} (run_id, customer_id, sim_date)", "create index on {{ this }} (run_id, event_type, sim_date)"]) }}
-- Typed, flattened view of the raw event log. One row per event.
select
    run_id,
    event_seq,
    run_id || ':' || event_seq::text                         as event_key,
    sim_date,
    customer_id,
    event_type,
    payload ->> 'plan'                                       as plan,
    payload ->> 'source'                                     as source,
    payload ->> 'reason'                                     as reason,
    payload ->> 'channel'                                    as channel,
    (payload ->> 'mrr_before')::numeric(12, 2)               as mrr_before,
    (payload ->> 'mrr_after')::numeric(12, 2)                as mrr_after,
    (payload ->> 'amount')::numeric(12, 2)                   as amount,
    (payload ->> 'attempt')::int                             as attempt,
    (payload ->> 'sessions')::int                            as sessions,
    (payload ->> 'cost')::numeric(12, 2)                     as cost,
    (payload ->> 'discount_pct')::numeric(6, 4)              as discount_pct,
    payload
from {{ source('bronze', 'events') }}
