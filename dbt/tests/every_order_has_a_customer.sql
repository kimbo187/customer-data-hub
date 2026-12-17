{{ config(tags=['customers']) }}

select orders.order_key, customer_orders.order_key
from {{ ref('orders') }} as orders
full join {{ ref('customer_orders') }} as customer_orders
    on orders.order_key = customer_orders.order_key
where orders.order_key is null or customer_orders.order_key is null
