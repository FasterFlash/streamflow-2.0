-- For every customer, each MRR event must start from where the previous one
-- ended (first event starts from 0). Catches lost, duplicated or reordered events.
with seq as (
    select
        run_id, event_seq, customer_id, event_type, mrr_before,
        coalesce(lag(mrr_after) over (partition by run_id, customer_id order by event_seq), 0) as expected_before
    from {{ ref('silver_events') }}
    where mrr_before is not null
)
select * from seq where abs(mrr_before - expected_before) > 0.005
