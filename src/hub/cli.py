"""Command line: hub setup | demo | run | tables | review | decide | status | replay | purge"""

import argparse
import sys
import uuid

from . import operations
from .config import from_environment
from .customers import decide, open_questions
from .database import migrate
from .demo import write_demo_files
from .intake import NotAllowed, load, process_inbox
from .tables import TablesError, build_everything


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hub", description="Customer Data Hub")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="create the tables and the raw storage")
    commands.add_parser("demo", help="put a week of synthetic files in the inbox")
    commands.add_parser("run", help="process the inbox and look for missing files")
    commands.add_parser("tables", help="clean the loaded orders and build the report tables")
    commands.add_parser("review", help="show pairs that may be the same customer")
    answer = commands.add_parser("decide", help="answer one of the pairs from review")
    answer.add_argument("order_a")
    answer.add_argument("order_b")
    answer.add_argument("answer", choices=["same", "different"])
    answer.add_argument("--by", required=True, help="who decided")
    commands.add_parser("status", help="show all deliveries and open alerts")
    commands.add_parser("purge", help="delete originals older than the retention time")
    replay = commands.add_parser("replay", help="load a stored file again")
    replay.add_argument("file_id", type=uuid.UUID)
    replay.add_argument(
        "--accept-volume", action="store_true", help="the low number of rows is correct"
    )
    args = parser.parse_args(argv)
    hub = from_environment()

    match args.command:
        case "setup":
            hub.store.create_bucket()
            with hub.connect() as conn:
                print(f"Applied: {', '.join(migrate(conn)) or 'nothing new'}")
        case "demo":
            print(f"Wrote {write_demo_files(hub.inbox)} files to {hub.inbox}")
        case "run":
            for source in hub.contracts:
                outcome = process_inbox(hub, source)
                summary = ", ".join(f"{n} {status}" for status, n in sorted(outcome.items()))
                print(f"{source}: {summary or 'nothing new'}")
            operations.find_missing(hub)
            for alert in operations.take_new_alerts(hub):
                print(f"ALERT {alert}")
        case "tables":
            try:
                matched, warnings = build_everything(hub)
            except TablesError as error:
                print(f"Error: {error}", file=sys.stderr)
                return 1
            print("\n".join(["All tables built and tested", *warnings]))
            print(", ".join(f"{name}: {count}" for name, count in matched.items()))
        case "review":
            for a, details_a, b, details_b, probability, reason in open_questions(hub):
                print(f"{probability:.0%}  {reason}\n  {a}: {details_a}\n  {b}: {details_b}")
        case "decide":
            try:
                decide(hub, args.order_a, args.order_b, args.answer == "same", args.by)
            except NotAllowed as error:
                print(f"Error: {error}", file=sys.stderr)
                return 1
            print("Saved. It is used the next time the tables are built.")
        case "status":
            _print_status(*operations.overview(hub))
        case "purge":
            print(f"Deleted {operations.purge(hub)} originals")
        case "replay":
            try:
                print(load(hub, args.file_id, accept_volume=args.accept_volume))
            except NotAllowed as error:
                print(f"Error: {error}", file=sys.stderr)
                return 1
    return 0


def _print_status(files: list[tuple], alerts: list[tuple]) -> None:
    header = ("file id", "file", "status", "in", "ok", "bad", "dup", "reason")
    rows = [
        (str(file_id), filename, status, *("-" if n is None else str(n) for n in counts), reason)
        for file_id, _, filename, status, *counts, reason in files
    ]
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
    for row in [header, *rows]:
        cells = [text.ljust(width) for text, width in zip(row, widths, strict=True)]
        print("  ".join(cells).rstrip())
    print(f"\nOpen alerts: {len(alerts)}")
    for source, message in alerts:
        print(f"  {source}: {message}")


if __name__ == "__main__":
    sys.exit(main())
