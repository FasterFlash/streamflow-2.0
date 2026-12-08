-- Usage is only logged for customers in a trial or paying period.
select e.run_id, e.event_seq, e.customer_id, e.sim_date
from {{ ref('silver_events') }} e
left join {{ ref('silver_customer_state_history') }} h
    on  h.run_id = e.run_id and h.customer_id = e.customer_id and h.state in ('trial', 'paying')
    and e.sim_date >= h.valid_from
    and (h.valid_to is null or e.sim_date < h.valid_to)
where e.event_type = 'usage_week' and h.customer_id is null
