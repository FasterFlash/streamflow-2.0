-- Every MRR change, classified HERE from the customer's MRR before/after and
-- their history, not from any label the engine attached. The engine keeps its
-- own independent bookkeeping (bronze.ledger_daily); gold_reconciliation
-- checks that the two agree.
--
--   new           0 -> >0, customer has never churned before
--   reactivation  0 -> >0, customer has churned before
--   expansion     >0 -> higher >0 (upgrade, price rise)
--   contraction   >0 -> lower >0  (downgrade, discount, price cut)
--   churn         >0 -> 0
with mrr_events as (
    select
        run_id,
        event_seq,
        sim_date,
        customer_id,
        event_type,
        reason,
        mrr_before,
        mrr_after,
        mrr_after - mrr_before                                        as mrr_delta,
        coalesce(
            count(*) filter (where event_type = 'subscription_churned') over (
                partition by run_id, customer_id
                order by event_seq
                rows between unbounded preceding and 1 preceding
            ), 0)                                                     as prior_churns
    from {{ ref('silver_events') }}
    where mrr_before is not null
      and mrr_after is not null
)

select
    run_id,
    event_seq,
    sim_date,
    customer_id,
    event_type,
    reason,
    mrr_before,
    mrr_after,
    mrr_delta,
    case
        when mrr_before = 0 and mrr_after > 0 and prior_churns > 0 then 'reactivation'
        when mrr_before = 0 and mrr_after > 0                      then 'new'
        when mrr_before > 0 and mrr_after = 0                      then 'churn'
        when mrr_delta > 0                                         then 'expansion'
        when mrr_delta < 0                                         then 'contraction'
    end                                                               as movement_type
from mrr_events
where mrr_delta <> 0
