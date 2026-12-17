-- Phone sales writes the whole name in one field, as "First Last" or "Last, First".
-- Without a comma the last word is taken as the last name, so double last names are split wrongly.
select
    file_id,
    row_number,
    source,
    period,
    order_id,
    sold_on::date as sold_on,
    status as raw_status,
    initcap(lower(trim(membership))) as membership,
    price::numeric(10, 2) as price,
    {{ clean_name("case when full_name like '%,%' then split_part(full_name, ',', 2)
        else regexp_replace(trim(full_name), '\\s*\\S+$', '') end") }} as first_name,
    {{ clean_name("case when full_name like '%,%' then split_part(full_name, ',', 1)
        else substring(trim(full_name) from '\\S+$') end") }} as last_name,
    {{ clean_email('email') }} as email,
    {{ clean_phone('phone') }} as phone,
    {{ clean_postal_code('postal_code') }} as postal_code,
    seller,
    customer_token
from {{ source('staging', 'current_orders') }}
where source = 'phone'
