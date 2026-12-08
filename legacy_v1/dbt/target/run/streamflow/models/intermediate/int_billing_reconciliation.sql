
  
  create view "streamflow"."main"."int_billing_reconciliation__dbt_tmp" as (
    -- Business question: does every customer in billing exist in customers table?
-- Validates the CUST-XXXXX -> integer ID reconciliation done in staging

with billing_ids as (
    select distinct customer_id from "streamflow"."main"."stg_billing_transactions"
),

customer_ids as (
    select distinct customer_id from "streamflow"."main"."stg_customers"
),

-- customers in billing but NOT in customers table (should be zero)
billing_orphans as (
    select customer_id, 'in_billing_not_in_customers' as issue
    from billing_ids
    except
    select customer_id, 'in_billing_not_in_customers'
    from customer_ids
),

-- customers in customers table but NOT in billing (expected - trials, usage_based)
customers_not_billed as (
    select customer_id, 'in_customers_not_in_billing' as issue
    from customer_ids
    except
    select customer_id, 'in_customers_not_in_billing'
    from billing_ids
),

combined as (
    select * from billing_orphans
    union all
    select * from customers_not_billed
)

select * from combined
  );
