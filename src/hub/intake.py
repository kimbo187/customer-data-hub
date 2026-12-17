"""Receive a file, keep the original, check it against its contract and load it to staging.

Receiving and loading are separate steps. If loading fails halfway, the original is already
safe and the load can be repeated. Both steps can be run again without doing the work twice.
"""

import hashlib
import statistics
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import Hub
from .contracts import TARGET_COLUMNS, Contract
from .privacy import normalize_personal_number
from .readers import ReadError, Row, Table, read

MAX_FILE_BYTES = 50 * 1024 * 1024
USUAL_DAYS = 7  # a normal day is the median of this many earlier files
USUAL_MIN_DAYS = 3  # with fewer files than this there is no "normal" to compare with


class NotAllowed(RuntimeError):
    """The requested action would put the data in the wrong state."""


@dataclass
class Checked:
    """The outcome of checking a file, before anything is written."""

    accepted: list[tuple[int, dict[str, str]]] = field(default_factory=list)
    rejected: list[tuple[int, list[str], dict[str, str]]] = field(default_factory=list)
    duplicates: int = 0
    people: dict[str, str] = field(default_factory=dict)  # token -> personal number

    @property
    def rows_in(self) -> int:
        return len(self.accepted) + len(self.rejected)


def receive(hub: Hub, source: str, path: Path, now: datetime | None = None) -> uuid.UUID | None:
    """Register a file and store the original. Returns its id, or None for a duplicate."""
    contract = hub.contracts[source]
    now = now or datetime.now(UTC)
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise NotAllowed(f"{path.name} is larger than {MAX_FILE_BYTES // 1024**2} MB")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()

    with hub.connect() as conn:
        _lock(conn, source)
        known = conn.execute(
            "SELECT file_id, status FROM intake.files"
            " WHERE source = %s AND sha256 = %s AND status <> 'duplicate'",
            [source, digest],
        ).fetchone()
        if known and known[1] == "received":
            return known[0]  # an earlier run stopped before loading it, so continue there

        file_id = uuid.uuid4()
        period = contract.period(path.name)
        record = {
            "file_id": file_id,
            "source": source,
            "filename": path.name,
            "period": period,
            "sha256": digest,
            "size_bytes": size,
            "received_at": now,
        }
        if known:
            _insert_file(
                conn,
                record
                | {
                    "status": "duplicate",
                    "reason": "the same content was received before",
                    "related_file_id": known[0],
                },
            )
            return None

        raw_key = f"{source}/{now:%Y/%m/%d}/{file_id}"
        hub.store.put(raw_key, hub.protector.encrypt(data))
        _insert_file(conn, record | {"status": "received", "raw_key": raw_key})
        return file_id


def load(
    hub: Hub, file_id: uuid.UUID, accept_volume: bool = False, now: datetime | None = None
) -> str:
    """Check a received file and load it. Returns the new status, 'loaded' or 'rejected'.

    Everything happens in one transaction: a file is loaded completely or not at all.
    """
    now = now or datetime.now(UTC)
    with hub.connect() as conn:
        source = _source(conn, file_id)
        _lock(conn, source)
        before = _file(conn, file_id)["status"]
        after = _load(conn, hub, hub.contracts[source], file_id, accept_volume, now)
        if before == "loaded" and after == "rejected":
            # Raising rolls everything back, so a failed replay never removes good data.
            reason = _file(conn, file_id)["reason"]
            raise NotAllowed(f"the file no longer passes and the loaded data is kept: {reason}")
        return after


