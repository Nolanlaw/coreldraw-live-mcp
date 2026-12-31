"""Filename index, normalization and field maps."""
from __future__ import annotations
from contextlib import closing
import json
import re
import sqlite3
import unicodedata
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict, List, Set, Tuple


class DataMergeError(ValueError):
    """Exception raised for data merge validation or parsing errors."""
    pass


_RESERVED_DEVICE_NAMES: Set[str] = {
    "CON", "PRN", "AUX", "NUL", "CLOCK$", "CONIN$", "CONOUT$",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
    *(f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "¹²³"),
}

_FORBIDDEN_FILENAME_CHARS: Set[str] = set('<>:"/\\|?*')
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE = re.compile(r"^[a-zA-Z]:")
_FORBIDDEN = re.compile(r'[<>:"/\\|?*]')
_JSON = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))
_CANONICAL = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), sort_keys=True)
_CHUNK = 64 * 1024


class _FilenameIndex:
    """Keep small jobs in memory. Spill exact casefolded keys, never lossy hashes."""

    def __init__(self, stack, spool_dir):
        self.stack = stack
        self.spool_dir = spool_dir
        self.names = set()
        self.characters = 0
        self.db = None

    def register(self, name):
        if self.db is None:
            if name in self.names:
                return False
            self.names.add(name)
            self.characters += len(name)
            if len(self.names) >= 4096 or self.characters >= 256 * 1024:
                directory = self.stack.enter_context(TemporaryDirectory(dir=self.spool_dir))
                self.db = self.stack.enter_context(closing(sqlite3.connect(Path(directory) / "names.db")))
                # The index is disposable. Keep its pages bounded in one uncommitted transaction.
                self.db.execute("PRAGMA cache_size=-1024")
                self.db.execute("CREATE TABLE names(name TEXT PRIMARY KEY) WITHOUT ROWID")
                self.db.executemany("INSERT INTO names VALUES (?)", ((n,) for n in self.names))
                self.names.clear()
            return True
        return self.db.execute("INSERT OR IGNORE INTO names VALUES (?)", (name,)).rowcount == 1


def _validate_and_normalize_filename(
    raw_name: Any,
    filename_column: str,
    row_number: int,
    seen_filenames: Set[str] | _FilenameIndex,
) -> str:
    """Validate and normalize output filename for a single record.

    Ensures no path traversal, separators, control characters, Windows
    reserved device names, trailing period/space, or duplicate names.
    Applies Unicode NFC normalization without altering raw cell values.
    Ensures .cdr extension is present exactly once.
    """
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise DataMergeError(
            f"Row {row_number}: '{filename_column}' value cannot be empty or blank"
        )

    # Check for path separators
    if "/" in raw_name or "\\" in raw_name:
        raise DataMergeError(
            f"Row {row_number}: filename cannot contain path separators ('/' or '\\'): {raw_name!r}"
        )

    # Check for absolute path patterns (Windows drive letter or leading slashes)
    if _DRIVE.match(raw_name):
        raise DataMergeError(
            f"Row {row_number}: absolute path not allowed in filename: {raw_name!r}"
        )

    # Check for control characters (ASCII 0-31 and 127)
    if _CONTROL.search(raw_name):
        raise DataMergeError(
            f"Row {row_number}: filename contains control characters: {raw_name!r}"
        )

    # Check for Windows forbidden characters
    if _FORBIDDEN.search(raw_name):
        forbidden_present = [c for c in raw_name if c in _FORBIDDEN_FILENAME_CHARS]
        raise DataMergeError(
            f"Row {row_number}: filename contains invalid Windows characters {forbidden_present!r}: {raw_name!r}"
        )

    # Check for path traversal elements
    if raw_name in {".", ".."}:
        raise DataMergeError(
            f"Row {row_number}: path traversal elements ('.' or '..') not allowed in filename: {raw_name!r}"
        )

    # Normalize to Unicode NFC
    normalized = unicodedata.normalize("NFC", raw_name)

    # Handle .cdr extension
    if normalized.lower().endswith(".cdr"):
        stem = normalized[:-4]
        if stem.lower().endswith(".cdr"):
            raise DataMergeError(
                f"Row {row_number}: filename cannot have multiple .cdr extensions: {raw_name!r}"
            )
    else:
        stem = normalized

    if not stem:
        raise DataMergeError(
            f"Row {row_number}: filename stem cannot be empty (cannot be just '.cdr'): {raw_name!r}"
        )

    # Check for trailing period or space in stem
    if stem.endswith(".") or stem.endswith(" "):
        raise DataMergeError(
            f"Row {row_number}: filename stem cannot end with a period or space: {raw_name!r}"
        )

    # Check for Windows reserved device names (e.g. CON, PRN, AUX, NUL, COM1-9, LPT1-9)
    # Windows checks before any extension, e.g. CON.01 or CON.cdr
    stem_primary = stem.partition(".")[0].rstrip(" ").upper()
    if stem_primary in _RESERVED_DEVICE_NAMES:
        raise DataMergeError(
            f"Row {row_number}: filename uses Windows reserved device name: {raw_name!r}"
        )

    output_filename = f"{stem}.cdr"

    # Case-insensitive duplicate filename check
    fn_lower = output_filename.casefold()
    if isinstance(seen_filenames, _FilenameIndex):
        unique = seen_filenames.register(fn_lower)
    else:
        unique = fn_lower not in seen_filenames
        seen_filenames.add(fn_lower)
    if not unique:
        raise DataMergeError(
            f"Row {row_number}: duplicate output filename (case-insensitive): {output_filename!r}"
        )

    return output_filename


