"""Checkpoint identity, atomic manifest and lock."""
from contextlib import contextmanager
import json
import sqlite3
import uuid
from core.data_merge import _PlanHash
from tools.merge_sources import _sha, _digest


class _MergeCheckpointStore:
    """One WAL writer per locked job. Only the current row changes between snapshots."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.current = self.last_saved = None
        try:
            if self.db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("DATA_MERGE_CHECKPOINT_FAILED: WAL unavailable")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("CREATE TABLE IF NOT EXISTS records(row_number INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS metadata(id INTEGER PRIMARY KEY, "
                            "manifest_sha256 TEXT NOT NULL, header TEXT NOT NULL)")
            # This ledger is never populated from editable JSON manifests.
            self.db.execute("CREATE TABLE IF NOT EXISTS copies(row_number INTEGER PRIMARY KEY, "
                            "path TEXT, identity TEXT, digest TEXT, state TEXT)")
        except BaseException:
            self.close()
            raise

    def close(self):
        self.db.close()

    def payloads(self):
        for payload, in self.db.execute("SELECT payload FROM records ORDER BY row_number"):
            yield payload

    def __iter__(self):
        return map(json.loads, self.payloads())

    def row(self, number):
        # Finish the SELECT before committing updates. A long-lived reader can
        # pin the WAL and changes while scanning the same table are undefined.
        item = self.db.execute("SELECT payload FROM records WHERE row_number=?", (number,)).fetchone()
        if item is None:
            raise RuntimeError("DATA_MERGE_MANIFEST_INVALID: missing checkpoint row")
        return json.loads(item[0])

    def save(self, row):
        payload = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        if payload != self.last_saved:
            with self.db:
                updated = self.db.execute("UPDATE records SET payload=? WHERE row_number=?",
                                          (payload, row["row_number"]))
                if updated.rowcount != 1:
                    raise RuntimeError("DATA_MERGE_MANIFEST_INVALID: missing checkpoint row")
            self.last_saved = payload

    def remember(self, manifest, digest):
        header = {k: v for k, v in manifest.items() if k != "records"}
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO metadata VALUES (1,?,?)",
                            (digest, json.dumps(header, ensure_ascii=False)))

    def track_copy(self, row, path, state, digest):
        stat = path.stat()
        identity = f"{stat.st_dev}:{stat.st_ino}"
        row.update(working_copy=str(path), working_sha256=digest, working_state=state)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO copies VALUES (?,?,?,?,?)",
                            (row["row_number"], str(path), identity, digest, state))
            self.save(row)

    def owns_copy(self, row, path, state):
        info = self.db.execute("SELECT path, identity, digest, state FROM copies WHERE row_number=?",
                               (row["row_number"],)).fetchone()
        stat = path.stat()
        return (stat.st_ino != 0 and stat.st_nlink == 1 and row.get("working_state") == state
                and info == (str(path), f"{stat.st_dev}:{stat.st_ino}", row.get("working_sha256"), state))

    def _load_manifest(self, path, header, plan, invalid):
        cached = self.db.execute("SELECT manifest_sha256, header FROM metadata WHERE id=1").fetchone()
        digest = _sha(path) if path.exists() else None
        fresh = not cached and not digest
        imported = digest and (not cached or digest != cached[0])
        if fresh:
            manifest = header
            rows = None
        elif imported:
            # A legacy JSON-only job or an explicitly changed snapshot is authoritative.
            with path.open(encoding="utf8") as stream:
                manifest = json.load(stream)
            if not isinstance(manifest, dict):
                raise RuntimeError(invalid)
            rows = manifest.pop("records", None)
            if not isinstance(rows, list) or len(rows) != plan["record_count"]:
                raise RuntimeError(invalid)
            rows = iter(rows)
        else:
            # Unchanged JSON can predate committed editing/ready_to_save/verified rows.
            _, saved = cached
            manifest = json.loads(saved)
            rows = iter(self)
        return manifest, rows, digest, fresh, imported

    def _load_records(self, path, records, rows, identity, compact, fresh, imported, invalid):
        complete = True
        collisions = []
        count = 0
        if fresh or imported:
            self.db.execute("DELETE FROM records")
        for record in records:
            count += 1
            identity.add(record)
            keys = {key: record[key] for key in ("row_number", "filename", "record_sha256")}
            if fresh:
                if len(collisions) < 10 and (path.parent / record["filename"]).exists():
                    collisions.append(record["filename"])
                row = dict(keys, status="pending")
            else:
                row = next(rows, None)
                if (not isinstance(row, dict) or any(row.get(k) != v for k, v in keys.items())
                        or row.get("status") not in ("pending", "editing", "ready_to_save", "verified")):
                    raise RuntimeError(invalid)
                complete = complete and row["status"] == "verified"
            if fresh or imported:
                self.db.execute("INSERT INTO records VALUES (?,?)", (record["row_number"], compact(row)))
        if collisions:
            raise FileExistsError("DATA_MERGE_OUTPUT_EXISTS: " + ", ".join(collisions))
        if rows is not None and next(rows, None) is not None:
            raise RuntimeError(invalid)
        return count, complete

    def prepare(self, path, header, plan, records):
        """Validate every identity and collision before exposing any native edit."""
        invalid = "DATA_MERGE_MANIFEST_INVALID: record identities/count differ from the original plan"
        conflict = "DATA_MERGE_REQUEST_CONFLICT: request/output belongs to different inputs"
        manifest, rows, digest, fresh, imported = self._load_manifest(path, header, plan, invalid)
        if any(manifest.get(k) != value for k, value in header.items()):
            raise RuntimeError(conflict)

        # Match the original _digest({..., "plan": full_plan}) byte for byte.
        compact = json.JSONEncoder(sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode
        head = dict(data_path=header["data_path"], data_sha256=header["data_sha256"], output_dir=str(path.parent))
        tail = dict(template_path=header["template_path"], template_sha256=header["template_sha256"])
        identity = _PlanHash(plan["columns"], compact(head).encode()[:-1] + b',"plan":')
        complete = manifest.get("status") == "verified" and manifest.get("source_bytes_unchanged") is True
        with self.db:
            count, verified = self._load_records(path, records, rows, identity, compact, fresh, imported, invalid)
            complete = complete and verified
            if count != plan["record_count"]:
                raise RuntimeError(invalid)
            expected = identity.finish(header["data_sha256"], b"," + compact(tail).encode()[1:])
            if not fresh and manifest.get("identity") != expected:
                raise RuntimeError(conflict)
            manifest.update(identity=expected, records=self)
        if imported:
            self.remember(manifest, digest)
        return manifest, complete


def _write_manifest(path, manifest):
    """Publish a complete v1 snapshot atomically, also supporting old record hooks."""
    rows = manifest.get("records")
    if isinstance(rows, _MergeCheckpointStore) and rows.current is not None:
        rows.save(rows.current)
        return
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex[:8] + ".tmp")
    owned = False
    try:
        with temporary.open("x", encoding="utf8") as stream:
            owned = True
            if isinstance(rows, _MergeCheckpointStore):
                header = {k: v for k, v in manifest.items() if k != "records"}
                stream.write(json.dumps(header, ensure_ascii=False, indent=2)[:-2] + ',\n  "records": [')
                for i, payload in enumerate(rows.payloads()):
                    stream.write((",\n    " if i else "\n    ") + payload)
                stream.write("\n  ]\n}")
            else:
                json.dump(manifest, stream, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        if owned:
            temporary.unlink(missing_ok=True)
    if isinstance(rows, _MergeCheckpointStore):
        rows.remember(manifest, _sha(path))


def _checkpoint(manifest_path, manifest, row):
    store = manifest["records"]
    if isinstance(store, _MergeCheckpointStore):
        store.save(row)
    else:
        _write_manifest(manifest_path, manifest)


@contextmanager
def _job_lock(path,on_error=None):
    # CorelDRAW is a Windows host. The OS releases this lock if the process dies;
    # a stale filename therefore does not strand an interrupted batch.
    import msvcrt
    with path.open('a+b') as stream:
        if stream.tell()==0:stream.write(b'\0');stream.flush()
        stream.seek(0)
        try:msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as exc:raise RuntimeError('DATA_MERGE_RUNNING: this output/request is already executing') from exc
        try:yield
        except Exception as exc:
            if on_error is not None:on_error(exc)
            raise
        finally:stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
