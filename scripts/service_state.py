"""Read-only stop guard: an unfinished write must be reconciled before shutdown."""
import json,sqlite3
from pathlib import Path
root=Path(__file__).resolve().parents[1]
database=root/'output/events.sqlite3'
active=[]
if database.exists():
    with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as db:
        active=[{'request_id':row[0],'status':row[1]} for row in db.execute(
            "SELECT id,status FROM requests WHERE status IN ('queued','running','outcome_unknown')")]
print(json.dumps({'active':active}))
