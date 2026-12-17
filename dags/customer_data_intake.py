"""Every 15 minutes: load new files per source, then report problems and delete old originals."""

from datetime import datetime, timedelta

from airflow.sdk import dag, task

SOURCES = ["web", "phone", "reception"]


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
    @task(retries=3, retry_delay=timedelta(seconds=30), map_index_template="{{ source }}")
    def load_source(source: str) -> dict[str, int]:
        from airflow.sdk import get_current_context

        from hub.config import from_environment
        from hub.intake import process_inbox

        get_current_context()["source"] = source
        return dict(process_inbox(from_environment(), source))

    # Runs even if one source failed, because the others still need to be checked.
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

    @task(trigger_rule="all_done", retries=3, retry_delay=timedelta(seconds=30))
    def delete_old_originals() -> int:
        from hub.config import from_environment
        from hub.operations import purge

        return purge(from_environment())

    loaded = load_source.expand(source=SOURCES)
    loaded >> [report_problems(), delete_old_originals()]


customer_data_intake()
