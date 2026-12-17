from datetime import date

import pytest
from conftest import CONTRACTS, phone, reception, web

from hub.contracts import Column, ContractError, load_contracts, parse_contract
from hub.readers import ReadError, read

DAY = date(2026, 12, 1)
WEB = (CONTRACTS / "web.yml").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def contracts():
    return load_contracts(CONTRACTS)


def test_period_comes_from_the_file_name(contracts):
    web_contract = contracts["web"]
    assert web_contract.period("web_2026-12-01.json") == DAY
    assert web_contract.period("web_2026-12-01_v2.json") == DAY
    assert web_contract.period("web_2026-13-01.json") is None
    assert web_contract.period("orders.json") is None


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("  order_id: ", "  orderid: ", "unknown target column"),
        ("type: email", "type: mail", "unknown type"),
        ("format: json", "format: pdf", "unknown file format"),
        ("?P<period>", "?P<day>", "period"),
        ("from: customer.zip, type: text", "from: customer.zip, type: personal_number", "both"),
        ("  min_rows: 1\n", "", "min_rows"),
    ],
)
def test_a_wrong_contract_is_refused(old, new, message):
    assert old in WEB
    with pytest.raises(ContractError, match=message):
        parse_contract(WEB.replace(old, new))


@pytest.mark.parametrize(
    ("column", "good", "bad"),
    [
        ({"type": "date", "format": "%d/%m/%Y"}, "31/12/2026", "2026-12-31"),
        ({"type": "decimal"}, "399.50", "399,50"),
        ({"type": "decimal", "decimal_comma": True}, "399,50", "-1"),
        ({"type": "decimal"}, "0", "NaN"),
        ({"type": "choice", "choices": ("OK",)}, "OK", "ok?"),
        ({"type": "email"}, "a@example.com", "a@example"),
        ({"type": "phone"}, "+46 70-174 06 05", "070"),
        ({"type": "personal_number"}, "900101-2385", "900101-2386"),
    ],
)
def test_value_checks(column, good, bad):
    column = Column("x", "X", **column)
    assert column.problem(good, DAY) is None
    problem = column.problem(bad, DAY)
    assert problem == f"X: invalid {column.type}"
    assert bad not in problem  # messages end up in logs, so they never repeat the value


def test_each_format_is_read_as_text(contracts):
    row = read(web(DAY), contracts["web"]).rows[1]
    assert row.values["plan.price"].isdecimal()
    assert row.values["customer.mobile"].startswith("+4670")

    row = read(phone(DAY), contracts["phone"]).rows[0]
    assert row.number == 5  # the row number in Excel, after the title rows
    assert row.values["Säljdatum"] == "2026-12-01"
    assert row.values["Mobil"].startswith("7017406") and "." not in row.values["Mobil"]

    row = read(reception(DAY), contracts["reception"]).rows[0]
    assert row.number == 2
    assert row.values["BELOPP"].endswith(",00")
    assert row.values["TEL"].startswith("070-")


def test_json_numbers_are_not_rounded(contracts):
    data = b'{"orders": [{"id": 12345678901234567890, "plan": {"price": 399.10}}]}'
    values = read(data, contracts["web"]).rows[0].values
    assert values == {"id": "12345678901234567890", "plan.price": "399.10"}


@pytest.mark.parametrize("source", ["web", "phone"])
def test_a_cut_off_file_cannot_be_read(contracts, source):
    data = {"web": web, "phone": phone}[source](DAY)
    with pytest.raises(ReadError, match="cut off"):
        read(data[: len(data) // 2], contracts[source])


def test_other_unreadable_files(contracts):
    with pytest.raises(ReadError, match="empty"):
        read(b" \n", contracts["reception"])
    with pytest.raises(ReadError, match="list of records"):
        read(b'{"error": "timeout"}', contracts["web"])
    with pytest.raises(ReadError, match="used twice"):
        read(b"KVITTO;TEL;TEL\n1;2;3\n", contracts["reception"])


def test_a_line_with_the_wrong_number_of_fields_is_marked(contracts):
    rows = read(b"KVITTO;TEL\n1;2\n3\n", contracts["reception"]).rows
    assert [row.problem for row in rows] == [None, "expected 2 fields, found 1"]
