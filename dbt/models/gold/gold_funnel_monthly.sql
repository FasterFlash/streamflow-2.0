-- Monthly customer-flow counts from the event log, plus cash collected.
-- (Rates by trial cohort live in gold_trial_conversion_monthly, because a
-- trial that starts this month converts next month.)
select
    run_id,
    date_trunc('month', sim_date)::date                                            as month_start,
    count(*) filter (where event_type = 'lead_created')                            as leads,
    count(*) filter (where event_type = 'trial_started')                           as trials_started,
    count(*) filter (where event_type = 'trial_expired')                           as trials_lapsed,
    count(*) filter (where event_type = 'subscription_started'
                       and source = 'trial_conversion')                            as trial_conversions,
    count(*) filter (where event_type = 'subscription_started'
                       and source = 'direct')                                      as direct_signups,
    count(*) filter (where event_type = 'subscription_started'
                       and source = 'winback')                                     as winback_reactivations,
    count(*) filter (where event_type = 'subscription_started'
                       and source = 'organic_return')                              as organic_returns,
    count(*) filter (where event_type = 'subscription_churned'
                       and reason = 'voluntary')                                   as churned_voluntary,
    count(*) filter (where event_type = 'subscription_churned'
                       and reason = 'involuntary')                                 as churned_involuntary,
    count(*) filter (where event_type = 'payment_failed' and attempt = 1)          as first_payment_failures,
    count(*) filter (where event_type = 'ticket_opened')                           as tickets_opened,
    count(*) filter (where event_type = 'winback_email_sent')                      as winback_emails,
    coalesce(sum(cost) filter (where event_type = 'winback_email_sent'), 0)        as winback_spend,
    coalesce(sum(amount) filter (where event_type = 'payment_succeeded'), 0)       as cash_collected
from {{ ref('silver_events') }}
group by run_id, date_trunc('month', sim_date)
