
  
    
    

    create  table
      "streamflow"."main"."dim_customers__dbt_tmp"
  
    as (
      -- Customer dimension: one row per customer, current state snapshot
-- includes all churn features for the prediction model

select * from "streamflow"."main"."int_customer_churn_features"
    );
  
  