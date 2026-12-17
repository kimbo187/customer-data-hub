"""The matching together with the database and dbt."""

from datetime import date

import pytest
from conftest import phone, reception, web

from hub.customers import decide, match_customers, open_questions
from hub.demo import demo_truth, write_demo_files
from hub.intake import NotAllowed, load, process_inbox
from hub.tables import SALES, build_everything, build_tables

TODAY = date(2026, 12, 8)


@pytest.fixture
def demo_week(hub):
    write_demo_files(hub.inbox, today=TODAY)
    for source in hub.contracts:
        process_inbox(hub, source)
    return build_everything(hub)


def customer_of(query, order):
    return query("SELECT customer_id FROM matching.customer_orders WHERE order_key = %s", order)


def test_the_demo_week_is_matched_correctly(query, demo_week):
    """Compare every pair of orders with the truth, which the files do not contain."""
    truth = demo_truth(TODAY)
    found = query("SELECT order_key, customer_id FROM analytics.customer_orders")
    assert len(found) == 360
    joined = right = should = 0
    for i, (order_a, customer_a) in enumerate(found):
        for order_b, customer_b in found[:i]:
            same = truth[order_a] == truth[order_b]
            joined += customer_a == customer_b
            should += same
            right += same and customer_a == customer_b
    assert right == joined  # nobody is mixed up with someone else
    assert right / should > 0.85


def test_customer_totals(query, demo_week):
    matched, warnings = demo_week
    assert warnings == []
    assert query("SELECT count(*), sum(orders) FROM analytics.customers") == [
        (matched["customers"], 360)
    ]
    assert query("SELECT count(*) > 20 FROM analytics.customers WHERE sources > 1") == [(True,)]


def test_ids_stay_the_same_when_nothing_changes(hub, query, demo_week):
    sql = "SELECT * FROM matching.customer_orders ORDER BY 1"
    before = query(sql)
    match_customers(hub)
    assert query(sql) == before


def test_old_customers_keep_their_id_when_new_orders_arrive(hub, query, send):
    load(hub, send("phone", "phone_2026-12-01.xlsx", phone(date(2026, 12, 1), 20)))
    build_everything(hub)
    before = dict(query("SELECT * FROM matching.customer_orders"))
    load(hub, send("web", "web_2026-12-02.json", web(date(2026, 12, 2), 24)))
    load(hub, send("reception", "reception_2026-12-02.csv", reception(date(2026, 12, 2), 24)))
    build_everything(hub)
    after = dict(query("SELECT * FROM matching.customer_orders"))
    assert len(after) > len(before)
    assert {order: after[order] for order in before} == before


def test_an_answer_joins_two_customers_and_the_old_id_can_be_followed(hub, query, demo_week):
    order_a, _, order_b, *_ = open_questions(hub)[0]
    ids = {customer_of(query, order_a)[0][0], customer_of(query, order_b)[0][0]}
    assert len(ids) == 2
    decide(hub, order_a, order_b, True, "test")
    build_everything(hub)
    ((kept,),) = customer_of(query, order_a)
    assert customer_of(query, order_b) == [(kept,)] and kept in ids
    (old,) = ids - {kept}
    assert query("SELECT merged_into FROM matching.customers WHERE customer_id = %s", old) == [
        (kept,)
    ]
    assert (order_a, order_b) not in {(q[0], q[2]) for q in open_questions(hub)}

    # The answer can be changed, and then they are two customers again.
    decide(hub, order_a, order_b, False, "test")
    match_customers(hub)
    assert customer_of(query, order_a) != customer_of(query, order_b)


def test_an_answer_cannot_go_against_the_personal_numbers(hub, query, demo_week):
    ((a, b),) = query(
        "SELECT min(order_key), max(order_key) FROM restricted.cleaned_orders"
        " WHERE customer_token IS NOT NULL AND source = 'phone'"
        " HAVING count(DISTINCT customer_token) > 1"
    )
    with pytest.raises(NotAllowed):
        decide(hub, a, b, True, "test")
    with pytest.raises(NotAllowed, match="must exist"):
        decide(hub, a, "web-nothing", True, "test")


def test_no_contact_details_in_the_matching_tables(hub, query, demo_week):
    text = "".join(
        row[0]
        for table in ("customers", "customer_orders", "review", "decisions")
        for row in query(f"SELECT t::text FROM matching.{table} AS t")
    )
    assert "@" not in text and "+4670" not in text


def test_the_sales_step_does_not_need_the_matching(hub, query, send):
    load(hub, send("web", "web_2026-12-01.json", web(date(2026, 12, 1))))
    build_tables(hub, SALES)
    assert query("SELECT count(*) FROM analytics.daily_sales") == [(1,)]
    assert query("SELECT to_regclass('analytics.customers')") == [(None,)]