def _validate_field_map(
    field_map: Any,
    columns: List[str],
) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[int, int]]:
    """Validate structure and semantic constraints of field_map.

    Returns validated field_map and a dictionary of target count per page.
    """
    if not isinstance(field_map, dict) or not field_map:
        raise DataMergeError("field_map must be a non-empty dictionary")

    columns_set = set(columns)
    seen_destinations: Set[Tuple[int, str]] = set()
    page_ops_count: Dict[int, int] = {}

    for field_name, targets in field_map.items():
        if not isinstance(field_name, str) or not field_name.strip():
            raise DataMergeError("field_map column name must be a non-empty string")
        if field_name not in columns_set:
            raise DataMergeError(
                f"field_map column '{field_name}' not found in CSV columns: {columns}"
            )
        if not isinstance(targets, list) or len(targets) == 0:
            raise DataMergeError(
                f"field_map['{field_name}'] must be a non-empty list of target definitions"
            )

        for idx, target_info in enumerate(targets):
            if not isinstance(target_info, dict):
                raise DataMergeError(
                    f"Target definition at field_map['{field_name}'][{idx}] must be a dict"
                )
            if set(target_info.keys()) != {"page_index", "target"}:
                raise DataMergeError(
                    f"Target definition at field_map['{field_name}'][{idx}] must have exactly "
                    f"'page_index' and 'target' keys, got {list(target_info.keys())!r}"
                )

            p_idx = target_info["page_index"]
            # Disallow bool (since bool is a subclass of int in Python)
            if type(p_idx) is bool or not isinstance(p_idx, int) or p_idx <= 0:
                raise DataMergeError(
                    f"Target definition at field_map['{field_name}'][{idx}] has invalid page_index {p_idx!r}; "
                    f"must be a positive 1-based integer (bool not allowed)"
                )

            t_name = target_info["target"]
            if not isinstance(t_name, str) or not t_name.strip():
                raise DataMergeError(
                    f"Target definition at field_map['{field_name}'][{idx}] has invalid target {t_name!r}; "
                    f"must be a nonblank exact shape name"
                )

            dest_pair = (p_idx, t_name)
            if dest_pair in seen_destinations:
                raise DataMergeError(
                    f"Duplicate destination (page_index={p_idx}, target={t_name!r}) across columns in field_map"
                )
            seen_destinations.add(dest_pair)
            page_ops_count[p_idx] = page_ops_count.get(p_idx, 0) + 1

    for p_idx, count in page_ops_count.items():
        if count > 250:
            raise DataMergeError(
                f"Page {p_idx} has {count} operations mapped, exceeding MCP batch limit of 250 operations"
            )

    return field_map, page_ops_count
