"""Durable request receipts. Playback never re-executes a Corel operation."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
import weakref
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing, contextmanager


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _process_creation(pid):
    if os.name == "nt":
        import win32api
        import win32event
        import win32process
        # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        handle = win32api.OpenProcess(0x101000, False, pid)
        try:
            if win32event.WaitForSingleObject(handle, 0) != win32event.WAIT_TIMEOUT:
                return None
            return win32process.GetProcessTimes(handle)["CreationTime"].isoformat()
        finally:
            handle.Close()
    os.kill(pid, 0)
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        fields = stat.read_bytes().rsplit(b")", 1)[1].split()
        return None if fields[0] == b"Z" else fields[19].decode("ascii")
    return str(pid)


def is_process_alive(pid, created_at):
    try:
        current = _process_creation(pid)
    except Exception as exc:
        # Access denied is not proof of death.
        return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == 5
    return current is not None and (not created_at or current == str(created_at))


_leases = {}
_lease_lock = threading.Lock()


def _lock_byte(handle):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


class _HistoryReader:
    """A connection's data_version is comparable only to its own earlier values."""

    def __init__(self, database):
        self.db = sqlite3.connect(database, uri=True, timeout=15, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.close = weakref.finalize(self, self.db.close)
        self.version = None


class Journal:
    def __init__(self, path, *, read_only=False, recover_stale=True):
        self.path = Path(path).resolve()
        self.read_only = read_only
        self.owner_instance_id = uuid.uuid4().hex
        self.owner_pid = os.getpid()
        self.owner_created_at = None if read_only else _process_creation(self.owner_pid)
        self._history_lock = threading.Lock()
        self._history_cache = OrderedDict()
        self._local = threading.local()
        self._readers = weakref.WeakSet()
        self._memory = str(path) == ":memory:"
        self._read_uri = (f"file:{self.owner_instance_id}?mode=memory&cache=shared"
                          if self._memory else self.path.as_uri() + "?mode=ro")
        self._anchor = _HistoryReader(self._read_uri) if self._memory else None
        if read_only:
            return
        if not self._memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect(immediate=True, initialize=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, digest TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL, result TEXT, updated TEXT NOT NULL)")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(requests)")}
            for key, kind in (("owner_instance_id", "TEXT"), ("owner_pid", "INTEGER"),
                              ("owner_created_at", "TEXT"), ("session_id", "TEXT")):
                if key not in columns:
                    db.execute(f"ALTER TABLE requests ADD COLUMN {key} {kind}")
            if "session_id" not in columns:
                db.execute("UPDATE requests SET session_id=json_extract(body,'$.session_id') WHERE json_valid(body)")
            # The implicit rowid suffix here gives history its native order.
            # An intervening 'updated' column cannot satisfy ORDER BY rowid.
            db.execute("CREATE INDEX IF NOT EXISTS requests_session ON requests(session_id)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_requests_session_rowid ON requests(session_id, updated)")
            db.execute("CREATE TABLE IF NOT EXISTS confirmations (sequence INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL UNIQUE)")
            db.execute("INSERT OR IGNORE INTO confirmations(request_id) SELECT id FROM requests WHERE status='committed' ORDER BY updated,id")
            db.execute("CREATE TABLE IF NOT EXISTS checkpoints (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, receipt TEXT NOT NULL, created TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_checkpoints_session_created ON checkpoints(session_id, created DESC)")
            if recover_stale:
                self._recover_stale(db)

    def _lease_path(self, owner):
        return self.path.with_name(f".{self.path.name}.{owner}.lock")

    @contextmanager
    def live_writer(self):
        """One OS lock per writer, shared by overlapping calls and their STA callbacks."""
        if self.read_only:
            raise PermissionError("Read-only journal")
        if self._memory:
            # The private in-memory URI has no external recovery writer.
            yield self
            return
        owner = self.owner_instance_id
        path = self._lease_path(owner)
        with _lease_lock:
            if owner not in _leases:
                handle = path.open("a+b")
                try:
                    if not handle.tell():
                        handle.write(b"\0")
                        handle.flush()
                    _lock_byte(handle)
                except BaseException:
                    handle.close()
                    raise
                _leases[owner] = [handle, 0]
            _leases[owner][1] += 1
        try:
            yield self
        finally:
            with _lease_lock:
                _leases[owner][1] -= 1
                if not _leases[owner][1]:
                    _leases.pop(owner)[0].close()  # closing releases the OS lock
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass  # another process may be checking the now-unlocked file

    def active_request(self, request_id):
        return self.live_writer()

    def _leased(self, owner):
        if not owner or len(owner) != 32 or not all(c in "0123456789abcdef" for c in owner):
            return False
        with _lease_lock:
            if owner in _leases:
                return True
            try:
                with self._lease_path(owner).open("r+b") as handle:
                    _lock_byte(handle)
            except FileNotFoundError:
                return False
            except OSError:
                return True
            return False

    def _recover_stale(self, db):
        rows = db.execute("SELECT id,owner_instance_id,owner_pid,owner_created_at FROM requests "
                          "WHERE status IN ('queued','running','outcome_unknown')").fetchall()
        for row in rows:
            pid = row["owner_pid"]
            if self._leased(row["owner_instance_id"]) or (
                    pid and pid != os.getpid() and is_process_alive(pid, row["owner_created_at"])):
                continue
            db.execute("UPDATE requests SET status='outcome_unknown_after_restart' WHERE id=?", (row["id"],))

    @contextmanager
    def connect(self, *, immediate=False, initialize=False):
        if self.read_only and immediate:
            raise PermissionError("Read-only journal")
        uri = self.read_only or self._memory
        db = sqlite3.connect(self._read_uri if uri else self.path, uri=uri,
                             timeout=0.25 if immediate else 15)
        db.row_factory = sqlite3.Row
        try:
            if not self.read_only and not self._memory:
                try:
                    if initialize:
                        db.execute("PRAGMA journal_mode=WAL").fetchone()
                    # Unlike journal_mode, synchronous is connection-local.
                    db.execute("PRAGMA synchronous=NORMAL")
                except sqlite3.OperationalError:
                    pass  # Some filesystems cannot use WAL. Keep SQLite's defaults.
            with db:
                if immediate:
                    deadline = time.monotonic() + 15
                    while True:
                        try:
                            db.execute("BEGIN IMMEDIATE")
                            break
                        except sqlite3.OperationalError as exc:
                            if exc.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or time.monotonic() >= deadline:
                                raise
                            time.sleep(0.01)
                    db.execute("PRAGMA busy_timeout=15000")
                yield db
        finally:
            db.close()

    def claim(self, request_id, body):
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 180:
            raise ValueError("request_id must be a stable nonempty string of at most 180 characters")
        raw = canonical(body)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        with self.connect(immediate=True) as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if row:
                if row["digest"] != digest:
                    raise ValueError("REQUEST_ID_REUSED: the same request_id has a different payload")
                return self._decode(row), False
            db.execute("INSERT INTO requests (id,digest,body,status,updated,session_id,"
                       "owner_instance_id,owner_pid,owner_created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                       (request_id, digest, raw, "queued", datetime.now(timezone.utc).isoformat(),
                        body.get("session_id"), self.owner_instance_id, self.owner_pid, self.owner_created_at))
            return self._decode(db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()), True

    @staticmethod
    def _decode(row):
        result = dict(row)
        body = json.loads(result["body"])
        payload = json.loads(result["result"]) if result["result"] is not None else None
        if not isinstance(body, dict) or not isinstance(body.get("operations", []), list):
            raise ValueError("Invalid request body")
        if result["result"] is not None and not isinstance(payload, dict):
            raise ValueError("Invalid receipt shape")
        return dict(result, body=body, result=payload)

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

    def pending(self, request_id, *, recovery=None):
        # Do not overwrite a confirmation if the original commit reached disk
        # before its caller observed a persistence error.
        with self.connect() as db:
            db.execute("UPDATE requests SET status='outcome_unknown',updated=?,result=COALESCE(?,result) "
                       "WHERE id=? AND status IN ('queued','running','outcome_unknown')",
                       (datetime.now(timezone.utc).isoformat(),
                        canonical(recovery) if recovery is not None else None, request_id))

    def committed(self, session_id):
        with self.connect() as db:
            rows = self._rows(db, session_id, committed=True)
        return [self._decode(row) for row in rows]

    def _rows(self, db, session_id, *, committed=False, limit=None):
        # Old databases must remain inspectable without migrating them.
        has_sequence = not self.read_only or db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='confirmations'").fetchone()
        if has_sequence:
            sql = ("SELECT requests.*, confirmations.sequence FROM requests "
                   "LEFT JOIN confirmations ON requests.id=confirmations.request_id")
        else:
            sql = "SELECT requests.*, NULL AS sequence FROM requests"
        filters, args = [], []
        if committed:
            filters.append("status='committed'")
        if session_id is not None:
            field = "session_id"
            if self.read_only and not any(r["name"] == field for r in db.execute("PRAGMA table_info(requests)")):
                field = "CASE WHEN json_valid(body) THEN json_extract(body,'$.session_id') END"
            filters.append(field + "=?")
            args.append(session_id)
        if filters:
            sql += " WHERE " + " AND ".join(filters)
        sql += " ORDER BY sequence, updated, id" if committed else " ORDER BY requests.rowid DESC"
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        return db.execute(sql, args).fetchall()

    def _history_row(self, row):
        try:
            return self._decode(row)
        except (ValueError, TypeError, RecursionError):
            return dict(row, body={}, result={"error": "Corrupt journal receipt"}, corrupt=True, replayable=False)

    def history(self, session_id=None, limit=30):
        if not 1 <= limit <= 500:
            raise ValueError('History limit must be between 1 and 500')
        key = (session_id, limit)
        with self._history_lock:
            reader = getattr(self._local, "reader", None)
            if reader is None:
                reader = self._local.reader = _HistoryReader(self._read_uri)
                self._readers.add(reader)
            # Even our own writes use separate connections. A first observation
            # cannot vouch for another thread's cache, so it also forces a miss.
            version = reader.db.execute("PRAGMA data_version").fetchone()[0]
            if reader.version != version:
                self._history_cache.clear()
                reader.version = version
            cached = self._history_cache.get(key)
            if cached is None:
                rows = [self._history_row(row) for row in self._rows(reader.db, session_id, limit=limit)]
                # SQLite scalar fields are immutable. Pack just the two JSON
                # columns so hits need one parse instead of up to 2 * limit.
                fields = [value for row in rows for value in (row["body"], row["result"])]
                self._history_cache[key] = (
                    tuple(dict(row, body=None, result=None) for row in rows),
                    json.dumps(fields, ensure_ascii=False, separators=(",", ":")))
                if len(self._history_cache) > 32:
                    self._history_cache.popitem(last=False)
                return rows
            self._history_cache.move_to_end(key)
        templates, packed = cached
        payloads = iter(json.loads(packed))
        return [dict(row, body=next(payloads), result=next(payloads)) for row in templates]

    def close(self):
        """Release even readers owned by still-running worker threads."""
        with self._history_lock:
            self._history_cache.clear()
            self._local = threading.local()
            for reader in list(self._readers):
                reader.close()
            self._readers.clear()
            if self._anchor is not None:
                self._anchor.close()
                self._anchor = None
        if (not self.read_only and not self._memory and self.path.is_file()
                and Path(str(self.path) + "-wal").is_file()):
            # A read-only connection may be the last handle, in which case
            # SQLite cannot do its usual last-close checkpoint. Flush whatever
            # is safe without blocking a peer or recreating a removed DB.
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)) as db:
                db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()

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
            rows = db.execute(
                "SELECT body, json_extract(result,'$.session') AS session FROM requests "
                "JOIN confirmations ON requests.id=confirmations.request_id WHERE status='committed' "
                "AND json_valid(body) AND CASE WHEN json_valid(result) THEN json_extract(result,'$.preview') END "
                "IS NOT NULL ORDER BY confirmations.sequence").fetchall()
            checkpoints = db.execute('SELECT session_id,receipt FROM checkpoints ORDER BY created').fetchall()
        sessions = {}
        for row in rows:
            try:
                body, metadata = json.loads(row['body']), json.loads(row['session'] or '{}')
                sid = body['session_id']
                if not isinstance(sid, str) or not isinstance(metadata, dict):
                    continue
            except (ValueError, TypeError, KeyError, RecursionError):
                continue
            previous = sessions.pop(sid, {})
            sessions[sid] = {'session_id': sid, 'document_name': metadata.get('document_name', sid),
                             'frames': previous.get('frames', 0) + 1}
        for row in checkpoints:
            if row['session_id'] in sessions:
                try:
                    source = json.loads(row['receipt']).get('source_path')
                except (ValueError, TypeError, AttributeError, RecursionError):
                    continue
                if isinstance(source, str) and source:
                    sessions[row['session_id']]['document_name'] = Path(source).name
        return list(reversed(list(sessions.values())))

    def checkpoint(self, checkpoint_id, session_id, source_path=None):
        with self.connect() as db:
            row = db.execute('SELECT * FROM checkpoints WHERE id=?', (checkpoint_id,)).fetchone()
        if row is None:
            raise KeyError('Unknown checkpoint')
        return self._decode_checkpoint(row, session_id, source_path)

    @staticmethod
    def _decode_checkpoint(row, session_id, source_path):
        receipt = json.loads(row['receipt'])
        same_source = bool(source_path and receipt.get('source_path') and
            os.path.normcase(os.path.abspath(source_path)) == os.path.normcase(os.path.abspath(receipt['source_path'])))
        if row['session_id'] != session_id and not same_source:
            raise ValueError('Checkpoint belongs to a different document session')
        return {'checkpoint_id': row['id'], 'session_id': row['session_id'],
                'created': row['created'], 'receipt': receipt}

    def checkpoints(self, session_id, source_path=None):
        with self.connect() as db:
            if source_path:
                rows = db.execute('SELECT * FROM checkpoints ORDER BY created DESC').fetchall()
            else:
                rows = db.execute('SELECT * FROM checkpoints WHERE session_id=? ORDER BY created DESC',
                                  (session_id,)).fetchall()
        selected = []
        for row in rows:
            try:
                selected.append(self._decode_checkpoint(row, session_id, source_path))
            except (ValueError, AttributeError, TypeError, RecursionError):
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
