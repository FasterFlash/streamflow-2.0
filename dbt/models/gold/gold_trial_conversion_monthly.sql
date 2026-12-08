-- Trial -> paid conversion by the month the trial STARTED (a proper cohort rate).
-- is_mature = false while some trials in the cohort have not reached their end
-- date yet; do not read an immature month's rate as final.
with trials as (
    select run_id, customer_id, sim_date as trial_start
    from {{ ref('silver_events') }}
    where event_type = 'trial_started'
),

converted as (
    select run_id, customer_id, min(sim_date) as converted_on
    from {{ ref('silver_events') }}
    where event_type = 'subscription_started' and source = 'trial_conversion'
    group by run_id, customer_id
),

maxd as (
    select run_id, max(sim_date) as max_date
    from {{ ref('silver_events') }}
    group by run_id
)

select
    t.run_id,
    date_trunc('month', t.trial_start)::date                                    as trial_month,
    count(*)                                                                    as trials,
    count(c.customer_id)                                                        as converted,
    round(100.0 * count(c.customer_id) / count(*), 2)                           as conversion_pct,
    ((date_trunc('month', t.trial_start) + interval '1 month' - interval '1 day')::date + 30)
        <= m.max_date                                                           as is_mature
from trials t
left join converted c using (run_id, customer_id)
join maxd m using (run_id)
group by t.run_id, date_trunc('month', t.trial_start), m.max_date
