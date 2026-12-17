"""Runs where Airflow is installed, which in CI is inside the Docker image."""

from pathlib import Path

import pytest

pytest.importorskip("airflow")

ROOT = Path(__file__).parent.parent


def test_the_dag_covers_every_contract():
    import sys

    sys.path.insert(0, str(ROOT / "dags"))
    import customer_data_intake as module

    from hub.contracts import load_contracts

    assert set(module.SOURCES) == set(load_contracts(ROOT / "contracts"))
    dag = module.customer_data_intake()
    assert dag.task_ids and dag.max_active_runs == 1
