"""Data contracts: what each source has promised to send, written in YAML."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from .privacy import normalize_personal_number

# The columns of staging.orders that a contract can fill.
TARGET_COLUMNS = (
    "order_id", "sold_on", "status", "membership", "price", "first_name", "last_name",
    "full_name", "email", "phone", "postal_code", "seller",
)  # fmt: skip
TYPES = {"text", "date", "decimal", "choice", "email", "phone", "personal_number"}
FORMATS = {"json", "xlsx", "csv"}


class ContractError(ValueError):
    """The contract file itself is wrong."""


@dataclass(frozen=True)
class Column:
    name: str
    source_name: str
    type: str
    required: bool = False
    format: str | None = None
    choices: tuple[str, ...] = ()
    decimal_comma: bool = False

    def problem(self, value: str, today: date) -> str | None:
        """Explain what is wrong with a value, without repeating the value itself."""
        if value == "":
            return f"{self.source_name}: missing" if self.required else None
        return None if self._is_valid(value, today) else f"{self.source_name}: invalid {self.type}"

    def _is_valid(self, value: str, today: date) -> bool:
        match self.type:
            case "date":
                try:
                    datetime.strptime(value, self.format)
                except ValueError:
                    return False
                return True
            case "decimal":
                try:
                    number = Decimal(value.replace(",", ".") if self.decimal_comma else value)
                except InvalidOperation:
                    return False
                return number.is_finite() and number >= 0
            case "choice":
                return value in self.choices
            case "email":
                return re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value) is not None
            case "phone":
                digits = re.sub(r"[\s()+-]", "", value)
                return digits.isdecimal() and 7 <= len(digits) <= 15
            case "personal_number":
                return normalize_personal_number(value, today) is not None
        return True


@dataclass(frozen=True)
class Contract:
    source: str
    version: int
    pattern: re.Pattern
    format: str
    due_by: time
    min_rows: int
    min_share_of_usual: float
    max_rejected_share: float
    columns: tuple[Column, ...]
    options: dict = field(default_factory=dict)

    def period(self, filename: str) -> date | None:
        """The sales day a file covers, taken from its name."""
        match = self.pattern.fullmatch(filename)
        if not match:
            return None
        try:
            return date.fromisoformat(match["period"])
        except ValueError:
            return None


def parse_contract(text: str) -> Contract:
    raw = yaml.safe_load(text)
    try:
        file = dict(raw["file"])
        columns = tuple(_parse_column(name, spec) for name, spec in raw["columns"].items())
        contract = Contract(
            source=raw["source"],
            version=raw["version"],
            pattern=re.compile(file.pop("pattern")),
            format=file.pop("format"),
            due_by=time.fromisoformat(raw["delivery"]["due_by"]),
            min_rows=raw["volume"]["min_rows"],
            min_share_of_usual=raw["volume"]["min_share_of_usual"],
            max_rejected_share=raw["volume"]["max_rejected_share"],
            columns=columns,
            options=file,
        )
    except (KeyError, TypeError) as error:
        raise ContractError(f"missing or malformed field: {error}") from error
    if not re.fullmatch(r"[a-z][a-z0-9_]*", contract.source):
        raise ContractError("source must be a short lowercase name")
    if contract.format not in FORMATS:
        raise ContractError(f"unknown file format: {contract.format}")
    if "period" not in contract.pattern.groupindex:
        raise ContractError("the file name pattern needs a (?P<period>...) group")
    if not any(column.name == "order_id" and column.required for column in columns):
        raise ContractError("order_id must be a required column")
    return contract


def _parse_column(name: str, spec: dict) -> Column:
    column = Column(
        name=name,
        source_name=spec["from"],
        type=spec["type"],
        required=spec.get("required", False),
        format=spec.get("format"),
        choices=tuple(spec.get("choices", ())),
        decimal_comma=spec.get("decimal_comma", False),
    )
    if name != "personal_number" and name not in TARGET_COLUMNS:
        raise ContractError(f"unknown target column: {name}")
    if column.type not in TYPES:
        raise ContractError(f"{name}: unknown type {column.type}")
    # A personal number mapped to an ordinary column would end up readable in staging.
    if (name == "personal_number") != (column.type == "personal_number"):
        raise ContractError("personal_number must be both the column name and the type")
    if column.type == "date" and not column.format:
        raise ContractError(f"{name}: a date needs a format")
    if column.type == "choice" and not column.choices:
        raise ContractError(f"{name}: a choice needs choices")
    return column


def load_contracts(folder: str | Path) -> dict[str, Contract]:
    contracts = {}
    for path in sorted(Path(folder).glob("*.yml")):
        try:
            contract = parse_contract(path.read_text(encoding="utf-8"))
        except ContractError as error:
            raise ContractError(f"{path.name}: {error}") from error
        if contract.source in contracts:
            raise ContractError(f"{path.name}: source {contract.source} is defined twice")
        contracts[contract.source] = contract
    if not contracts:
        raise ContractError(f"no contracts found in {folder}")
    return contracts
