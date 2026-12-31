"""Read-only stop guard: an unfinished write must be reconciled before shutdown."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def pending_requests(database):
    if not database.exists():
        return []
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        return [{"request_id": row[0], "status": row[1]} for row in db.execute(
            "SELECT id,status FROM requests WHERE status IN "
            "('queued','running','outcome_unknown','outcome_unknown_after_restart')")]


if __name__ == "__main__":
    database = Path(__file__).resolve().parents[1] / "output/events.sqlite3"
    print(json.dumps({"active": pending_requests(database)}))
