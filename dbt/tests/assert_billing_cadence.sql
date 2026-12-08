-- Customers are billed once per billing cycle, never daily. Two successful payments by the same
-- customer must be at least (cycle - longest retry offset) days apart: the shortest legitimate gap
-- is a charge rescued by the last retry, after which the next cycle stays anchored to the original
-- due date. Anything shorter means a customer was charged twice for one period.
with cfg as (
    select run_id,
           (params -> 'sim' ->> 'billing_cycle_days')::int as cycle,
           (select max(x::int) from jsonb_array_elements_text(params -> 'payments' -> 'retry_offsets_days') x) as max_retry
    from {{ source('bronze', 'run') }}
),
pays as (
    select run_id, customer_id, sim_date,
           lag(sim_date) over (partition by run_id, customer_id order by event_seq) as prev_date
    from {{ ref('silver_events') }}
    where event_type = 'payment_succeeded'
)
select p.run_id, p.customer_id, p.prev_date, p.sim_date, p.sim_date - p.prev_date as gap_days
from pays p join cfg using (run_id)
where p.prev_date is not null and p.sim_date - p.prev_date < cfg.cycle - cfg.max_retry
