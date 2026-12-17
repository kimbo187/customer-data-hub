"""A week of synthetic sales from an invented gym chain, with faults planted on purpose.

No real people: personal numbers come from Skatteverket's published list of test numbers,
phone numbers from the range PTS reserves for fiction, and addresses use example.com.
"""

import csv
import io
import json
import os
import random
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook

from .operations import STOCKHOLM

TEST_NUMBERS = """
199001012385 199001022384 199001032391 199001052381 199001072397 199001092387 199001102392
199001112383 199001122390 199001132399 199001142398 199001152389 199001162388 199001172387
199001182394 199001192385 199001202382 199001212399 199001222398 199001232389 199001242396
199001252395 199001262394 199001272385 199001282384 199001292383 199001302398 199001312397
199002012384 199002022383 199002032382 199002042381 199002052380 199002062389 199002072388
199002082387 199002092394 199002102391 199002112390 199002122399 199002132398 199002142389
199002152396 199002162395 199002172394 199002182393 199002192384 199002202381 199002212380
199002222389 199002232388 199002242387 199001032383 199001072389 199001102384 199001112391
199001122382 199001142380 199001152397 199001162396
""".split()
FIRST = (
    "Anna Erik Maria Lars Sara Johan Amina Karl Elin Omar Ida Nils Lina Yusuf Eva Björn "
    "Sofia Åke Fatima Göran"
).split()
LAST = (
    "Andersson Öberg Lindqvist Haddad Ström Nyberg Ek Åkesson Holm Sjögren Berg Ali Lund "
    "Wikström Forsberg"
).split()
PLANS = {"Bas": 299, "Plus": 399, "Premium": 549, "Student": 249}
SELLERS = ["Petra", "Viktor", "Leila", "Max"]


def _people() -> list[dict]:
    rng = random.Random(7)
    people = []
    for index, number in enumerate(TEST_NUMBERS):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        ascii_name = f"{first}.{last}".lower().translate(str.maketrans("åäö", "aao"))
        people.append(
            {
                "index": index,
                "number": number,
                "first": first,
                "last": last,
                "email": f"{ascii_name}{index}@example.com",
                "phone": f"07017406{5 + index:02d}",
                "zip": f"{rng.randint(111, 199)} {rng.randint(10, 99)}",
            }
        )
        if index % 10 == 1:  # families: same last name, phone and address
            people[-1] |= {name: people[-2][name] for name in ("last", "phone", "zip")}
    return people


def _as_written_by(source: str, person: dict) -> dict:
    """Each system has its own version of some people, which makes the matching necessary."""
    index = person["index"]
    changes = {}
    if source == "web":
        if index % 10 == 4:  # a new phone number
            changes["phone"] = f"07017406{65 + index % 35}"
        if index % 9 == 2:  # a letter is missing
            changes["last"] = person["last"][:2] + person["last"][3:]
        if index % 6 == 1:  # a keyboard without å, ä and ö
            for name in ("first", "last"):
                changes[name] = person[name].translate(str.maketrans("åäöÅÄÖ", "aaoAAO"))
    if source == "reception":
        if index % 8 == 3:  # another address
            changes["email"] = f"private{index}@example.com"
        if index % 13 == 5:
            changes["first"] = person["first"][0]
    return person | changes


def demo_truth(today: date) -> dict[str, str]:
    """Which person is behind each order. Only the tests use this."""
    return {
        f"{source}-{order['id']}": order["number"]
        for source, count in {"web": 24, "phone": 18, "reception": 20}.items()
        for days_ago in range(1, 8)
        for order in _orders(source, today - timedelta(days=days_ago), count)
    }


def _orders(source: str, day: date, count: int) -> list[dict]:
    """The same people buy in several channels, so the sources overlap."""
    rng = random.Random(f"{source}-{day.toordinal() % 7}")
    orders = []
    for index, person in enumerate(rng.sample(_people(), count), start=1):
        plan = rng.choice(list(PLANS))
        orders.append(
            _as_written_by(source, person)
            | {
                "id": f"{source[0].upper()}{day:%y%m%d}{index:03d}",
                "time": datetime(day.year, day.month, day.day, rng.randint(8, 20), index % 60),
                "plan": plan,
                "price": PLANS[plan],
                "outcome": rng.choices(["sold", "cancelled", "kept"], [80, 13, 7])[0],
                "seller": rng.choice(SELLERS),
            }
        )
    return orders


def web_file(orders: list[dict]) -> bytes:
    states = {"sold": "completed", "cancelled": "cancelled", "kept": "retained"}
    records = [
        {
            "id": o["id"],
            "createdAt": o["time"].isoformat(),
            "state": states[o["outcome"]],
            "plan": {"name": o["plan"].lower(), "price": o["price"]},
            "customer": {
                "firstName": o["first"].lower() if i % 6 == 0 else o["first"],
                "lastName": o["last"],
                "email": o["email"].upper() if i % 5 == 0 else o["email"],
                "mobile": None if i % 7 == 0 else f"+46{o['phone'][1:]}",
                "zip": o["zip"],
            },
        }
        for i, o in enumerate(orders)
    ]
    return json.dumps({"orders": records}, ensure_ascii=False, indent=1).encode()


