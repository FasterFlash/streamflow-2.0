-- dbt rebuilt MRR (two ways), paying-customer counts and cash from events only.
-- The engine kept its own books. Any disagreement is a bug in one of them.
select *
from {{ ref('gold_reconciliation') }}
where abs(mrr_diff_bridge) > 0.01
   or abs(mrr_diff_state)  > 0.01
   or customers_diff <> 0
   or abs(cash_diff) > 0.01
