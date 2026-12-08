-- Every customer_id in billing must exist in customers
-- If this returns any rows, the ID reconciliation in stg_billing_transactions failed

select b.customer_id
from {{ ref('stg_billing_transactions') }} b
left join {{ ref('stg_customers') }} c using (customer_id)
where c.customer_id is null