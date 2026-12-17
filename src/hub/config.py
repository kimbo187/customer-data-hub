"""Settings come from environment variables, so no secret is ever written in the code."""

import os
from dataclasses import dataclass
from pathlib import Path

import psycopg

from .contracts import Contract, load_contracts
from .privacy import Protector
from .storage import FolderStore, S3Store


@dataclass(frozen=True)
class Hub:
    """Everything the intake steps need."""

    database_url: str
    store: S3Store | FolderStore
    protector: Protector
    contracts: dict[str, Contract]
    inbox: Path
    retention_days: int = 30
    dbt_folder: Path = Path("dbt")
    dbt_command: str = "dbt"

    def connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database_url)


def from_environment() -> Hub:
    env = os.environ
    missing = [
        name
        for name in ("HUB_DATABASE_URL", "HUB_TOKEN_SECRET", "HUB_ENCRYPTION_SECRET")
        if not env.get(name)
    ]
    if missing:
        raise SystemExit(f"Missing environment variables: {', '.join(missing)}")
    if bucket := env.get("HUB_S3_BUCKET"):
        store = S3Store(bucket, env.get("HUB_S3_ENDPOINT"))
    else:
        store = FolderStore(env.get("HUB_RAW_FOLDER", "var/raw"))
    return Hub(
        database_url=env["HUB_DATABASE_URL"],
        store=store,
        protector=Protector(env["HUB_TOKEN_SECRET"], env["HUB_ENCRYPTION_SECRET"]),
        contracts=load_contracts(env.get("HUB_CONTRACTS", "contracts")),
        inbox=Path(env.get("HUB_INBOX", "var/inbox")),
        retention_days=int(env.get("HUB_RETENTION_DAYS", "30")),
        dbt_folder=Path(env.get("HUB_DBT_FOLDER", "dbt")),
        dbt_command=env.get("HUB_DBT_COMMAND", "dbt"),
    )
