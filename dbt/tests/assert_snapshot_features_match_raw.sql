-- Leakage guard. Recompute features for a sample of snapshot rows straight from bronze.events
-- with a different SQL path and the hard rule sim_date <= snapshot_date. Any difference means
-- the snapshot saw something it should not have (or missed something it should have).
with sample as (
    select * from {{ ref('gold_customer_snapshot_weekly') }} where customer_id % 7 = 0
),
raw as (
    select
        s.run_id, s.snapshot_date, s.customer_id,
        (select coalesce(sum((e.payload ->> 'sessions')::int), 0) from {{ source('bronze', 'events') }} e
          where e.run_id = s.run_id and e.customer_id = s.customer_id and e.event_type = 'usage_week'
            and e.sim_date <= s.snapshot_date and e.sim_date > s.snapshot_date - 28)      as sessions_28d,
        (select count(*) from {{ source('bronze', 'events') }} e
          where e.run_id = s.run_id and e.customer_id = s.customer_id and e.event_type = 'ticket_opened'
            and e.sim_date <= s.snapshot_date and e.sim_date > s.snapshot_date - 30)      as tickets_30d,
        (select count(*) from {{ source('bronze', 'events') }} e
          where e.run_id = s.run_id and e.customer_id = s.customer_id and e.event_type = 'payment_succeeded'
            and e.sim_date <= s.snapshot_date)                                            as payments_to_date,
        (select count(*) from {{ source('bronze', 'events') }} e
          where e.run_id = s.run_id and e.customer_id = s.customer_id and e.event_type = 'payment_failed'
            and e.sim_date <= s.snapshot_date and e.sim_date > s.snapshot_date - 56)      as payment_failures_56d
    from sample s
)
select s.run_id, s.snapshot_date, s.customer_id,
       s.sessions_28d, r.sessions_28d as raw_sessions_28d,
       s.tickets_30d, r.tickets_30d as raw_tickets_30d,
       s.payments_to_date, r.payments_to_date as raw_payments,
       s.payment_failures_56d, r.payment_failures_56d as raw_failures
from sample s
join raw r using (run_id, snapshot_date, customer_id)
where s.sessions_28d <> r.sessions_28d or s.tickets_30d <> r.tickets_30d
   or s.payments_to_date <> r.payments_to_date or s.payment_failures_56d <> r.payment_failures_56d
