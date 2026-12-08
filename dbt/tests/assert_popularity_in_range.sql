-- Popularity is a 0-100 score.
select run_id, sim_date, popularity
from {{ source('bronze', 'ledger_daily') }}
where popularity is null or popularity < 0 or popularity > 100
