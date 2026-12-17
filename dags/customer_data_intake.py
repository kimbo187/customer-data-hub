"""Every 15 minutes: load new files, build the report tables, and report any problems."""

from datetime import datetime, timedelta

from airflow.sdk import dag, task

SOURCES = ["web", "phone", "reception"]
RETRY = {"retries": 3, "retry_delay": timedelta(seconds=30)}


@dag(
    schedule="*/15 * * * *",
    start_date=datetime(2026, 1, 1),
    catchup=False,
    max_active_runs=1,
    tags=["intake"],
    doc_md=__doc__,
)
def customer_data_intake():
    # A broken connection is worth retrying. Running a load again never loads a file twice.
    @task(map_index_template="{{ source }}", **RETRY)
    def load_source(source: str) -> dict[str, int]:
        from airflow.sdk import get_current_context

        from hub.config import from_environment
        from hub.intake import process_inbox

        get_current_context()["source"] = source
        return dict(process_inbox(from_environment(), source))

    # The tasks below use "all_done": one broken source must not stop the work for the others.
    @task(trigger_rule="all_done", **RETRY)
    def build_report_tables() -> list[str]:
        from hub.config import from_environment
        from hub.tables import build_tables

        warnings = build_tables(from_environment())
        for warning in warnings:
            print(f"WARNING {warning}")
        return warnings

    # No retries: the alerts are reported once, so a second try would look like a success.
    @task(trigger_rule="all_done", retries=0)
    def report_problems() -> None:
        from airflow.sdk.exceptions import AirflowException

        from hub.config import from_environment
        from hub.operations import find_missing, take_new_alerts

        hub = from_environment()
        find_missing(hub)
        if alerts := take_new_alerts(hub):
            raise AirflowException("New problems:\n" + "\n".join(alerts))

    @task(trigger_rule="all_done", **RETRY)
    def delete_old_originals() -> int:
        from hub.config import from_environment
        from hub.operations import purge

        return purge(from_environment())

    # Airflow judges a run by its last tasks. Those run even after a failed load, so without
    # this task a run where a source could not be loaded would be shown as a success.
    @task
    def all_sources_loaded() -> None:
        pass

    loaded = load_source.expand(source=SOURCES)
    loaded >> [
        build_report_tables(),
        report_problems(),
        delete_old_originals(),
        all_sources_loaded(),
    ]


customer_data_intake()
