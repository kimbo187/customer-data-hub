"""Match the cleaned orders to customers, and keep the customer ids stable between runs."""

import uuid
from collections import Counter

import psycopg

from .config import Hub
from .intake import NotAllowed
from .matching import Contact, match

DETAILS = "first_name, last_name, email, phone, postal_code, customer_token"


def match_customers(hub: Hub) -> dict[str, int]:
    """Give every order a customer. Returns the number of customers and open questions."""
    with hub.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('hub.matching'))")
        # Orders from one source with exactly the same details are one contact.
        contacts = [
            Contact(tuple(orders), *details)
            for orders, *details in conn.execute(
                f"SELECT array_agg(order_key ORDER BY order_key), {DETAILS}"
                f" FROM restricted.cleaned_orders GROUP BY source, {DETAILS} ORDER BY 1"
            )
        ]
        where = {order: i for i, contact in enumerate(contacts) for order in contact.orders}
        same, different = [], []
        for a, b, is_same in conn.execute(
            "SELECT order_a, order_b, is_same FROM matching.decisions"
        ):
            if a in where and b in where and where[a] != where[b]:
                (same if is_same else different).append((where[a], where[b]))

        result = match(contacts, same, different)
        groups = [[o for i in group for o in contacts[i].orders] for group in result.groups]
        _save_customers(conn, groups)
        conn.execute("DELETE FROM matching.review")
        with conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO matching.review VALUES (%s, %s, %s, %s)",
                [
                    (
                        *sorted((contacts[pair.a].orders[0], contacts[pair.b].orders[0])),
                        # Never show a question as certain because of rounding.
                        min(round(pair.probability, 3), 0.999),
                        pair.reason,
                    )
                    for pair in result.review
                ],
            )
        return {"customers": len(groups), "to review": len(result.review)}


def _save_customers(conn: psycopg.Connection, groups: list[list[str]]) -> None:
    before = dict(conn.execute("SELECT order_key, customer_id FROM matching.customer_orders"))
    age = {
        customer: number
        for number, (customer,) in enumerate(
            conn.execute(
                "SELECT customer_id FROM matching.customers ORDER BY created_at, customer_id"
            )
        )
    }
    # A group takes over the id that most of its orders had. With a tie the oldest id wins.
    claims = []
    for number, orders in enumerate(groups):
        for customer, count in Counter(before[o] for o in orders if o in before).items():
            claims.append((-count, age[customer], number, customer))
    chosen: dict[int, uuid.UUID] = {}
    taken: dict[uuid.UUID, int] = {}
    for _, _, number, customer in sorted(claims):
        if number not in chosen and customer not in taken:
            chosen[number] = customer
            taken[customer] = number

    new = [number for number in range(len(groups)) if number not in chosen]
    chosen |= {number: uuid.uuid4() for number in new}
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO matching.customers (customer_id) VALUES (%s)", [[chosen[n]] for n in new]
        )
        # An id that no group kept now points to the customer that has its orders.
        merged = {
            customer: chosen[number] for *_, number, customer in claims if customer not in taken
        }
        cursor.executemany(
            "UPDATE matching.customers SET merged_into = %s WHERE %s IN (customer_id, merged_into)",
            [(kept, old) for old, kept in merged.items()],
        )
        conn.execute("DELETE FROM matching.customer_orders")
        with cursor.copy("COPY matching.customer_orders FROM STDIN") as copy:
            for number, orders in enumerate(groups):
                for order in orders:
                    copy.write_row((order, chosen[number]))


def open_questions(hub: Hub) -> list[tuple]:
    """Pairs that a person should look at. This shows contact details."""
    side = "concat_ws(' ', {0}.first_name, {0}.last_name, {0}.phone, {0}.email, {0}.postal_code)"
    with hub.connect() as conn:
        return conn.execute(
            f"SELECT r.order_a, {side.format('a')}, r.order_b, {side.format('b')},"
            " r.probability, r.reason FROM matching.review AS r"
            " JOIN restricted.cleaned_orders AS a ON a.order_key = r.order_a"
            " JOIN restricted.cleaned_orders AS b ON b.order_key = r.order_b"
            " ORDER BY r.probability DESC, 1, 3"
        ).fetchall()


def decide(hub: Hub, order_a: str, order_b: str, is_same: bool, decided_by: str) -> None:
    """Save a person's answer. It is used from the next run, and can be changed later."""
    order_a, order_b = sorted((order_a, order_b))
    with hub.connect() as conn:
        rows = conn.execute(
            f"SELECT order_key, {DETAILS} FROM restricted.cleaned_orders"
            " WHERE order_key IN (%s, %s)",
            [order_a, order_b],
        ).fetchall()
        if len(rows) != 2:
            raise NotAllowed("both orders must exist, and they must be different")
        tokens = {row[-1] for row in rows}
        if None not in tokens and is_same != (len(tokens) == 1):
            raise NotAllowed("the personal numbers already give the opposite answer")
        conn.execute(
            "INSERT INTO matching.decisions (order_a, order_b, is_same, decided_by)"
            " VALUES (%s, %s, %s, %s) ON CONFLICT (order_a, order_b) DO UPDATE"
            " SET is_same = excluded.is_same, decided_by = excluded.decided_by, decided_at = now()",
            [order_a, order_b, is_same, decided_by],
        )
        conn.execute(
            "DELETE FROM matching.review WHERE order_a = %s AND order_b = %s", [order_a, order_b]
        )
