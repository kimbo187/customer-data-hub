import dataclasses
import json
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest
from conftest import phone, reception, web

from hub import intake
from hub.demo import TEST_NUMBERS, write_demo_files
from hub.intake import NotAllowed, load, process_inbox
from hub.operations import find_missing, purge, take_new_alerts
from hub.storage import AlreadyStored

DAY = date(2026, 12, 1)
MORNING = datetime(2026, 12, 2, 7, 30, tzinfo=UTC)  # 08:30 in Stockholm


def status(query, file_id):
    return query("SELECT status FROM intake.files WHERE file_id = %s", file_id)[0][0]


def test_a_good_file_is_loaded_and_every_row_accounted_for(hub, query, send):
    assert load(hub, send("web", "web_2026-12-01.json", web(DAY))) == "loaded"
    assert query("SELECT rows_in, rows_accepted, rows_rejected FROM intake.files") == [(10, 10, 0)]
    assert query("SELECT count(*) FROM staging.current_orders") == [(10,)]


def test_the_database_refuses_counts_that_do_not_add_up(hub, query, send):
    load(hub, send("web", "web_2026-12-01.json", web(DAY)))
    with pytest.raises(psycopg.errors.CheckViolation):
        query("UPDATE intake.files SET rows_accepted = 9 RETURNING 1")


def test_the_original_is_kept_unchanged_and_encrypted(hub, query, send):
    data = reception(DAY)
    send("reception", "reception_2026-12-01.csv", data)
    ((key,),) = query("SELECT raw_key FROM intake.files")
    stored = hub.store.get(key)
    assert hub.protector.decrypt(stored) == data
    assert b"KVITTO" not in stored
    with pytest.raises(AlreadyStored):
        hub.store.put(key, b"something else")


def test_the_same_file_twice_is_loaded_once(hub, query, send):
    load(hub, send("web", "web_2026-12-01.json", web(DAY)))
    assert send("web", "web_2026-12-01 (1).json", web(DAY)) is None
    assert query("SELECT count(*) FROM staging.orders") == [(10,)]
    assert query("SELECT status FROM intake.files ORDER BY status") == [("duplicate",), ("loaded",)]


def test_a_corrected_file_replaces_the_first_one(hub, query, send):
    first = send("phone", "phone_2026-12-01.xlsx", phone(DAY, 10))
    load(hub, first)
    second = send("phone", "phone_2026-12-01_v2.xlsx", phone(DAY, 12))
    load(hub, second)
    assert status(query, first) == "superseded"
    assert query("SELECT count(*) FROM staging.current_orders") == [(12,)]
    assert query("SELECT count(*) FROM staging.orders") == [(22,)]  # the history is kept
    with pytest.raises(NotAllowed, match="superseded"):
        load(hub, first)


def test_an_older_file_cannot_replace_a_newer_one(hub, query, send):
    early, late = MORNING, MORNING + timedelta(hours=1)
    first = send("phone", "phone_2026-12-01.xlsx", phone(DAY, 10), now=early)
    second = send("phone", "phone_2026-12-01_v2.xlsx", phone(DAY, 12), now=late)
    load(hub, second)
    with pytest.raises(NotAllowed, match="newer file"):
        load(hub, first)
    assert status(query, second) == "loaded"


def test_bad_rows_are_kept_with_the_reason(hub, query, send):
    content = json.loads(web(DAY))
    content["orders"][0]["customer"]["email"] = "no-address"
    content["orders"][0]["state"] = "maybe"
    content["orders"].append(content["orders"][4])
    assert load(hub, send("web", "web_2026-12-01.json", json.dumps(content).encode())) == "loaded"
    assert query("SELECT row_number, reasons FROM intake.rejected_rows ORDER BY 1") == [
        (1, ["state: invalid choice", "customer.email: invalid email"]),
        (11, ["duplicate order_id"]),
    ]
    assert query(
        "SELECT rows_in, rows_accepted, rows_rejected, rows_duplicate FROM intake.files"
    ) == [(11, 9, 1, 1)]


