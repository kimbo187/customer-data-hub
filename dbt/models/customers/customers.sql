-- One row per customer, across all sources. The id is random and says nothing about the person.
select
    customer_orders.customer_id,
    min(orders.sold_on) as first_order,
    max(orders.sold_on) as last_order,
    count(distinct orders.source) as sources,
    string_agg(distinct orders.source, ', ' order by orders.source) as source_names,
    {{ sales_kpis('orders') }}
from {{ ref('customer_orders') }} as customer_orders
join {{ ref('orders') }} as orders
    on customer_orders.order_key = orders.order_key
group by customer_orders.customer_id
