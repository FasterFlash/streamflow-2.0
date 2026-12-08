-- On every snapshot date the snapshot must hold exactly the customers and MRR the engine
-- ledger says exist (paying count, paying MRR, trial count). Complete days only.
with wm as (
    select run_id, max(sim_date) as last_event_date from {{ ref('silver_events') }} group by run_id
),
snap as (
    select run_id, snapshot_date,
           count(*) filter (where state = 'paying') as paying,
           coalesce(sum(mrr) filter (where state = 'paying'), 0) as mrr,
           count(*) filter (where state = 'trial')  as trials
    from {{ ref('gold_customer_snapshot_weekly') }}
    group by run_id, snapshot_date
)
select s.run_id, s.snapshot_date, s.paying, l.active_paying, s.mrr, l.mrr as ledger_mrr,
       s.trials, l.active_trials
from snap s
join {{ source('bronze', 'ledger_daily') }} l on l.run_id = s.run_id and l.sim_date = s.snapshot_date
join wm on wm.run_id = s.run_id
where s.snapshot_date <= wm.last_event_date
  and (s.paying <> l.active_paying or abs(s.mrr - l.mrr) > 0.005 or s.trials <> l.active_trials)
