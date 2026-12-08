-- Unit economics by LEAD-MONTH cohort and acquisition channel.
--   cohort    = leads created in the month; "converted" = first paid start within 60 days of month end
--   CAC       = paid-marketing spend of the month / converted paid_ads customers (other channels cost 0
--               in this simulator; win-back spend is reported separately, not in CAC)
--   contribution per customer over a horizon H = cash collected - payment fees - infra - support,
--               measured from the customer's own first paid day. Cost rates come from the run's params.
--   a horizon is NULL until every customer of the cohort can be observed for the full H days
--   (month end + 60 + H <= last date in the data), so mature and immature cohorts are never mixed.
-- LTV here is REALISED contribution, not a forecast.
-- cohort_mature = false: recent leads have not had 60 days to convert yet, so conversion and CAC are NULL.
with cfg as (
    select run_id,
        (params -> 'costs' ->> 'infra_per_paying_per_day')::numeric as infra_rate,
        (params -> 'costs' ->> 'support_per_ticket')::numeric       as support_rate,
        (params -> 'costs' ->> 'payment_fee_pct')::numeric          as fee_pct,
        (params -> 'costs' ->> 'payment_fee_fixed')::numeric        as fee_fixed
    from {{ source('bronze', 'run') }}
),
maxd as (select run_id, max(sim_date) as max_date from {{ ref('silver_events') }} group by run_id),
leads as (
    select run_id, lead_month, channel, count(*) as leads
    from {{ ref('silver_customers') }} group by 1, 2, 3
),
first_paid as (
    select run_id, customer_id, min(start_date) as first_paid
    from {{ ref('silver_spells') }} group by 1, 2
),
cust as (
    select f.run_id, f.customer_id, f.first_paid, c.lead_month, c.channel
    from first_paid f
    join {{ ref('silver_customers') }} c using (run_id, customer_id)
    where f.first_paid <= (c.lead_month + interval '1 month')::date + 60
),
horizons as (select unnest(array[90, 180, 365]) as h),
per_cust as (
    select
        c.run_id, c.lead_month, c.channel, c.customer_id, h.h,
        coalesce((select sum((e.payload ->> 'amount')::numeric)
                  from {{ ref('silver_events') }} e
                  where e.run_id = c.run_id and e.customer_id = c.customer_id
                    and e.event_type = 'payment_succeeded'
                    and e.sim_date >= c.first_paid and e.sim_date < c.first_paid + h.h), 0)   as revenue,
        coalesce((select count(*)
                  from {{ ref('silver_events') }} e
                  where e.run_id = c.run_id and e.customer_id = c.customer_id
                    and e.event_type = 'payment_succeeded'
                    and e.sim_date >= c.first_paid and e.sim_date < c.first_paid + h.h), 0)   as n_pay,
        coalesce((select count(*)
                  from {{ ref('silver_events') }} e
                  where e.run_id = c.run_id and e.customer_id = c.customer_id
                    and e.event_type = 'ticket_opened'
                    and e.sim_date >= c.first_paid and e.sim_date < c.first_paid + h.h), 0)   as n_tickets,
        coalesce((select sum(greatest(0,
                      least(sp.observed_until, c.first_paid + h.h) - greatest(sp.start_date, c.first_paid)))
                  from {{ ref('silver_spells') }} sp
                  where sp.run_id = c.run_id and sp.customer_id = c.customer_id), 0)         as paying_days
    from cust c cross join horizons h
),
contrib as (
    select p.run_id, p.lead_month, p.channel, p.h, count(*) as customers,
           sum(p.revenue
               - (g.fee_pct * p.revenue + g.fee_fixed * p.n_pay)
               - g.infra_rate * p.paying_days
               - g.support_rate * p.n_tickets)                                               as contribution,
           sum(p.revenue)                                                                    as revenue
    from per_cust p join cfg g using (run_id)
    group by 1, 2, 3, 4
),
spend as (
    select run_id, date_trunc('month', sim_date)::date as lead_month,
           sum(marketing_spend) as marketing_spend
    from {{ ref('gold_pnl_daily') }} group by 1, 2
),
base as (
    select l.run_id, l.lead_month, l.channel, l.leads,
           coalesce(max(c.customers) filter (where c.h = 90), 0) as converted,
           case when l.channel = 'paid_ads' then s.marketing_spend else 0 end as acquisition_spend,
           m.max_date
    from leads l
    left join contrib c using (run_id, lead_month, channel)
    left join spend s using (run_id, lead_month)
    join maxd m using (run_id)
    group by l.run_id, l.lead_month, l.channel, l.leads, s.marketing_spend, m.max_date
)
select
    b.run_id, b.lead_month, b.channel, b.leads, b.converted,
    (b.lead_month + interval '1 month')::date + 60 <= b.max_date                             as cohort_mature,
    case when (b.lead_month + interval '1 month')::date + 60 <= b.max_date
         then round(100.0 * b.converted / nullif(b.leads, 0), 2) end                         as lead_to_paid_pct,
    round(b.acquisition_spend, 2)                                                            as acquisition_spend,
    case when (b.lead_month + interval '1 month')::date + 60 <= b.max_date
         then round(b.acquisition_spend / nullif(b.converted, 0), 2) end                     as cac,
    {% for h in [90, 180, 365] %}
    case when (b.lead_month + interval '1 month')::date + 60 + {{ h }} <= b.max_date
         then round(max(c.revenue)      filter (where c.h = {{ h }}) / nullif(b.converted, 0), 2) end
                                                                                             as revenue_per_customer_d{{ h }},
    case when (b.lead_month + interval '1 month')::date + 60 + {{ h }} <= b.max_date
         then round(max(c.contribution) filter (where c.h = {{ h }}) / nullif(b.converted, 0), 2) end
                                                                                             as contribution_per_customer_d{{ h }},
    {% endfor %}
    case when (b.lead_month + interval '1 month')::date + 60 + 180 <= b.max_date
         then round(max(c.contribution) filter (where c.h = 180) / nullif(b.acquisition_spend, 0), 2) end
                                                                                             as ltv_to_cac_d180
from base b
left join contrib c on c.run_id = b.run_id and c.lead_month = b.lead_month and c.channel = b.channel
group by b.run_id, b.lead_month, b.channel, b.leads, b.converted, b.acquisition_spend, b.max_date