def _load(
    conn: psycopg.Connection,
    hub: Hub,
    contract: Contract,
    file_id: uuid.UUID,
    accept_volume: bool,
    now: datetime,
) -> str:
    file = _file(conn, file_id)
    if file["status"] in ("superseded", "duplicate"):
        raise NotAllowed(f"a {file['status']} file cannot be loaded")
    if file["raw_deleted_at"]:
        raise NotAllowed("the original has been deleted, so the file cannot be loaded again")

    data = hub.protector.decrypt(hub.store.get(file["raw_key"]))
    if hashlib.sha256(data).hexdigest() != file["sha256"]:
        raise NotAllowed("the stored original does not match its fingerprint")

    # A file can be loaded again after a contract change, so clear the earlier result.
    conn.execute("DELETE FROM staging.orders WHERE file_id = %s", [file_id])
    conn.execute("DELETE FROM intake.rejected_rows WHERE file_id = %s", [file_id])

    period = contract.period(file["filename"])
    if period is None:
        return _reject(conn, file_id, contract, now, "unexpected file name")
    conn.execute("UPDATE intake.files SET period = %s WHERE file_id = %s", [period, file_id])
    if _newer_file_is_current(conn, file_id, contract.source, period):
        raise NotAllowed("a newer file for the same day is already loaded")

    try:
        table = read(data, contract)
    except ReadError as error:
        return _reject(conn, file_id, contract, now, str(error))
    missing = [c.source_name for c in contract.columns if c.source_name not in table.columns]
    # In JSON a key can be left out when it has no value, so only required ones must exist.
    if contract.format == "json":
        required = {c.source_name for c in contract.columns if c.required}
        missing = [name for name in missing if name in required]
    expected = {c.source_name for c in contract.columns}
    new_columns = [name for name in table.columns if name not in expected]
    if missing:
        reason = f"missing columns: {', '.join(missing)}"
        if new_columns:
            reason += f" (new columns: {', '.join(new_columns)})"
        return _reject(conn, file_id, contract, now, reason, new_columns=new_columns)

    checked = check_rows(table, contract, hub, period)
    _insert_rejected_rows(conn, file_id, checked)
    problem = _volume_problem(conn, contract, period, checked, accept_volume)
    if problem:
        return _reject(conn, file_id, contract, now, problem, checked, new_columns)

    _insert_people(conn, hub, checked)
    _insert_orders(conn, file_id, checked)
    conn.execute(
        "UPDATE intake.files SET status = 'superseded', related_file_id = %s"
        " WHERE source = %s AND period = %s AND status = 'loaded' AND file_id <> %s",
        [file_id, contract.source, period, file_id],
    )
    _finish(conn, file_id, contract, now, "loaded", None, checked, new_columns)
    conn.execute(
        "UPDATE intake.alerts SET resolved_at = %s"
        " WHERE source = %s AND resolved_at IS NULL AND (period = %s OR file_id = %s)",
        [now, contract.source, period, file_id],
    )
    return "loaded"


def check_rows(table: Table, contract: Contract, hub: Hub, period: date) -> Checked:
    """Split the rows into accepted and rejected ones, and tokenise personal numbers."""
    checked = Checked()
    seen: set[str] = set()
    for row in table.rows:
        reasons = [row.problem] if row.problem else _row_problems(row, contract, period)
        if reasons:
            checked.rejected.append((row.number, reasons, _without_secrets(row, contract)))
            continue
        target = {c.name: row.values.get(c.source_name, "") for c in contract.columns}
        if target["order_id"] in seen:
            checked.duplicates += 1
            content = _without_secrets(row, contract)
            checked.rejected.append((row.number, ["duplicate order_id"], content))
            continue
        seen.add(target["order_id"])
        if written := target.pop("personal_number", ""):
            number = normalize_personal_number(written, period)
            token = hub.protector.token(number)
            checked.people[token] = number
            target["customer_token"] = token
        checked.accepted.append((row.number, target))
    return checked


def _row_problems(row: Row, contract: Contract, period: date) -> list[str]:
    problems = (c.problem(row.values.get(c.source_name, ""), period) for c in contract.columns)
    return [problem for problem in problems if problem]


def _without_secrets(row: Row, contract: Contract) -> dict[str, str]:
    """Keep the agreed columns only, and hide the personal number."""
    content = {}
    for column in contract.columns:
        value = row.values.get(column.source_name, "")
        hidden = column.type == "personal_number" and value
        content[column.source_name] = "[hidden]" if hidden else value
    # When the field count is wrong the values may be shifted into the wrong columns,
    # so a personal number could be anywhere.
    return {"note": "content hidden, the fields are shifted"} if row.problem else content


def _volume_problem(
    conn: psycopg.Connection, contract: Contract, period: date, checked: Checked, accept: bool
) -> str | None:
    if checked.rows_in < max(contract.min_rows, 1):
        return f"too few rows: {checked.rows_in}"
    invalid = len(checked.rejected) - checked.duplicates
    if invalid / checked.rows_in > contract.max_rejected_share:
        reasons = Counter(reason for _, found, _ in checked.rejected for reason in found)
        common = reasons.most_common(1)[0][0]
        return f"{invalid} of {checked.rows_in} rows are invalid, most often '{common}'"
    if accept:
        return None
    earlier = conn.execute(
        "SELECT rows_in FROM intake.files WHERE source = %s AND status = 'loaded'"
        " AND period < %s ORDER BY period DESC LIMIT %s",
        [contract.source, period, USUAL_DAYS],
    ).fetchall()
    if len(earlier) < USUAL_MIN_DAYS:
        return None
    usual = statistics.median(rows for (rows,) in earlier)
    if checked.rows_in < usual * contract.min_share_of_usual:
        return f"only {checked.rows_in} rows, a normal day has about {usual:.0f}"
    return None


