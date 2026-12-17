-- A value that was there before cleaning but not after it was not understood.
-- The order itself is fine, so this is a warning. Only the position is shown, not the value.
{{ config(severity='warn') }}

select cleaned.file_id, cleaned.row_number
from {{ ref('cleaned_orders') }} as cleaned
join {{ source('staging', 'current_orders') }} as staged
    on cleaned.file_id = staged.file_id and cleaned.row_number = staged.row_number
where (staged.phone is not null and cleaned.phone is null)
    or (staged.email is not null and cleaned.email is null)
    or (staged.postal_code is not null and cleaned.postal_code is null)
