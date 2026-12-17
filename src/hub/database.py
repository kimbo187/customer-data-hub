"""Apply the numbered SQL files once each, in order."""

from importlib import resources

import psycopg


def migrate(conn: psycopg.Connection) -> list[str]:
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('hub.migrate'))")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS public.hub_migrations ("
            "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {name for (name,) in conn.execute("SELECT name FROM public.hub_migrations")}
        folder = resources.files("hub") / "sql"
        files = sorted(folder.glob("*.sql"), key=lambda file: file.name)
        applied = []
        for file in files:
            if file.name not in done:
                conn.execute(file.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO public.hub_migrations (name) VALUES (%s)", [file.name])
                applied.append(file.name)
    return applied
