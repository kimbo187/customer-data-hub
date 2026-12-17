select
    order_key,
    source,
    order_id,
    sold_on,
    status,
    membership,
    price,
    seller
from {{ ref('cleaned_orders') }}
