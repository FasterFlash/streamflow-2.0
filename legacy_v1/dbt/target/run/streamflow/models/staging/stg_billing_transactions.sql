
  
  create view "streamflow"."main"."stg_billing_transactions__dbt_tmp" as (
    -- KEY: this is where the ID mismatch is reconciled
-- billing source uses 'CUST-00231' format; everything else uses integer customer_id
-- we strip the prefix here and cast to integer so downstream joins work cleanly

with source as (
    select * from read_csv_auto('/data/billing_transactions.csv', header=true)
),

reconciled as (
    select
        transaction_id,
        cast(replace(customer_id, 'CUST-', '') as integer)  as customer_id,
        customer_id                                          as customer_id_raw,
        subscription_id,
        cast(transaction_date as date)                       as transaction_date,
        amount,
        mrr_movement_type,
        payment_status
    from source
)

select * from reconciled
  );
