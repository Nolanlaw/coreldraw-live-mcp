"""Data merge planning module for CorelDRAW automation.

Provides pure stdlib CSV merge planning, strict validation, deterministic
record hashing, and CorelDRAW operation batch structuring.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import unicodedata
from typing import Any, Dict, List, Set, Tuple


class DataMergeError(ValueError):
    """Exception raised for data merge validation or parsing errors."""
    pass


_RESERVED_DEVICE_NAMES: Set[str] = {
    "CON", "PRN", "AUX", "NUL", "CLOCK$",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
    *(f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "¹²³"),
}

_FORBIDDEN_FILENAME_CHARS: Set[str] = set('<>:"/\\|?*')


def _validate_and_normalize_filename(
    raw_name: Any,
    filename_column: str,
    row_number: int,
    seen_filenames: Set[str],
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
    if re.match(r"^[a-zA-Z]:", raw_name):
        raise DataMergeError(
            f"Row {row_number}: absolute path not allowed in filename: {raw_name!r}"
        )

    # Check for control characters (ASCII 0-31 and 127)
    if any(ord(c) < 32 or ord(c) == 127 for c in raw_name):
        raise DataMergeError(
            f"Row {row_number}: filename contains control characters: {raw_name!r}"
        )

    # Check for Windows forbidden characters
    forbidden_present = [c for c in raw_name if c in _FORBIDDEN_FILENAME_CHARS]
    if forbidden_present:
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
    stem_primary = stem.split(".")[0].upper()
    if stem_primary in _RESERVED_DEVICE_NAMES or stem.upper() in _RESERVED_DEVICE_NAMES:
        raise DataMergeError(
            f"Row {row_number}: filename uses Windows reserved device name: {raw_name!r}"
        )

    output_filename = f"{stem}.cdr"

    # Case-insensitive duplicate filename check
    fn_lower = output_filename.casefold()
    if fn_lower in seen_filenames:
        raise DataMergeError(
            f"Row {row_number}: duplicate output filename (case-insensitive): {output_filename!r}"
        )
    seen_filenames.add(fn_lower)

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


def plan_csv_merge(
    csv_text: str,
    field_map: Dict[str, List[Dict[str, Any]]],
    filename_column: str,
) -> Dict[str, Any]:
    """Plan a CorelDRAW data merge batch from raw CSV text and shape field mappings.

    Args:
        csv_text: Raw CSV string in UTF-8 (optional leading BOM supported).
        field_map: Mapping of CSV column name -> list of {page_index: int, target: str}.
        filename_column: Name of the CSV column providing output CDR basenames.

    Returns:
        Structured merge plan dictionary containing:
            - columns: list of CSV header strings
            - source_sha256: SHA256 hex digest of the raw input csv_text utf-8 bytes
            - records: list of record dictionaries with row_number, filename,
              record_sha256, values, and per-page operation lists.

    Raises:
        DataMergeError: On CSV parsing failure, missing/duplicate headers,
            invalid field mappings, filename security or duplication violations,
            or MCP batch limit violations.
        TypeError: If parameter types are incorrect.
    """
    if not isinstance(csv_text, str):
        raise TypeError("csv_text must be str")
    if not isinstance(filename_column, str) or not filename_column.strip():
        raise DataMergeError("filename_column must be a non-empty string")

    # Source hash is computed from exact raw csv_text UTF-8 bytes (preserving BOM if present)
    source_sha256 = hashlib.sha256(csv_text.encode("utf-8")).hexdigest()

    # Strip leading UTF-8 BOM if present for CSV parsing
    parse_text = csv_text[1:] if csv_text.startswith("\ufeff") else csv_text

    # Strict CSV parsing using standard library
    try:
        reader = csv.reader(io.StringIO(parse_text, newline=""), strict=True)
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

    # Process data records
    records: List[Dict[str, Any]] = []
    seen_filenames: Set[str] = set()
    data_row_count = 0

    try:
        for raw_row in reader:
            # Genuinely empty CSV lines are ignored; rows with empty fields are not ignored
            if not raw_row:
                continue

            data_row_count += 1

            if len(raw_row) != len(headers):
                raise DataMergeError(
                    f"Row {data_row_count} column count mismatch: expected {len(headers)}, got {len(raw_row)}"
                )

            # Preserve cell values exactly
            values: Dict[str, str] = {headers[i]: raw_row[i] for i in range(len(headers))}

            # Validate and construct output filename
            raw_filename = values[filename_column]
            output_filename = _validate_and_normalize_filename(
                raw_filename,
                filename_column,
                data_row_count,
                seen_filenames,
            )

            # Compute record_sha256 from JSON with ordered header keys, compact separators, UTF-8
            record_dict = {col: values[col] for col in headers}
            record_json = json.dumps(record_dict, ensure_ascii=False, separators=(",", ":"))
            record_sha256 = hashlib.sha256(record_json.encode("utf-8")).hexdigest()

            # Group operations by page_index preserving deterministic field_map insertion order
            pages_dict: Dict[int, List[Dict[str, str]]] = {}
            for col_name, targets in field_map.items():
                cell_value = values[col_name]
                for target_info in targets:
                    p_idx = target_info["page_index"]
                    t_name = target_info["target"]
                    if p_idx not in pages_dict:
                        pages_dict[p_idx] = []
                    pages_dict[p_idx].append({
                        "op": "text.set_content",
                        "target": t_name,
                        "value": cell_value,
                    })

            # Sort pages ascending by page_index
            pages: List[Dict[str, Any]] = []
            for p_idx in sorted(pages_dict.keys()):
                ops = pages_dict[p_idx]
                if len(ops) > 250:
                    raise DataMergeError(
                        f"Row {data_row_count}: Page {p_idx} has {len(ops)} operations, "
                        f"exceeding MCP batch limit of 250 operations"
                    )
                pages.append({
                    "page_index": p_idx,
                    "operations": ops,
                })

            records.append({
                "row_number": data_row_count,
                "filename": output_filename,
                "record_sha256": record_sha256,
                "values": values,
                "pages": pages,
            })
    except csv.Error as e:
        raise DataMergeError(f"Malformed CSV syntax while parsing data rows: {e}") from e

    if not records:
        raise DataMergeError("CSV contains no data record")
    return {
        "columns": headers,
        "source_sha256": source_sha256,
        "records": records,
    }
