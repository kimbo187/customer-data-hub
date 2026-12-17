-- One row per order, in the same format from every source.
-- An order can be sent again later, for example when the customer cancels. Its latest version
-- counts: the one in the file for the latest day.
{{ config(materialized='table') }}

with all_sources as (
    select * from {{ ref('clean_web_orders') }}
    union all
    select * from {{ ref('clean_phone_orders') }}
    union all
    select * from {{ ref('clean_reception_orders') }}
),

versions as (
    select
        *,
        row_number() over (partition by source, order_id order by period desc) as version_rank
    from all_sources
)

select
    versions.source || '-' || versions.order_id as order_key,
    versions.source,
    versions.order_id,
    versions.sold_on,
    status_map.status,
    versions.raw_status,
    versions.membership,
    versions.price,
    versions.first_name,
    versions.last_name,
    versions.email,
    versions.phone,
    versions.postal_code,
    versions.seller,
    versions.customer_token,
    versions.file_id,
    versions.row_number
from versions
left join {{ ref('status_map') }} as status_map
    on versions.source = status_map.source and versions.raw_status = status_map.raw_status
where versions.version_rank = 1