def test_too_many_bad_rows_stop_the_whole_file(hub, query, send):
    data = reception(DAY).replace(b",00;", b",00kr;")
    assert load(hub, send("reception", "reception_2026-12-01.csv", data)) == "rejected"
    ((reason,),) = query("SELECT reason FROM intake.files")
    assert reason == "10 of 10 rows are invalid, most often 'BELOPP: invalid decimal'"
    assert query("SELECT count(*) FROM staging.orders") == [(0,)]


def test_a_renamed_column_is_reported_with_its_new_name(hub, query, send):
    file_id = send("phone", "phone_2026-12-01.xlsx", phone(DAY, header="Mobilnr"))
    assert load(hub, file_id) == "rejected"
    assert query("SELECT reason, new_columns FROM intake.files") == [
        ("missing columns: Mobil (new columns: Mobilnr)", ["Mobilnr"])
    ]


def test_a_file_without_orders_is_rejected(hub, query, send):
    assert load(hub, send("web", "web_2026-12-01.json", b'{"orders": []}')) == "rejected"
    assert query("SELECT reason FROM intake.files") == [("too few rows: 0",)]


def test_an_unusually_small_file_waits_for_a_decision(hub, query, send):
    for number in range(1, 4):
        day = date(2026, 12, number)
        load(hub, send("web", f"web_{day}.json", web(day, 20)))
    small = send("web", "web_2026-12-04.json", web(date(2026, 12, 4), 8))
    assert load(hub, small) == "rejected"
    assert query("SELECT message FROM intake.alerts") == [
        ("web_2026-12-04.json: only 8 rows, a normal day has about 20",)
    ]
    assert load(hub, small, accept_volume=True) == "loaded"
    assert query("SELECT count(*) FROM intake.alerts WHERE resolved_at IS NULL") == [(0,)]


def test_unexpected_names_are_stored_but_not_loaded(hub, query, send):
    assert load(hub, send("web", "export.json", web(DAY))) == "rejected"
    assert query("SELECT reason, raw_key IS NOT NULL FROM intake.files") == [
        ("unexpected file name", True)
    ]


def test_personal_numbers_are_only_readable_in_the_vault(hub, query, send):
    load(hub, send("phone", "phone_2026-12-01.xlsx", phone(DAY)))
    csv = reception(DAY).decode("cp1252").replace("KASSA1", "KASSA1;extra", 1)
    load(hub, send("reception", "reception_2026-12-01.csv", csv.encode("cp1252")))

    dump = ""
    for table in ("intake.files", "intake.rejected_rows", "intake.alerts", "staging.orders"):
        dump += "".join(row[0] for row in query(f"SELECT t::text FROM {table} AS t"))
    for number in TEST_NUMBERS:
        assert number not in dump
        assert number[2:8] + "-" + number[8:] not in dump
        assert number[:8] + "-" + number[8:] not in dump

    token, ciphertext = query("SELECT * FROM vault.personal_numbers LIMIT 1")[0]
    number = hub.protector.decrypt(ciphertext).decode()
    assert number in TEST_NUMBERS and hub.protector.token(number) == token


def test_the_same_person_gets_the_same_token_in_both_sources(hub, query, send):
    load(hub, send("phone", "phone_2026-12-01.xlsx", phone(DAY, 40)))
    load(hub, send("reception", "reception_2026-12-01.csv", reception(DAY, 40)))
    ((shared,),) = query(
        "SELECT count(*) FROM (SELECT customer_token FROM staging.orders"
        " WHERE customer_token IS NOT NULL"
        " GROUP BY 1 HAVING count(DISTINCT left(order_id, 1)) = 2) AS x"
    )
    assert shared > 0


