"""Read JSON, Excel and CSV into rows of text.

Nothing is converted here. Guessing types while reading is how a phone number loses its
leading zero, so every value stays text until the cleaning step.
"""

import csv
import io
import json
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .contracts import Contract


class ReadError(ValueError):
    """The file cannot be read at all."""


@dataclass
class Row:
    number: int  # the line or row a person sees when opening the file
    values: dict[str, str]
    problem: str | None = None


@dataclass
class Table:
    columns: list[str]
    rows: list[Row] = field(default_factory=list)


def read(data: bytes, contract: Contract) -> Table:
    if not data.strip():
        raise ReadError("the file is empty")
    reader = {"json": _read_json, "xlsx": _read_xlsx, "csv": _read_csv}[contract.format]
    return reader(data, contract)


def _read_json(data: bytes, contract: Contract) -> Table:
    try:
        # Numbers are kept exactly as they were written.
        content = json.loads(data, parse_float=str, parse_int=str)
    except ValueError as error:
        raise ReadError("not valid JSON, the file may be cut off") from error
    key = contract.options.get("records")
    records = content.get(key) if key and isinstance(content, dict) else content
    if not isinstance(records, list):
        raise ReadError(f"expected a list of records in '{key}'")
    if not records:
        return Table(columns=[column.source_name for column in contract.columns])

    table = Table(columns=[])
    for number, record in enumerate(records, start=1):
        if isinstance(record, dict):
            values = dict(_flatten(record))
            table.rows.append(Row(number, values))
            table.columns.extend(name for name in values if name not in table.columns)
        else:
            table.rows.append(Row(number, {}, problem="not a record"))
    return table


def _flatten(record: dict, prefix: str = "") -> Iterable[tuple[str, str]]:
    for key, value in record.items():
        if isinstance(value, dict):
            yield from _flatten(value, f"{prefix}{key}.")
        else:
            yield f"{prefix}{key}", _text(value)


def _read_xlsx(data: bytes, contract: Contract) -> Table:
    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        raw_rows = list(book.worksheets[0].iter_rows(values_only=True))
    except (zipfile.BadZipFile, InvalidFileException, KeyError, ValueError, EOFError) as error:
        raise ReadError("not a readable Excel file, it may be cut off") from error
    header_row = contract.options.get("header_row", 1)
    if len(raw_rows) < header_row:
        raise ReadError(f"no header found on row {header_row}")
    columns = [_text(value) for value in raw_rows[header_row - 1]]
    table = Table(columns=_checked_header(columns))
    for number, raw in enumerate(raw_rows[header_row:], start=header_row + 1):
        values = [_text(value) for value in raw]
        if any(values):
            named = zip(columns, values, strict=False)
            table.rows.append(Row(number, {name: value for name, value in named if name}))
    return table


def _read_csv(data: bytes, contract: Contract) -> Table:
    try:
        text = data.decode(contract.options.get("encoding", "utf-8-sig"))
        lines = csv.reader(
            io.StringIO(text, newline=""),
            delimiter=contract.options.get("delimiter", ","),
            strict=True,
        )
        columns = [name.strip() for name in next(lines, [])]
        table = Table(columns=_checked_header(columns))
        for values in lines:
            if not any(value.strip() for value in values):
                continue
            row = Row(lines.line_num, dict(zip(columns, map(_text, values), strict=False)))
            if len(values) != len(columns):
                row.problem = f"expected {len(columns)} fields, found {len(values)}"
            table.rows.append(row)
    except UnicodeDecodeError as error:
        raise ReadError("the text encoding is not the agreed one") from error
    except csv.Error as error:
        raise ReadError("not a readable CSV file, it may be cut off") from error
    return table


def _checked_header(columns: list[str]) -> list[str]:
    names = [name for name in columns if name]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ReadError(f"column names used twice: {', '.join(repeated)}")
    return names


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat() if value.time().isoformat() != "00:00:00" else f"{value:%Y-%m-%d}"
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))  # Excel stores 46701740605 as 46701740605.0
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()