def phone_file(orders: list[dict], day: date, phone_header: str = "Mobil") -> bytes:
    outcomes = {"sold": "Såld", "cancelled": "Ånger", "kept": "Räddad"}
    book = Workbook()
    sheet = book.active
    sheet.append(["Försäljningsrapport telefon"])
    sheet.append([f"Skapad {day}"])
    sheet.append([])
    sheet.append(
        ["Ordernr", "Säljdatum", "Utfall", "Produkt", "Pris", "Kund", "Personnr", phone_header,
         "Säljare"]
    )  # fmt: skip
    for i, o in enumerate(orders):
        name = f"{o['last']}, {o['first']}" if i % 4 == 0 else f"{o['first']} {o['last']}"
        sheet.append(
            [
                o["id"],
                o["time"].replace(hour=0, minute=0),
                outcomes[o["outcome"]],
                o["plan"],
                o["price"],
                f" {name}  " if i % 5 == 0 else name,
                f"{o['number'][:8]}-{o['number'][8:]}",
                int(o["phone"]),  # Excel treats it as a number and drops the leading zero
                o["seller"],
            ]
        )
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def reception_file(orders: list[dict]) -> bytes:
    text = io.StringIO(newline="")
    writer = csv.writer(text, delimiter=";")
    writer.writerow(
        ["KVITTO", "DATUM", "STATUS", "ABONNEMANG", "BELOPP", "FNAMN", "ENAMN", "PNR", "TEL",
         "EPOST", "POSTNR", "KASSA"]
    )  # fmt: skip
    for i, o in enumerate(orders):
        phone = o["phone"]
        writer.writerow(
            [
                o["id"],
                f"{o['time']:%d/%m/%Y}",
                "MAK" if o["outcome"] == "cancelled" else "OK",
                o["plan"].upper(),
                f"{o['price']},00",
                o["first"].upper(),
                o["last"].upper(),
                "" if i % 4 == 0 else f"{o['number'][2:8]}-{o['number'][8:]}",
                f"{phone[:3]}-{phone[3:6]} {phone[6:8]} {phone[8:]}",
                "" if i % 3 == 0 else o["email"],
                o["zip"].replace(" ", ""),
                f"KASSA{i % 3 + 1}",
            ]
        )
    return text.getvalue().encode("cp1252")


def write_demo_files(inbox: Path, today: date | None = None) -> int:
    """Write the seven days before today. The faults are listed in the README."""
    today = today or datetime.now(STOCKHOLM).date()
    days = [today - timedelta(days=n) for n in range(7, 0, -1)]
    files: list[tuple[str, str, bytes]] = []
    phone_days = [_orders("phone", day, 18) for day in days]

    for number, day in enumerate(days, start=1):
        web = _orders("web", day, 24)
        web[3]["email"] = "no-address"
        web.append(web[5])  # the same order exported twice
        if number != 6:  # day 6 never arrives
            files.append(("web", f"web_{day}.json", web_file(web)))
        if number == 3:  # the same file sent twice
            files.append(("web", f"web_{day} (1).json", web_file(web)))

        phone = phone_days[number - 1]
        phone[2]["number"] = phone[2]["number"][:-1] + str((int(phone[2]["number"][-1]) + 1) % 10)
        if number == 5:  # an order from day 2 is sent again, because the customer cancelled it
            earlier = next(order for order in phone_days[1][3:] if order["outcome"] == "sold")
            phone = [*phone, earlier | {"outcome": "cancelled"}]
        header = "Mobilnr" if number == 7 else "Mobil"  # a renamed column
        files.append(("phone", f"phone_{day}.xlsx", phone_file(phone, day, header)))
        if number == 4:  # a corrected file for the same day, with one order cancelled
            corrected = [dict(order) for order in phone]
            corrected[0]["outcome"] = "cancelled" if phone[0]["outcome"] != "cancelled" else "sold"
            files.append(("phone", f"phone_{day}_v2.xlsx", phone_file(corrected, day)))

        reception = reception_file(_orders("reception", day, 20))
        if number == 5:  # the transfer broke halfway
            reception = reception[: len(reception) // 3]
        files.append(("reception", f"reception_{day}.csv", reception))

    # Give the files increasing timestamps, so they are processed in the order they were sent.
    start = datetime.now().timestamp() - len(files)
    for order, (source, name, data) in enumerate(files):
        path = inbox / source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.utime(path, (start + order, start + order))
    return len(files)
