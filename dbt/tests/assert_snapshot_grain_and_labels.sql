-- (1) one row per run/snapshot/customer; (2) a label exists exactly when it is knowable;
-- (3) the label agrees with a raw-event recount for a sample.
select 'duplicate_snapshot_row' as problem, run_id, snapshot_date, customer_id
from {{ ref('gold_customer_snapshot_weekly') }}
group by run_id, snapshot_date, customer_id having count(*) > 1
union all
select 'label_known_but_not_matured', run_id, snapshot_date, customer_id
from {{ ref('gold_churn_labels_30d') }}
where churned_within_30d is not null and not label_matured
union all
select 'label_missing_but_matured', run_id, snapshot_date, customer_id
from {{ ref('gold_churn_labels_30d') }}
where churned_within_30d is null and label_matured
union all
select 'label_disagrees_with_raw', l.run_id, l.snapshot_date, l.customer_id
from {{ ref('gold_churn_labels_30d') }} l
where l.label_matured and l.customer_id % 5 = 0
  and l.churned_within_30d <> exists (
        select 1 from {{ source('bronze', 'events') }} e
        where e.run_id = l.run_id and e.customer_id = l.customer_id
          and e.event_type = 'subscription_churned'
          and e.sim_date > l.snapshot_date and e.sim_date <= l.snapshot_date + 30)
