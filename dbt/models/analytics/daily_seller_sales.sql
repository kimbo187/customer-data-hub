-- The website has no sellers, so it is not part of this table.
select
    sold_on,
    source,
    seller,
    {{ sales_kpis() }}
from {{ ref('orders') }}
where seller is not null
group by sold_on, source, seller
