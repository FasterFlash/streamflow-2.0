-- Spells must be a lossless regrouping of the event log: one spell per subscription_started,
-- one ended spell per subscription_churned, and the churn hazard table must contain every churn.
with ev as (
    select run_id,
           count(*) filter (where event_type = 'subscription_started')  as starts,
           count(*) filter (where event_type = 'subscription_churned')  as churns
    from {{ ref('silver_events') }} group by 1
),
sp as (
    select run_id, count(*) as spells, count(*) filter (where not is_censored) as ended
    from {{ ref('silver_spells') }} group by 1
),
hz as (
    select run_id, sum(churned_voluntary + churned_involuntary) as hazard_churns
    from {{ ref('gold_churn_hazard') }} group by 1
)
select ev.run_id, ev.starts, sp.spells, ev.churns, sp.ended, hz.hazard_churns
from ev join sp using (run_id) join hz using (run_id)
where ev.starts <> sp.spells or ev.churns <> sp.ended or ev.churns <> hz.hazard_churns
