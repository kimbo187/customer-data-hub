-- The daily table must add up to the orders, for both number of orders and revenue.
with per_order as (
    select
        count(*) as orders,
        coalesce(sum(price) filter (where status in ('sold', 'retained')), 0) as revenue
    from {{ ref('orders') }}
),

per_day as (
    select coalesce(sum(orders), 0) as orders, coalesce(sum(revenue), 0) as revenue
    from {{ ref('daily_sales') }}
)

select per_order.*, per_day.*
from per_order
cross join per_day
where per_order.orders <> per_day.orders or per_order.revenue <> per_day.revenue
