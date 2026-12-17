-- Every order in staging must be in the cleaned table, and nothing else.
select coalesce(staged.source, cleaned.source) as source, staged.order_id, cleaned.order_id
from (select distinct source, order_id from {{ source('staging', 'current_orders') }}) as staged
full join {{ ref('cleaned_orders') }} as cleaned
    on staged.source = cleaned.source and staged.order_id = cleaned.order_id
where staged.order_id is null or cleaned.order_id is null
