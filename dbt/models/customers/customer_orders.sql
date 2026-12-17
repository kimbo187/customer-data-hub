-- Which customer placed which order.
select order_key, customer_id
from {{ source('matching', 'customer_orders') }}
