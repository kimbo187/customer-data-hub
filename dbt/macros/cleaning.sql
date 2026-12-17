{# One place for each cleaning rule, so every source is cleaned in the same way. #}

{# +46701740605 from 070-174 06 05, 0046701740605, 46701740605 or 701740605.
   The last one is a number where Excel has dropped the leading zero.
   Anything that does not look like a phone number becomes null, and a test warns about it. #}
{% macro clean_phone(column) %}
{%- set digits -%} regexp_replace({{ column }}, '[^0-9]', '', 'g') {%- endset -%}
    case
        when trim({{ column }}) ~ '^(\+|00)'
            then '+' || regexp_replace(regexp_replace({{ digits }}, '^00', ''), '^460', '46')
        when {{ digits }} ~ '^46[0-9]{8,10}$'
            then '+' || regexp_replace({{ digits }}, '^460', '46')
        when {{ digits }} ~ '^0[1-9][0-9]{6,9}$' then '+46' || substr({{ digits }}, 2)
        when {{ digits }} ~ '^7[0-9]{8}$' then '+46' || {{ digits }}
    end
{% endmacro %}

{# Names written entirely in capitals or small letters get a capital first letter.
   Mixed names such as "von Essen" are left alone, because someone chose that spelling. #}
{% macro clean_name(column) %}
{%- set name -%} regexp_replace(trim({{ column }}), '\s+', ' ', 'g') {%- endset -%}
    case
        when {{ name }} = '' then null
        when {{ name }} in (
            upper({{ name }} collate "und-x-icu"), lower({{ name }} collate "und-x-icu")
        ) then initcap({{ name }} collate "und-x-icu")
        else {{ name }}
    end
{% endmacro %}

{% macro clean_email(column) %}
    nullif(lower(trim({{ column }})), '')
{% endmacro %}

{# "123 45" #}
{% macro clean_postal_code(column) %}
    nullif(
        regexp_replace(regexp_replace({{ column }}, '[^0-9]', '', 'g'), '^(\d{3})(\d{2})$', '\1 \2'),
        ''
    )
{% endmacro %}

{# The same KPI definitions in every table. "Retained" is a customer who wanted to cancel
   but decided to stay. #}
{% macro sales_kpis(table='orders') %}
    count({{ table }}.order_key) as orders,
    count(*) filter (where status in ('sold', 'retained', 'cancelled')) as gross_sales,
    count(*) filter (where status = 'cancelled') as cancelled,
    count(*) filter (where status = 'rejected') as rejected,
    count(*) filter (where status = 'retained') as retained,
    count(*) filter (where status in ('sold', 'retained')) as net_sales,
    coalesce(sum(price) filter (where status in ('sold', 'retained')), 0)::numeric(12, 2) as revenue
{% endmacro %}
