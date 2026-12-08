-- Logo retention by cohort. Cohort = month of a customer's FIRST paid start.
-- Cell (cohort, k) = share of the cohort that is paying k billing cycles
-- (30 days each) after their own first paid day, read from the SCD2 state history.
-- A cell is only produced when EVERY member of the cohort can be observed at k,
-- so denominators never mix mature and immature customers.
-- Reactivated customers count as active again, so a curve can tick upward.
with history as (
    select * from {{ ref('silver_customer_state_history') }}
),

first_paid as (
    select run_id, customer_id, min(valid_from) as first_paid_date
    from history
    where state = 'paying'
    group by run_id, customer_id
),

maxd as (
    select run_id, max(sim_date) as max_date
    from {{ ref('silver_events') }}
    group by run_id
),

spine as (
    select generate_series(0, 24) as k
),

cohort_cells as (
    select
        f.run_id,
        date_trunc('month', f.first_paid_date)::date    as cohort_month,
        f.customer_id,
        s.k,
        f.first_paid_date + (s.k * 30)                  as check_date
    from first_paid f
    cross join spine s
    join maxd m on m.run_id = f.run_id
    where ((date_trunc('month', f.first_paid_date) + interval '1 month' - interval '1 day')::date
           + (s.k * 30)) <= m.max_date
),

paying_intervals as (
    select run_id, customer_id, valid_from, coalesce(valid_to, date '9999-12-31') as valid_to
    from history
    where state = 'paying'
)

select
    c.run_id,
    c.cohort_month,
    c.k                                                              as cycles_since_first_paid,
    count(distinct c.customer_id)                                    as cohort_size,
    count(distinct i.customer_id)                                    as active_customers,
    round(100.0 * count(distinct i.customer_id)
          / count(distinct c.customer_id), 2)                        as retention_pct
from cohort_cells c
left join paying_intervals i
    on  i.run_id = c.run_id
    and i.customer_id = c.customer_id
    and c.check_date >= i.valid_from
    and c.check_date <  i.valid_to
group by c.run_id, c.cohort_month, c.k
