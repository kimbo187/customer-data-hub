-- The reception program writes names in capitals, dates as day/month/year and decimal commas.
select
    file_id,
    row_number,
    source,
    period,
    order_id,
    to_date(sold_on, 'DD/MM/YYYY') as sold_on,
    status as raw_status,
    initcap(lower(trim(membership))) as membership,
    replace(price, ',', '.')::numeric(10, 2) as price,
    {{ clean_name('first_name') }} as first_name,
    {{ clean_name('last_name') }} as last_name,
    {{ clean_email('email') }} as email,
    {{ clean_phone('phone') }} as phone,
    {{ clean_postal_code('postal_code') }} as postal_code,
    seller,
    customer_token
from {{ source('staging', 'current_orders') }}
where source = 'reception'
