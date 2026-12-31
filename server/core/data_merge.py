"""Streaming CSV planning and validation for CorelDRAW."""
from __future__ import annotations

import sys
import types

import core.csv_fields as _csv_fields
import core.csv_stream as _csv_stream
import core.csv_plan as _csv_plan

import codecs
import csv
import hashlib
import io
import json
import re
import sqlite3
import unicodedata
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict, Iterator, List, Set, Tuple
from core.csv_fields import (
    DataMergeError, _FilenameIndex, _validate_and_normalize_filename, _validate_field_map,
    _RESERVED_DEVICE_NAMES, _FORBIDDEN_FILENAME_CHARS, _CONTROL, _DRIVE, _FORBIDDEN, _JSON, _CANONICAL,
    _CHUNK,
)
from core.csv_stream import (
    _HashingReader, _EncodedText, _binary_source, _lines, _records, _stream_records,
    iter_csv_merge_records,
)
from core.csv_plan import _PlanHash, plan_csv_merge_streaming, plan_csv_merge

_PARTS = (
    _csv_fields, _csv_stream, _csv_plan,
)


class _FacadeModule(types.ModuleType):
    """Keep replacements of historical module attributes visible to their consumers."""

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if not name.startswith("__"):
            for part in _PARTS:
                if name in vars(part):
                    setattr(part, name, value)


sys.modules[__name__].__class__ = _FacadeModule
