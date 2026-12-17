-- One row per day and source, also when nothing arrived. Without that, a lost file would look
-- like a day without sales. Check file_loaded before trusting a low number.
with days as (
    select source, period as day from {{ source('intake', 'file_status') }} where period is not null
    union all
    select source, sold_on from {{ ref('orders') }}
),

calendar as (
    select
        sources.source,
        generate_series(span.first_day, span.last_day, interval '1 day')::date as sold_on
    from (select distinct source from days) as sources
    cross join (select min(day) as first_day, max(day) as last_day from days) as span
),

loaded as (
    select source, period from {{ source('intake', 'file_status') }} where status = 'loaded'
)

select
    calendar.sold_on,
    calendar.source,
    {{ sales_kpis() }},
    bool_or(loaded.period is not null) as file_loaded
from calendar
left join {{ ref('orders') }} as orders
    on calendar.source = orders.source and calendar.sold_on = orders.sold_on
left join loaded
    on calendar.source = loaded.source and calendar.sold_on = loaded.period
group by calendar.sold_on, calendar.source
