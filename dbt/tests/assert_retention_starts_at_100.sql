-- Everyone in a cohort is paying on their own first paid day.
select * from {{ ref('gold_cohort_retention') }}
where cycles_since_first_paid = 0 and retention_pct <> 100
   or retention_pct < 0 or retention_pct > 100
