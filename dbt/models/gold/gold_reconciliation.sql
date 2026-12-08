-- The honesty check. For every run and month, compare what dbt rebuilt from the
-- event log against the engine's own bookkeeping (bronze.ledger_daily):
--   * MRR via the movement bridge              vs  ledger MRR
--   * MRR via the SCD2 state history           vs  ledger MRR
--   * paying customer count (state history)    vs  ledger count
--   * cash collected (payment events)          vs  ledger revenue
-- Every diff must be ~0. tests/assert_reconciles_to_ledger.sql fails the build otherwise.
--
-- Only COMPLETED months are checked (ledger day = last day of the month, and silver has
-- events up to at least that day). During a live run the ledger can be a few days ahead
-- of the event snapshot dbt read, so a partial month would show a false mismatch.
with watermark as (
    select run_id, max(sim_date) as last_event_date
    from {{ ref('silver_events') }}
    group by run_id
),

ledger_month_end as (
    select distinct on (run_id, date_trunc('month', sim_date))
        run_id,
        date_trunc('month', sim_date)::date as month_start,
        sim_date                            as ledger_date,
        mrr                                 as ledger_mrr,
        active_paying                       as ledger_active_paying
    from {{ source('bronze', 'ledger_daily') }}
    order by run_id, date_trunc('month', sim_date), sim_date desc
),

ledger_cash as (
    select run_id, date_trunc('month', sim_date)::date as month_start,
           sum(revenue_collected) as ledger_cash
    from {{ source('bronze', 'ledger_daily') }}
    group by run_id, date_trunc('month', sim_date)
),

state_at_month_end as (
    select
        l.run_id,
        l.month_start,
        count(distinct h.customer_id)   as dbt_active_paying,
        coalesce(sum(h.mrr), 0)         as dbt_state_mrr
    from ledger_month_end l
    left join {{ ref('silver_customer_state_history') }} h
        on  h.run_id = l.run_id
        and h.state = 'paying'
        and h.valid_from <= l.ledger_date
        and (h.valid_to is null or h.valid_to > l.ledger_date)
    group by l.run_id, l.month_start
),

dbt_cash as (
    select run_id, date_trunc('month', sim_date)::date as month_start, sum(amount) as dbt_cash
    from {{ ref('silver_events') }}
    where event_type = 'payment_succeeded'
    group by run_id, date_trunc('month', sim_date)
)

select
    l.run_id,
    l.month_start,
    l.ledger_date,
    l.ledger_mrr,
    b.closing_mrr                                            as dbt_bridge_mrr,
    s.dbt_state_mrr,
    l.ledger_active_paying,
    s.dbt_active_paying,
    lc.ledger_cash,
    coalesce(dc.dbt_cash, 0)                                 as dbt_cash,
    round(b.closing_mrr - l.ledger_mrr, 2)                   as mrr_diff_bridge,
    round(s.dbt_state_mrr - l.ledger_mrr, 2)                 as mrr_diff_state,
    s.dbt_active_paying - l.ledger_active_paying             as customers_diff,
    round(coalesce(dc.dbt_cash, 0) - lc.ledger_cash, 2)      as cash_diff
from ledger_month_end l
join watermark w using (run_id)
join {{ ref('gold_mrr_bridge_monthly') }} b using (run_id, month_start)
join state_at_month_end s using (run_id, month_start)
join ledger_cash lc using (run_id, month_start)
left join dbt_cash dc using (run_id, month_start)
where l.ledger_date = (l.month_start + interval '1 month' - interval '1 day')::date
  and l.ledger_date <= w.last_event_date
