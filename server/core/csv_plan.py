"""Plan hashing and streaming preview."""
from __future__ import annotations
from contextlib import closing
import hashlib
import io
from typing import Any, Dict, List
from core.csv_fields import _JSON, _CANONICAL
from core.csv_stream import _records, _stream_records


class _PlanHash:
    """Stream the exact sorted, compact UTF-8 JSON of the original v1 plan."""

    def __init__(self, columns, prefix=b""):
        self.digest = hashlib.sha256(prefix)
        self.digest.update(b'{"columns":' + _JSON.encode(columns).encode("utf8") + b',"records":[')

    def add(self, record):
        if record["row_number"] > 1:
            self.digest.update(b",")
        self.digest.update(_CANONICAL.encode(record).encode("utf8"))

    def finish(self, source_sha256, suffix=b""):
        self.digest.update(b'],"source_sha256":"' + source_sha256.encode("ascii") + b'"}')
        self.digest.update(suffix)
        return self.digest.hexdigest()


def plan_csv_merge_streaming(source, field_map, filename_column, *, preview_records=3,
                             encoding="utf-8", spool_dir=None) -> dict:
    """Validate every record and retain just the preview and exact v1 identity.

    records_digest_sha256 covers the compact UTF-8 JSON array of ordered
    [row_number, filename, record_sha256] triples. It excludes the field map.
    """
    if type(preview_records) is not int or preview_records < 0:
        raise ValueError("preview_records must be a nonnegative integer")
    summary = {"records": []}
    triples = hashlib.sha256(b"[")
    records = _stream_records(source, field_map, filename_column, encoding, summary, spool_dir)
    with closing(records):
        for record in records:
            number = record["row_number"]
            if number == 1:
                identity = _PlanHash(summary["columns"])
            else:
                triples.update(b",")
            identity.add(record)
            triple = (number, record["filename"], record["record_sha256"])
            triples.update(_JSON.encode(triple).encode("utf8"))
            if number <= preview_records:
                summary["records"].append(record)
    triples.update(b"]")
    summary.update(record_count=number, records_digest_sha256=triples.hexdigest(),
                   plan_identity_sha256=identity.finish(summary["source_sha256"]))
    return summary


def plan_csv_merge(
    csv_text: str | bytes,
    field_map: Dict[str, List[Dict[str, Any]]],
    filename_column: str,
    encoding: str = "utf-8",
) -> Dict[str, Any]:
    """Return the original full v1 plan for literal CSV bytes or decoded text."""
    if isinstance(csv_text, bytes):
        raw = csv_text
        csv_text = raw.decode(encoding, errors="strict")
    elif isinstance(csv_text, str):
        raw = csv_text.encode(encoding, errors="strict")
    else:
        raise TypeError("csv_text must be str or bytes")
    summary = {}
    with io.StringIO(csv_text, newline="") as text:
        records = list(_records(text, field_map, filename_column, summary, set()))
    return {"columns": summary["columns"], "source_sha256": hashlib.sha256(raw).hexdigest(),
            "records": records}
