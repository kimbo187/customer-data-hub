"""Run dbt on real files, and check the result against a calculation that shares no code with it."""

import csv
import io
import json
from collections import defaultdict
from datetime import date

import psycopg
import pytest
from conftest import phone, web
from openpyxl import load_workbook

from hub.demo import write_demo_files
from hub.intake import load, process_inbox
from hub.tables import TablesError, build_tables

TODAY = date(2026, 12, 8)
NET = {"completed", "retained", "Såld", "Räddad", "OK"}


@pytest.fixture
def demo_week(hub):
    write_demo_files(hub.inbox, today=TODAY)
    originals = {p.name: p.read_bytes() for p in hub.inbox.glob("*/*")}
    for source in hub.contracts:
        process_inbox(hub, source)
    return originals


def by_hand(originals: dict[str, bytes]) -> dict[str, tuple[str, str, float]]:
    """Work out (day, status, price) per order directly from the original files."""
    orders = {}
    for day in range(1, 8):
        name = f"web_2026-12-{day:02d}.json"
        if name in originals:
            for o in json.loads(originals[name])["orders"]:
                if "@" in o["customer"]["email"]:
                    orders[o["id"]] = (o["createdAt"][:10], o["state"], float(o["plan"]["price"]))

        corrected = f"phone_2026-12-{day:02d}_v2.xlsx"
        name = corrected if corrected in originals else f"phone_2026-12-{day:02d}.xlsx"
        if day != 7:  # rejected because of the renamed column
            sheet = load_workbook(io.BytesIO(originals[name])).active
            for number, row in enumerate(sheet.iter_rows(min_row=5, values_only=True)):
                if number != 2:  # the planted wrong personal number
                    orders[row[0]] = (f"{row[1]:%Y-%m-%d}", row[2], float(row[4]))

        if day != 5:  # rejected because the file was cut off
            text = originals[f"reception_2026-12-{day:02d}.csv"].decode("cp1252")
            for o in csv.DictReader(io.StringIO(text), delimiter=";"):
                d, m, y = o["DATUM"].split("/")
                price = float(o["BELOPP"].replace(",", "."))
                orders[o["KVITTO"]] = (f"{y}-{m}-{d}", o["STATUS"], price)
    return orders


def test_the_tables_agree_with_a_calculation_by_hand(hub, query, demo_week):
    assert build_tables(hub) == []
    expected = defaultdict(lambda: [0, 0, 0.0])
    sources = {"W": "web", "P": "phone", "R": "reception"}
    orders = by_hand(demo_week)
    for order_id, (day, status, price) in orders.items():
        row = expected[day, sources[order_id[0]]]
        row[0] += 1
        if status in NET:
            row[1] += 1
            row[2] += price
    actual = {
        (str(day), source): [count, net, float(revenue)]
        for day, source, count, net, revenue in query(
            "SELECT sold_on, source, orders, net_sales, revenue FROM analytics.daily_sales"
            " WHERE orders > 0"
        )
    }
    assert actual == dict(expected)
    assert query("SELECT count(*) FROM analytics.orders") == [(len(orders),)] == [(360,)]


def test_days_without_a_file_are_marked(hub, query, demo_week):
    build_tables(hub)
    assert query("SELECT count(*) FROM analytics.daily_sales") == [(21,)]  # 7 days, 3 sources
    assert query(
        "SELECT extract(day FROM sold_on)::int, source FROM analytics.daily_sales"
        " WHERE NOT file_loaded ORDER BY 1"
    ) == [(5, "reception"), (6, "web"), (7, "phone")]


def test_an_order_cancelled_later_is_counted_once_as_cancelled(hub, query, demo_week):
    build_tables(hub)
    assert query(
        "SELECT o.status, o.sold_on, count(*) FROM staging.current_orders AS s"
        " JOIN analytics.orders AS o USING (source, order_id)"
        " GROUP BY o.order_key, 1, 2 HAVING count(*) > 1"
    ) == [("cancelled", date(2026, 12, 2), 2)]


def test_contact_details_have_one_format(hub, query, demo_week):
    build_tables(hub)
    ((wrong,),) = query(
        "SELECT count(*) FROM restricted.cleaned_orders WHERE phone !~ '^\\+467017406[0-9]{2}$'"
        " OR email <> lower(email) OR postal_code !~ '^[0-9]{3} [0-9]{2}$'"
        " OR last_name = upper(last_name) OR last_name <> trim(last_name)"
    )
    assert wrong == 0
    # The same person has the same spelling in every source.
    ((spellings,),) = query(
        "SELECT max(n) FROM (SELECT count(DISTINCT (first_name, last_name)) AS n"
        " FROM restricted.cleaned_orders WHERE phone IS NOT NULL GROUP BY phone) AS x"
    )
    assert spellings == 1


def test_an_unknown_status_stops_the_build_and_keeps_the_last_good_tables(hub, query, send):
    load(hub, send("web", "web_2026-12-01.json", web(date(2026, 12, 1))))
    build_tables(hub)
    load(hub, send("web", "web_2026-12-02.json", web(date(2026, 12, 2))))
    query("UPDATE staging.orders SET status = 'paused' WHERE order_id LIKE 'W261202%%' RETURNING 1")
    with pytest.raises(TablesError, match="not_null_cleaned_orders_status"):
        build_tables(hub)
    assert query("SELECT count(*) FROM analytics.orders") == [(10,)]


def test_a_phone_number_that_cannot_be_read_gives_a_warning(hub, query, send):
    load(hub, send("phone", "phone_2026-12-01.xlsx", phone(date(2026, 12, 1))))
    query("UPDATE staging.orders SET phone = '1234567' WHERE row_number = 6 RETURNING 1")
    (warning,) = build_tables(hub)
    assert "no_contact_detail_is_lost" in warning
    assert query("SELECT count(*) FROM analytics.orders") == [(10,)]  # the order itself is kept


def test_analysts_cannot_read_contact_details(hub, demo_week):
    build_tables(hub)
    with hub.connect() as conn:
        conn.execute("SET ROLE hub_analyst")
        assert conn.execute("SELECT count(*) FROM analytics.daily_sales").fetchone() == (21,)
    for table in ("restricted.cleaned_orders", "staging.orders", "vault.personal_numbers"):
        with hub.connect() as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SET ROLE hub_analyst")
            conn.execute(f"SELECT * FROM {table}")


def test_no_contact_details_in_analytics(hub, query, demo_week):
    build_tables(hub)
    columns = {c for (c,) in query(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'analytics'"
    )}  # fmt: skip
    assert not columns & {"first_name", "last_name", "email", "phone", "postal_code"}
    assert "customer_token" not in columns


def test_building_twice_gives_the_same_tables(hub, query, demo_week):
    build_tables(hub)
    first = query("SELECT * FROM analytics.daily_sales ORDER BY 1, 2")
    build_tables(hub)
    assert query("SELECT * FROM analytics.daily_sales ORDER BY 1, 2") == first