def test_a_crash_while_loading_leaves_nothing_behind(hub, query, send, monkeypatch, tmp_path):
    file_id = send("web", "web_2026-12-01.json", web(DAY))
    with monkeypatch.context() as patch:
        patch.setattr(intake, "_finish", lambda *args: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            load(hub, file_id)
    assert query("SELECT count(*) FROM staging.orders") == [(0,)]
    assert status(query, file_id) == "received"
    # The file is still in the inbox, so the next run picks up where the last one stopped.
    again = send("web", "web_2026-12-01.json", web(DAY))
    assert again == file_id
    assert load(hub, again) == "loaded"


def test_a_failed_replay_keeps_the_loaded_data(hub, query, send):
    file_id = send("web", "web_2026-12-01.json", web(DAY))
    load(hub, file_id)
    stricter = dataclasses.replace(hub.contracts["web"], min_rows=50)
    changed = dataclasses.replace(hub, contracts=hub.contracts | {"web": stricter})
    with pytest.raises(NotAllowed, match="loaded data is kept"):
        load(changed, file_id)
    assert status(query, file_id) == "loaded"
    assert query("SELECT count(*) FROM staging.current_orders") == [(10,)]


def test_missing_files_are_reported_once_and_resolved_on_arrival(hub, query, send):
    load(hub, send("web", "web_2026-11-30.json", web(date(2026, 11, 30))))
    before_deadline = datetime(2026, 12, 2, 4, 59, tzinfo=UTC)  # 05:59 in Stockholm
    assert find_missing(hub, before_deadline) == 0
    assert find_missing(hub, MORNING) == 1
    assert find_missing(hub, MORNING) == 0
    assert take_new_alerts(hub) == ["web: no file for 2026-12-01, expected by 2026-12-02 06:00"]
    assert take_new_alerts(hub) == []
    load(hub, send("web", "web_2026-12-01.json", web(DAY)))
    assert query("SELECT count(*) FROM intake.alerts WHERE resolved_at IS NULL") == [(0,)]


def test_originals_are_deleted_after_the_retention_time(hub, query, send):
    content = json.loads(web(DAY))
    content["orders"][0]["customer"]["email"] = "no-address"
    file_id = send("web", "web_2026-12-01.json", json.dumps(content).encode(), now=MORNING)
    load(hub, file_id)
    ((key,),) = query("SELECT raw_key FROM intake.files")
    assert purge(hub, MORNING + timedelta(days=29)) == 0
    assert purge(hub, MORNING + timedelta(days=31)) == 1
    with pytest.raises(FileNotFoundError):
        hub.store.get(key)
    assert query("SELECT content FROM intake.rejected_rows") == [(None,)]
    with pytest.raises(NotAllowed, match="deleted"):
        load(hub, file_id)


def test_one_bad_file_does_not_stop_the_others(hub, query, monkeypatch):
    folder = hub.inbox / "web"
    folder.mkdir(parents=True)
    (folder / "web_2026-12-01.json").write_bytes(web(DAY, 40))
    (folder / "web_2026-12-02.json").write_bytes(web(date(2026, 12, 2), 5))
    (folder / "web_2026-12-03.json.part").write_bytes(b"still being written")
    monkeypatch.setattr(intake, "MAX_FILE_BYTES", 5000)
    with pytest.raises(NotAllowed, match="web_2026-12-01.json is larger"):
        process_inbox(hub, "web")
    assert query("SELECT filename, status FROM intake.files") == [("web_2026-12-02.json", "loaded")]
    assert sorted(p.name for p in folder.iterdir()) == [
        "web_2026-12-01.json",
        "web_2026-12-03.json.part",
    ]


def test_the_whole_demo_week(hub, query):
    write_demo_files(hub.inbox, today=date(2026, 12, 8))
    outcome = {source: dict(process_inbox(hub, source)) for source in hub.contracts}
    assert outcome == {
        "web": {"loaded": 6, "duplicate": 1},
        "phone": {"loaded": 7, "rejected": 1},
        "reception": {"loaded": 6, "rejected": 1},
    }
    find_missing(hub, datetime(2026, 12, 8, 9, tzinfo=UTC))
    assert len(take_new_alerts(hub)) == 3
    assert query("SELECT count(*) FROM staging.current_orders") == [(361,)]
