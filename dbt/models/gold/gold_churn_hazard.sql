-- Churn hazard by tenure: of the customers who reached billing cycle k (30-day buckets of a paying
-- spell), what share left during it? Actuarial exposure: spells still running when the data ends
-- count as half a customer in their last, partial bucket. Voluntary and involuntary shown apart.
-- Segments: acquisition channel and whether the spell started on a discount.
with cfg as (
    select run_id, (params -> 'sim' ->> 'billing_cycle_days')::int as cycle from {{ source('bronze', 'run') }}
),
sp as (
    select s.*, cfg.cycle,
           (s.tenure_days / cfg.cycle)::int as last_bucket
    from {{ ref('silver_spells') }} s join cfg using (run_id)
),
buckets as (
    select run_id, generate_series(0, 36) as k from (select distinct run_id from sp) r
),
cells as (
    select
        sp.run_id, sp.channel, sp.started_discounted, b.k as tenure_cycle,
        count(*)                                                                     as reached,
        count(*) filter (where sp.last_bucket = b.k and not sp.is_censored
                               and sp.end_reason = 'voluntary')                      as churned_voluntary,
        count(*) filter (where sp.last_bucket = b.k and not sp.is_censored
                               and sp.end_reason = 'involuntary')                    as churned_involuntary,
        count(*) filter (where sp.last_bucket = b.k and sp.is_censored)              as censored_here
    from sp
    join buckets b on b.run_id = sp.run_id and sp.last_bucket >= b.k
    group by sp.run_id, sp.channel, sp.started_discounted, b.k
)
select
    run_id, channel, started_discounted, tenure_cycle,
    reached, churned_voluntary, churned_involuntary, censored_here,
    reached - 0.5 * censored_here                                                    as exposure,
    round(100.0 * (churned_voluntary + churned_involuntary)
          / nullif(reached - 0.5 * censored_here, 0), 2)                             as hazard_pct,
    round(100.0 * churned_voluntary   / nullif(reached - 0.5 * censored_here, 0), 2) as hazard_voluntary_pct,
    round(100.0 * churned_involuntary / nullif(reached - 0.5 * censored_here, 0), 2) as hazard_involuntary_pct
from cells
