"""Hashing reader, decoding and record iteration."""
from __future__ import annotations
import codecs
import csv
import hashlib
import io
from contextlib import ExitStack
from pathlib import Path
from typing import Iterator, List, Set
from core.csv_fields import (
    DataMergeError, _FilenameIndex, _validate_and_normalize_filename, _validate_field_map, _JSON, _CHUNK,
)


class _HashingReader(io.RawIOBase):
    """Read a caller-owned, possibly non-seekable binary stream exactly once."""

    def __init__(self, source):
        self.source = source
        self.digest = hashlib.sha256()
        self.pending = memoryview(b"")

    def readable(self):
        return True

    def readinto(self, buffer):
        # TextIOWrapper can request smaller buffers than the physical I/O size.
        if not self.pending:
            block = self.source.read(_CHUNK)
            if not block:
                return 0
            self.digest.update(block)
            self.pending = memoryview(block)
        count = min(len(buffer), len(self.pending))
        buffer[:count] = self.pending[:count]
        self.pending = self.pending[count:]
        return count


class _EncodedText:
    """Incrementally encode literal CSV strings, including a single codec BOM."""

    def __init__(self, text, encoding):
        self.text = text
        self.encoder = codecs.getincrementalencoder(encoding)(errors="strict")
        self.offset = 0

    def read(self, size):
        if self.offset > len(self.text):
            return b""
        end = min(len(self.text), self.offset + size // 4)
        block = self.encoder.encode(self.text[self.offset:end], final=end == len(self.text))
        self.offset = end + 1 if end == len(self.text) else end
        return block


def _binary_source(source, encoding, stack):
    if isinstance(source, str):
        # Every valid CSV in this API has a header and at least one data row.
        if source and "\n" not in source and "\r" not in source and "\0" not in source:
            candidate = Path(source)
            try:
                is_path = candidate.is_absolute() or candidate.is_file()
            except OSError:
                # A long one-line CSV header can exceed the filesystem path limit.
                is_path = False
            if is_path:
                return stack.enter_context(candidate.open("rb"))
        return _EncodedText(source, encoding)
    if isinstance(source, Path):
        return stack.enter_context(source.open("rb"))
    if isinstance(source, bytes):
        return io.BytesIO(source)
    if hasattr(source, "read"):
        return source
    raise TypeError("source must be a path, binary stream, str or bytes")


def _lines(text):
    # Remove a BOM before csv.reader sees the first quote of a quoted header.
    first = next(text, None)
    if first is not None:
        yield first.removeprefix("\ufeff")
    yield from text


def _records(text, field_map, filename_column, summary, seen_filenames):
    if not isinstance(filename_column, str) or not filename_column.strip():
        raise DataMergeError("filename_column must be a non-empty string")
    try:
        reader = csv.reader(_lines(text), strict=True)
    except Exception as e:
        raise DataMergeError(f"Failed to initialize CSV reader: {e}") from e

    # Extract headers (skipping genuinely empty lines before header)
    headers: List[str] | None = None
    try:
        for row in reader:
            if not row:
                continue
            headers = row
            break
    except csv.Error as e:
        raise DataMergeError(f"Malformed CSV syntax while reading header: {e}") from e

    if headers is None:
        raise DataMergeError("CSV text contains no header row or data")

    if not headers:
        raise DataMergeError("CSV header row cannot be empty")

    # Validate non-empty and non-blank headers
    for idx, col in enumerate(headers):
        if not isinstance(col, str) or not col.strip():
            raise DataMergeError(
                f"CSV header at column {idx + 1} is empty or blank"
            )

    # Validate distinct headers
    if len(headers) != len(set(headers)):
        seen_cols: Set[str] = set()
        duplicates: List[str] = []
        for col in headers:
            if col in seen_cols:
                duplicates.append(col)
            seen_cols.add(col)
        raise DataMergeError(f"Duplicate header names in CSV: {duplicates}")

    if filename_column not in headers:
        raise DataMergeError(
            f"filename_column '{filename_column}' not found in CSV headers: {headers}"
        )

    # Validate field_map
    _validate_field_map(field_map, headers)

    summary["columns"] = headers
    by_page = {}
    for column, targets in field_map.items():
        for target in targets:
            by_page.setdefault(target["page_index"], []).append((column, target["target"]))
    # The map and per-page operation limit are invariant across all rows.
    layouts = sorted(by_page.items())
    number = 0
    try:
        for row in reader:
            if not row:
                continue
            number += 1
            if len(row) != len(headers):
                raise DataMergeError(
                    f"Row {number} column count mismatch: expected {len(headers)}, got {len(row)}"
                )
            values = dict(zip(headers, row))
            filename = _validate_and_normalize_filename(
                values[filename_column], filename_column, number, seen_filenames)
            # Header order is part of the v1 record hash. Never sort these keys.
            digest = hashlib.sha256(_JSON.encode(values).encode("utf8")).hexdigest()
            yield {
                "row_number": number,
                "filename": filename,
                "record_sha256": digest,
                "values": values,
                "pages": [{"page_index": page, "operations": [
                    {"op": "text.set_content", "target": name, "value": values[column]}
                    for column, name in targets]} for page, targets in layouts],
            }
    except csv.Error as e:
        raise DataMergeError(f"Malformed CSV syntax while parsing data rows: {e}") from e
    if not number:
        raise DataMergeError("CSV contains no data record")


def _stream_records(source, field_map, filename_column, encoding, summary, spool_dir=None):
    with ExitStack() as stack:
        raw = _HashingReader(_binary_source(source, encoding, stack))
        text = stack.enter_context(io.TextIOWrapper(
            io.BufferedReader(raw, _CHUNK), encoding=encoding, errors="strict", newline=""))
        yield from _records(text, field_map, filename_column, summary, _FilenameIndex(stack, spool_dir))
        summary["source_sha256"] = raw.digest.hexdigest()


def iter_csv_merge_records(source, field_map, filename_column, *, encoding="utf-8") -> Iterator[dict]:
    """Yield validated records in source order. Exhaust to validate the whole job."""
    yield from _stream_records(source, field_map, filename_column, encoding, {})
