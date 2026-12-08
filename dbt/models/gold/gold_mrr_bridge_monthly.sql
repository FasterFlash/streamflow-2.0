-- Monthly MRR bridge:  opening + new + reactivation + expansion + contraction + churn = closing.
-- contraction_mrr and churn_mrr are NEGATIVE numbers (they reduce MRR).
-- MRR = recurring price currently charged, net of active discounts.
with bounds as (
    select
        run_id,
        date_trunc('month', min(sim_date))::date as first_month,
        date_trunc('month', max(sim_date))::date as last_month
    from {{ ref('silver_events') }}
    group by run_id
),

months as (
    select b.run_id, gs::date as month_start
    from bounds b
    cross join lateral generate_series(b.first_month, b.last_month, interval '1 month') as gs
),

agg as (
    select
        run_id,
        date_trunc('month', sim_date)::date                                           as month_start,
        coalesce(sum(mrr_delta) filter (where movement_type = 'new'), 0)              as new_mrr,
        coalesce(sum(mrr_delta) filter (where movement_type = 'reactivation'), 0)     as reactivation_mrr,
        coalesce(sum(mrr_delta) filter (where movement_type = 'expansion'), 0)        as expansion_mrr,
        coalesce(sum(mrr_delta) filter (where movement_type = 'contraction'), 0)      as contraction_mrr,
        coalesce(sum(mrr_delta) filter (where movement_type = 'churn'), 0)            as churn_mrr,
        count(*) filter (where movement_type = 'new')                                 as new_customers,
        count(*) filter (where movement_type = 'reactivation')                        as reactivated_customers,
        count(*) filter (where movement_type = 'churn')                               as churned_customers
    from {{ ref('silver_mrr_movements') }}
    group by run_id, date_trunc('month', sim_date)
),

joined as (
    select
        m.run_id,
        m.month_start,
        coalesce(a.new_mrr, 0)               as new_mrr,
        coalesce(a.reactivation_mrr, 0)      as reactivation_mrr,
        coalesce(a.expansion_mrr, 0)         as expansion_mrr,
        coalesce(a.contraction_mrr, 0)       as contraction_mrr,
        coalesce(a.churn_mrr, 0)             as churn_mrr,
        coalesce(a.new_customers, 0)         as new_customers,
        coalesce(a.reactivated_customers, 0) as reactivated_customers,
        coalesce(a.churned_customers, 0)     as churned_customers
    from months m
    left join agg a using (run_id, month_start)
),

net as (
    select
        *,
        new_mrr + reactivation_mrr + expansion_mrr + contraction_mrr + churn_mrr as net_new_mrr
    from joined
),

bridged as (
    select
        *,
        coalesce(sum(net_new_mrr) over (
            partition by run_id order by month_start
            rows between unbounded preceding and 1 preceding), 0)                as opening_mrr
    from net
)

select
    run_id,
    month_start,
    opening_mrr,
    new_mrr,
    reactivation_mrr,
    expansion_mrr,
    contraction_mrr,
    churn_mrr,
    net_new_mrr,
    opening_mrr + net_new_mrr                                                     as closing_mrr,
    new_customers,
    reactivated_customers,
    churned_customers,
    -- growth quality: >1 means gains outpace losses
    round((new_mrr + reactivation_mrr + expansion_mrr)
          / nullif(-(contraction_mrr + churn_mrr), 0), 2)                         as quick_ratio,
    -- exact definition: churned MRR in the month / MRR at the start of the month
    round(100.0 * -churn_mrr / nullif(opening_mrr, 0), 2)                         as churn_pct_of_opening_mrr
from bridged
