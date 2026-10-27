"""Durable request receipts. Playback never re-executes a Corel operation."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
import threading
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


class Journal:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, digest TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL, result TEXT, updated TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS confirmations (sequence INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL UNIQUE)")
            db.execute("INSERT OR IGNORE INTO confirmations(request_id) SELECT id FROM requests WHERE status='committed' ORDER BY updated,id")
            db.execute("CREATE TABLE IF NOT EXISTS checkpoints (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, receipt TEXT NOT NULL, created TEXT NOT NULL)")
            db.execute("UPDATE requests SET status='outcome_unknown_after_restart' WHERE status IN ('queued','running','outcome_unknown')")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def claim(self, request_id, body):
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 180:
            raise ValueError("request_id must be a stable nonempty string of at most 180 characters")
        raw = canonical(body)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if row:
                if row["digest"] != digest:
                    raise ValueError("REQUEST_ID_REUSED: the same request_id has a different payload")
                return self._decode(row), False
            db.execute("INSERT INTO requests VALUES (?,?,?,?,?,?)",
                       (request_id, digest, raw, "queued", None, datetime.now(timezone.utc).isoformat()))
        return self.get(request_id), True

    @staticmethod
    def _decode(row):
        result = dict(row)
        result["body"] = json.loads(result["body"])
        result["result"] = json.loads(result["result"]) if result["result"] else None
        return result

    def get(self, request_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown request_id: {request_id}")
        return self._decode(row)

    def set(self, request_id, status, result=None):
        with self.connect() as db:
            db.execute("UPDATE requests SET status=?,result=?,updated=? WHERE id=?",
                       (status, canonical(result) if result is not None else None,
                        datetime.now(timezone.utc).isoformat(), request_id))
            if status == 'committed':
                db.execute('INSERT OR IGNORE INTO confirmations(request_id) VALUES (?)', (request_id,))

    def pending(self, request_id):
        with self.connect() as db:
            db.execute("UPDATE requests SET status='outcome_unknown',updated=? WHERE id=? AND status IN ('queued','running')",
                       (datetime.now(timezone.utc).isoformat(), request_id))

    def committed(self, session_id):
        with self.connect() as db:
            rows = db.execute("SELECT requests.*,confirmations.sequence FROM requests JOIN confirmations ON requests.id=confirmations.request_id WHERE status='committed' ORDER BY confirmations.sequence").fetchall()
        return [self._decode(row) for row in rows if json.loads(row["body"])["session_id"] == session_id]

    def history(self, session_id=None, limit=30):
        if not 1 <= limit <= 500:
            raise ValueError('History limit must be between 1 and 500')
        with self.connect() as db:
            rows = db.execute('SELECT requests.*,confirmations.sequence FROM requests LEFT JOIN confirmations ON requests.id=confirmations.request_id ORDER BY requests.rowid DESC').fetchall()
        selected = [self._decode(row) for row in rows
                    if session_id is None or json.loads(row['body']).get('session_id') == session_id]
        return selected[:limit]

    def add_checkpoint(self, session_id, receipt):
        if not receipt.get('native_reopen_verified') or not receipt.get('association_preserved'):
            raise ValueError('Only verified native checkpoints can be registered')
        if not receipt.get('content_fingerprint') or not receipt.get('source_path'):
            raise ValueError('Checkpoint requires its source and native content fingerprint')
        checkpoint_id = 'checkpoint_' + uuid.uuid4().hex
        with self.connect() as db:
            db.execute('INSERT INTO checkpoints VALUES (?,?,?,?)',
                       (checkpoint_id, session_id, canonical(receipt), datetime.now(timezone.utc).isoformat()))
        return self.checkpoint(checkpoint_id, session_id)

    def recorded_sessions(self):
        """Index persisted recordings without implicitly rebinding native documents."""
        with self.connect() as db:
            rows = db.execute("SELECT requests.id,body,json_extract(result,'$.session') AS session FROM requests JOIN confirmations ON requests.id=confirmations.request_id WHERE status='committed' AND json_extract(result,'$.preview') IS NOT NULL ORDER BY confirmations.sequence").fetchall()
            checkpoints = db.execute('SELECT session_id,receipt FROM checkpoints ORDER BY created').fetchall()
        sessions = {}
        for row in rows:
            body, metadata = json.loads(row['body']), json.loads(row['session'] or '{}')
            sid = body['session_id']
            previous = sessions.pop(sid, {})
            sessions[sid] = {'session_id': sid, 'document_name': metadata.get('document_name', sid),
                             'frames': previous.get('frames', 0) + 1}
        for row in checkpoints:
            if row['session_id'] in sessions:
                source = json.loads(row['receipt']).get('source_path')
                if source:
                    sessions[row['session_id']]['document_name'] = Path(source).name
        return list(reversed(list(sessions.values())))

    def checkpoint(self, checkpoint_id, session_id, source_path=None):
        with self.connect() as db:
            row = db.execute('SELECT * FROM checkpoints WHERE id=?', (checkpoint_id,)).fetchone()
        if row is None:
            raise KeyError('Unknown checkpoint')
        receipt = json.loads(row['receipt'])
        same_source = bool(source_path and receipt.get('source_path') and
            os.path.normcase(os.path.abspath(source_path)) == os.path.normcase(os.path.abspath(receipt['source_path'])))
        if row['session_id'] != session_id and not same_source:
            raise ValueError('Checkpoint belongs to a different document session')
        return {'checkpoint_id': row['id'], 'session_id': row['session_id'],
                'created': row['created'], 'receipt': receipt}

    def checkpoints(self, session_id, source_path=None):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM checkpoints ORDER BY created DESC').fetchall()
        selected = []
        for row in rows:
            try:
                selected.append(self.checkpoint(row['id'], session_id, source_path))
            except ValueError:
                continue
        return selected

    def attach_preview(self, request_id, fingerprint, preview):
        row = self.get(request_id)
        if 'operations' not in row['body']:
            raise ValueError('Only native drawing batches can own process snapshots')
        if row["status"] != "committed" or row["result"]["verification"]["after"] != fingerprint:
            raise RuntimeError("Preview does not match this committed request's readback")
        result = row["result"]
        result["preview"] = preview
        self.set(request_id, "committed", result)


_journal = None
_journal_lock = threading.Lock()


def get_journal():
    global _journal
    with _journal_lock:
        if _journal is None:
            default = Path(__file__).resolve().parents[2] / "output" / "events.sqlite3"
            _journal = Journal(os.environ.get("COREL_JOURNAL", str(default)))
    return _journal