def _lock(conn: psycopg.Connection, source: str) -> None:
    """One file at a time per source. The lock is released when the transaction ends."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"hub.{source}"])


def _source(conn: psycopg.Connection, file_id: uuid.UUID) -> str:
    row = conn.execute("SELECT source FROM intake.files WHERE file_id = %s", [file_id]).fetchone()
    if row is None:
        raise NotAllowed(f"unknown file: {file_id}")
    return row[0]


def _file(conn: psycopg.Connection, file_id: uuid.UUID) -> dict:
    with conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute("SELECT * FROM intake.files WHERE file_id = %s", [file_id]).fetchone()


def _insert_file(conn: psycopg.Connection, record: dict) -> None:
    columns = ", ".join(record)
    values = ", ".join(f"%({name})s" for name in record)
    conn.execute(f"INSERT INTO intake.files ({columns}) VALUES ({values})", record)


def _newer_file_is_current(
    conn: psycopg.Connection, file_id: uuid.UUID, source: str, period: date
) -> bool:
    return conn.execute(
        "SELECT EXISTS (SELECT FROM intake.files AS current"
        " JOIN intake.files AS this ON this.file_id = %s"
        " WHERE current.source = %s AND current.period = %s AND current.status = 'loaded'"
        " AND current.file_id <> this.file_id AND current.received_at > this.received_at)",
        [file_id, source, period],
    ).fetchone()[0]


def _insert_orders(conn: psycopg.Connection, file_id: uuid.UUID, checked: Checked) -> None:
    columns = (*TARGET_COLUMNS, "customer_token")
    statement = f"COPY staging.orders (file_id, row_number, {', '.join(columns)}) FROM STDIN"
    with conn.cursor() as cursor, cursor.copy(statement) as copy:
        for number, target in checked.accepted:
            # Empty text becomes NULL, so "no value" looks the same from every source.
            copy.write_row((file_id, number, *(target.get(name) or None for name in columns)))


def _insert_rejected_rows(conn: psycopg.Connection, file_id: uuid.UUID, checked: Checked) -> None:
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO intake.rejected_rows VALUES (%s, %s, %s, %s)",
            [(file_id, number, why, Jsonb(content)) for number, why, content in checked.rejected],
        )


def _insert_people(conn: psycopg.Connection, hub: Hub, checked: Checked) -> None:
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO vault.personal_numbers VALUES (%s, %s) ON CONFLICT DO NOTHING",
            # Sorted, so two loads at the same time always lock rows in the same order.
            [(t, hub.protector.encrypt(n.encode())) for t, n in sorted(checked.people.items())],
        )


def _reject(
    conn: psycopg.Connection,
    file_id: uuid.UUID,
    contract: Contract,
    now: datetime,
    reason: str,
    checked: Checked | None = None,
    new_columns: list[str] | None = None,
) -> str:
    _finish(conn, file_id, contract, now, "rejected", reason, checked, new_columns or [])
    conn.execute(
        "INSERT INTO intake.alerts (kind, source, period, file_id, message, created_at)"
        " SELECT 'rejected_file', source, period, file_id, filename || ': ' || %s, %s"
        " FROM intake.files WHERE file_id = %s"
        " ON CONFLICT (file_id) WHERE kind = 'rejected_file' AND resolved_at IS NULL"
        " DO UPDATE SET message = excluded.message",
        [reason, now, file_id],
    )
    return "rejected"


def _finish(
    conn: psycopg.Connection,
    file_id: uuid.UUID,
    contract: Contract,
    now: datetime,
    status: str,
    reason: str | None,
    checked: Checked | None,
    new_columns: list[str],
) -> None:
    loaded = status == "loaded"
    conn.execute(
        "UPDATE intake.files SET status = %s, reason = %s, contract_version = %s,"
        " new_columns = %s, rows_in = %s, rows_accepted = %s, rows_rejected = %s,"
        " rows_duplicate = %s, loaded_at = %s WHERE file_id = %s",
        [
            status,
            reason,
            contract.version,
            new_columns,
            checked.rows_in if checked else None,
            # Nothing from a rejected file reaches staging, so nothing was accepted.
            (len(checked.accepted) if loaded else 0) if checked else None,
            len(checked.rejected) - checked.duplicates if checked else None,
            checked.duplicates if checked else None,
            now if loaded else None,
            file_id,
        ],
    )


def process_inbox(hub: Hub, source: str) -> Counter:
    """Receive and load every file waiting for one source, oldest first.

    A file that cannot be handled stays in the inbox and does not stop the others.
    """
    outcome: Counter = Counter()
    failures = []
    folder = hub.inbox / source
    if not folder.is_dir():
        return outcome
    # Senders write to a .part name and rename it when the file is complete.
    waiting = [
        p for p in folder.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.suffix != ".part"
    ]  # fmt: skip
    for path in sorted(waiting, key=lambda p: (p.stat().st_mtime, p.name)):
        try:
            file_id = receive(hub, source, path)
            outcome["duplicate" if file_id is None else load(hub, file_id)] += 1
        except NotAllowed as error:
            failures.append(f"{path.name}: {error}")
            continue
        path.unlink()  # the encrypted original is safe in raw storage
    if failures:
        raise NotAllowed("; ".join(failures))
    return outcome
