import os
from datetime import date
from pathlib import Path

import psycopg
import pytest

from hub.config import Hub
from hub.contracts import load_contracts
from hub.database import migrate
from hub.demo import _orders, phone_file, reception_file, web_file
from hub.privacy import Protector
from hub.storage import FolderStore

DATABASE = os.environ.get("HUB_TEST_DATABASE_URL", "postgresql://postgres@localhost/hub_test")
CONTRACTS = Path(__file__).parent.parent / "contracts"
DBT = CONTRACTS.parent / "dbt"
PROTECTOR = Protector("t" * 32, "e" * 32)


@pytest.fixture
def hub(tmp_path) -> Hub:
    """A hub with an empty database. The database name must end in _test, as it is wiped."""
    with psycopg.connect(DATABASE) as conn:
        assert conn.info.dbname.endswith("_test")
        conn.execute(
            "DROP SCHEMA IF EXISTS intake, staging, vault, matching, restricted, analytics CASCADE"
        )
        conn.execute("DROP TABLE IF EXISTS public.hub_migrations")
        migrate(conn)
    return Hub(
        database_url=DATABASE,
        store=FolderStore(tmp_path / "raw"),
        protector=PROTECTOR,
        contracts=load_contracts(CONTRACTS),
        inbox=tmp_path / "inbox",
        dbt_folder=DBT,
        dbt_command=os.environ.get("HUB_DBT_COMMAND", "dbt"),
    )


@pytest.fixture
def query(hub):
    def run(sql, *params):
        with hub.connect() as conn:
            return conn.execute(sql, params).fetchall()

    return run


@pytest.fixture
def send(hub, tmp_path):
    """Write a file and receive it, without loading it."""
    from hub.intake import receive

    def run(source, name, data, now=None):
        path = tmp_path / name
        path.write_bytes(data)
        return receive(hub, source, path, now=now)

    return run


def web(day: date, rows: int = 10) -> bytes:
    return web_file(_orders("web", day, rows))


def phone(day: date, rows: int = 10, header: str = "Mobil") -> bytes:
    return phone_file(_orders("phone", day, rows), day, header)


def reception(day: date, rows: int = 10) -> bytes:
    return reception_file(_orders("reception", day, rows))
