-- Successful charges must fall inside a paying period (strict). A failed charge
-- may land on the churn day itself (final retry fails, then the customer churns).
select e.run_id, e.event_seq, e.customer_id, e.event_type, e.sim_date
from {{ ref('silver_events') }} e
left join {{ ref('silver_customer_state_history') }} h
    on  h.run_id = e.run_id and h.customer_id = e.customer_id and h.state = 'paying'
    and e.sim_date >= h.valid_from
    and (h.valid_to is null or e.sim_date < h.valid_to)
where e.event_type = 'payment_succeeded' and h.customer_id is null

union all

select e.run_id, e.event_seq, e.customer_id, e.event_type, e.sim_date
from {{ ref('silver_events') }} e
left join {{ ref('silver_customer_state_history') }} h
    on  h.run_id = e.run_id and h.customer_id = e.customer_id and h.state = 'paying'
    and e.sim_date >= h.valid_from
    and (h.valid_to is null or e.sim_date <= h.valid_to)
where e.event_type = 'payment_failed' and h.customer_id is null
