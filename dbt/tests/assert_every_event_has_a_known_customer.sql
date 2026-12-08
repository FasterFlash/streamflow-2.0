select e.run_id, e.event_seq, e.customer_id
from {{ ref('silver_events') }} e
left join {{ ref('silver_customers') }} c using (run_id, customer_id)
where c.customer_id is null
