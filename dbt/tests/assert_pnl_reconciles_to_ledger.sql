-- Every P&L component rebuilt by dbt must equal the engine's own bookkeeping, day by day.
-- Only days dbt has fully seen are compared (live runs: the ledger can be ahead of the snapshot).
with wm as (
    select run_id, max(sim_date) as last_event_date
    from {{ ref('silver_events') }} group by run_id
)
select
    g.run_id, g.sim_date,
    g.revenue - l.revenue_collected     as revenue_diff,
    g.marketing_spend - l.marketing_spend as marketing_diff,
    g.winback_spend - l.winback_spend   as winback_diff,
    g.infra_cost - l.infra_cost         as infra_diff,
    g.support_cost - l.support_cost     as support_diff,
    g.payment_fees - l.payment_fees     as fees_diff
from {{ ref('gold_pnl_daily') }} g
join {{ source('bronze', 'ledger_daily') }} l using (run_id, sim_date)
join wm using (run_id)
where g.sim_date <= wm.last_event_date
  and (abs(g.revenue - l.revenue_collected) > 0.005
    or abs(g.marketing_spend - l.marketing_spend) > 0.005
    or abs(g.winback_spend - l.winback_spend) > 0.005
    or abs(g.infra_cost - l.infra_cost) > 0.005
    or abs(g.support_cost - l.support_cost) > 0.005
    or abs(g.payment_fees - l.payment_fees) > 0.005)
