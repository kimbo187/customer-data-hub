"""Run dbt, which cleans the staged orders and builds the tables for reports."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict

from .config import Hub
from .customers import match_customers


class TablesError(RuntimeError):
    """A model or a data test failed. The tables after it still have the last good version."""


SALES = ["--exclude", "tag:customers", "--indirect-selection", "buildable"]
CUSTOMERS = ["--select", "tag:customers"]


def build_everything(hub: Hub) -> tuple[dict[str, int], list[str]]:
    """Sales tables, matching and customer tables. A failed matching leaves the sales tables."""
    warnings = build_tables(hub, SALES)
    matched = match_customers(hub)
    return matched, warnings + build_tables(hub, CUSTOMERS)


def build_tables(hub: Hub, selection: list[str]) -> list[str]:
    """Build and test the selected models. Returns the warnings."""
    database = conninfo_to_dict(hub.database_url)
    with tempfile.TemporaryDirectory() as work:
        environment = os.environ | {
            "HUB_DBT_HOST": database.get("host", "localhost"),
            "HUB_DBT_PORT": str(database.get("port", 5432)),
            "HUB_DBT_USER": database["user"],
            "HUB_DBT_ENV_SECRET_PASSWORD": database.get("password", ""),
            "HUB_DBT_DATABASE": database["dbname"],
            "DBT_TARGET_PATH": f"{work}/target",
            "DBT_LOG_PATH": f"{work}/logs",
        }
        folder = str(hub.dbt_folder)
        done = subprocess.run(
            [hub.dbt_command, "--no-use-colors", "build", "--project-dir", folder,
             "--profiles-dir", folder, *selection],
            env=environment,
            capture_output=True,
            text=True,
        )  # fmt: skip
        results_file = Path(work, "target", "run_results.json")
        if not results_file.exists():
            raise TablesError(f"dbt could not start:\n{done.stdout[-3000:]}{done.stderr[-3000:]}")
        results = json.loads(results_file.read_text())["results"]

    def described(*statuses: str) -> list[str]:
        return [
            f"{result['unique_id'].split('.', 2)[-1]}: {result['message']}"
            for result in results
            if result["status"] in statuses
        ]

    if done.returncode != 0:
        raise TablesError("\n".join(described("error", "fail")) or done.stdout[-3000:])
    return described("warn")
