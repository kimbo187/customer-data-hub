{{ config(tags=['customers']) }}

select per_order.revenue, per_customer.revenue
from (
    select coalesce(sum(price) filter (where status in ('sold', 'retained')), 0) as revenue
    from {{ ref('orders') }}
) as per_order
cross join (
    select coalesce(sum(revenue), 0) as revenue from {{ ref('customers') }}
) as per_customer
where per_order.revenue <> per_customer.revenue
