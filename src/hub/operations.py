"""Look after the intake: notice what is missing, report it once, and delete old originals."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from .config import Hub

STOCKHOLM = ZoneInfo("Europe/Stockholm")
LOOKBACK_DAYS = 7


def find_missing(hub: Hub, now: datetime | None = None) -> int:
    """Open an alert for every sales day whose file has not arrived in time."""
    now = now or datetime.now(UTC)
    today = now.astimezone(STOCKHOLM).date()
    opened = 0
    with hub.connect() as conn:
        for contract in hub.contracts.values():
            first = conn.execute(
                "SELECT min(period) FROM intake.files WHERE source = %s", [contract.source]
            ).fetchone()[0]
            if first is None:
                continue  # this source has not started sending yet
            arrived = {
                period
                for (period,) in conn.execute(
                    # A rejected file did arrive, and has an alert of its own.
                    "SELECT DISTINCT period FROM intake.files"
                    " WHERE source = %s AND status IN ('received', 'loaded', 'rejected')",
                    [contract.source],
                )
            }
            for days_ago in range(1, LOOKBACK_DAYS + 1):
                period = today - timedelta(days=days_ago)
                deadline = datetime.combine(
                    period + timedelta(days=1), contract.due_by, tzinfo=STOCKHOLM
                )
                if period < first or period in arrived or now < deadline:
                    continue
                opened += conn.execute(
                    "INSERT INTO intake.alerts (kind, source, period, message, created_at)"
                    " VALUES ('missing_file', %s, %s, %s, %s)"
                    " ON CONFLICT (source, period)"
                    " WHERE kind = 'missing_file' AND resolved_at IS NULL DO NOTHING",
                    [
                        contract.source,
                        period,
                        f"no file for {period}, expected by {deadline:%Y-%m-%d %H:%M}",
                        now,
                    ],
                ).rowcount
    return opened


def take_new_alerts(hub: Hub) -> list[str]:
    """Return open alerts that nobody has been told about yet, and mark them as told."""
    with hub.connect() as conn:
        rows = conn.execute(
            "UPDATE intake.alerts SET notified_at = now()"
            " WHERE notified_at IS NULL AND resolved_at IS NULL"
            " RETURNING alert_id, source, message"
        ).fetchall()
    return [f"{source}: {message}" for _, source, message in sorted(rows)]


def purge(hub: Hub, now: datetime | None = None) -> int:
    """Delete originals and the content of rejected rows when the retention time has passed."""
    now = now or datetime.now(UTC)
    with hub.connect() as conn:
        old = conn.execute(
            "SELECT file_id, raw_key FROM intake.files"
            " WHERE raw_key IS NOT NULL AND raw_deleted_at IS NULL AND received_at < %s"
            " FOR UPDATE",
            [now - timedelta(days=hub.retention_days)],
        ).fetchall()
        for file_id, raw_key in old:
            hub.store.delete(raw_key)
            conn.execute(
                "UPDATE intake.rejected_rows SET content = NULL WHERE file_id = %s", [file_id]
            )
            conn.execute(
                "UPDATE intake.files SET raw_deleted_at = %s WHERE file_id = %s", [now, file_id]
            )
    return len(old)


def overview(hub: Hub) -> tuple[list[tuple], list[tuple]]:
    """All deliveries and all open alerts, for the command line."""
    with hub.connect() as conn:
        files = conn.execute(
            "SELECT file_id, source, filename, status, rows_in, rows_accepted, rows_rejected,"
            " rows_duplicate, coalesce(reason, '') FROM intake.files"
            " ORDER BY source, period NULLS LAST, received_at"
        ).fetchall()
        alerts = conn.execute(
            "SELECT source, message FROM intake.alerts WHERE resolved_at IS NULL ORDER BY alert_id"
        ).fetchall()
    return files, alerts
