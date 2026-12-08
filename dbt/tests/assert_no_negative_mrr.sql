select run_id, month_start, closing_mrr from {{ ref('gold_mrr_bridge_monthly') }} where closing_mrr < 0
union all
select run_id, valid_from, mrr from {{ ref('silver_customer_state_history') }} where mrr < 0
