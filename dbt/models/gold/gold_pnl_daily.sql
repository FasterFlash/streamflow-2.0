-- Daily profit & loss and cash, rebuilt WITHOUT reading the engine's ledger:
--   revenue        <- payment_succeeded events
--   marketing      <- replay of marketing_spend decisions (bronze.decisions) over a date spine
--   win-back spend <- winback_email_sent events (cost per email)
--   infra          <- paying-customer count from the SCD2 state history x rate
--   support        <- ticket_opened events x cost per ticket
--   payment fees   <- percentage of revenue + fixed fee per successful payment
-- Rates and the starting cash come from the run's own stored params (bronze.run.params).
-- tests/assert_pnl_reconciles_to_ledger.sql compares every component to the engine ledger.
with spine as (
    select run_id, d::date as sim_date
    from (
        select run_id, min(sim_date) as lo, max(sim_date) as hi
        from {{ ref('silver_events') }} group by run_id
    ) b
    cross join lateral generate_series(b.lo, b.hi, interval '1 day') as d
),

cfg as (
    select
        run_id,
        (params -> 'costs' ->> 'infra_per_paying_per_day')::numeric   as infra_rate,
        (params -> 'costs' ->> 'support_per_ticket')::numeric         as support_rate,
        (params -> 'costs' ->> 'payment_fee_pct')::numeric            as fee_pct,
        (params -> 'costs' ->> 'payment_fee_fixed')::numeric          as fee_fixed,
        (params -> 'leads' ->> 'baseline_marketing_spend_per_day')::numeric as baseline_marketing,
        (params -> 'finance' ->> 'starting_cash')::numeric            as starting_cash
    from {{ source('bronze', 'run') }}
),

paying as (
    select s.run_id, s.sim_date, count(h.customer_id) as active_paying
    from spine s
    left join {{ ref('silver_customer_state_history') }} h
        on  h.run_id = s.run_id and h.state = 'paying'
        and h.valid_from <= s.sim_date
        and (h.valid_to is null or h.valid_to > s.sim_date)
    group by s.run_id, s.sim_date
),

daily_events as (
    select
        run_id, sim_date,
        coalesce(sum(amount) filter (where event_type = 'payment_succeeded'), 0)       as revenue,
        count(*) filter (where event_type = 'payment_succeeded')                       as payments,
        count(*) filter (where event_type = 'ticket_opened')                           as tickets_opened,
        coalesce(sum(cost) filter (where event_type = 'winback_email_sent'), 0)        as winback_spend
    from {{ ref('silver_events') }}
    group by run_id, sim_date
),

marketing as (
    select
        s.run_id, s.sim_date,
        coalesce(
            (select (d.params ->> 'daily')::numeric
             from {{ source('bronze', 'decisions') }} d
             where d.run_id = s.run_id and d.lever = 'marketing_spend'
               and d.applied_date is not null and d.applied_date <= s.sim_date
             order by d.applied_date desc, d.decision_id desc
             limit 1),
            c.baseline_marketing) as marketing_spend
    from spine s
    join cfg c using (run_id)
),

assembled as (
    select
        s.run_id,
        s.sim_date,
        p.active_paying,
        coalesce(e.revenue, 0)                                          as revenue,
        round(m.marketing_spend, 2)                                     as marketing_spend,
        round(coalesce(e.winback_spend, 0), 2)                          as winback_spend,
        round(p.active_paying * c.infra_rate, 2)                        as infra_cost,
        round(coalesce(e.tickets_opened, 0) * c.support_rate, 2)        as support_cost,
        round(coalesce(e.revenue, 0) * c.fee_pct
              + coalesce(e.payments, 0) * c.fee_fixed, 2)               as payment_fees,
        c.starting_cash
    from spine s
    join cfg c using (run_id)
    join paying p using (run_id, sim_date)
    join marketing m using (run_id, sim_date)
    left join daily_events e using (run_id, sim_date)
),

with_profit as (
    select
        *,
        marketing_spend + winback_spend + infra_cost + support_cost + payment_fees as total_cost,
        revenue - (marketing_spend + winback_spend + infra_cost + support_cost + payment_fees) as profit
    from assembled
),

with_cash as (
    select
        *,
        starting_cash + sum(profit) over (partition by run_id order by sim_date) as cash,
        avg(profit) over (partition by run_id order by sim_date
                          rows between 29 preceding and current row)               as avg_profit_30d
    from with_profit
)

select
    run_id, sim_date, active_paying,
    revenue, marketing_spend, winback_spend, infra_cost, support_cost, payment_fees,
    total_cost, profit, cash,
    round(avg_profit_30d, 2)                                                       as avg_profit_30d,
    case when avg_profit_30d < 0 then round(cash / -avg_profit_30d, 0) end         as runway_days
from with_cash
