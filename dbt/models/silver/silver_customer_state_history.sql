{{ config(post_hook=["create index on {{ this }} (run_id, state, valid_from)"]) }}
-- SCD Type 2: one row per customer per period during which (state, plan, mrr)
-- was constant. valid_from is inclusive, valid_to is exclusive (NULL = current).
-- Lets you ask "what plan / state / MRR was this customer on at date X?"
with changes as (
    select
        run_id,
        event_seq,
        customer_id,
        sim_date                                 as valid_from,
        event_type                               as change_event,
        case event_type
            when 'trial_started'         then 'trial'
            when 'trial_expired'         then 'lost'
            when 'subscription_started'  then 'paying'
            when 'mrr_changed'           then 'paying'
            when 'plan_changed'          then 'paying'
            when 'subscription_churned'  then 'churned'
        end                                      as state,
        plan,
        coalesce(mrr_after, 0)                   as mrr
    from {{ ref('silver_events') }}
    where event_type in (
        'trial_started', 'trial_expired', 'subscription_started',
        'mrr_changed', 'plan_changed', 'subscription_churned'
    )
)

select
    run_id,
    customer_id,
    event_seq                                                         as change_seq,
    state,
    plan,
    mrr,
    change_event,
    valid_from,
    lead(valid_from) over w                                           as valid_to,
    lead(valid_from) over w is null                                   as is_current
from changes
window w as (partition by run_id, customer_id order by event_seq)
