"""Public live CSV merge tools and compatibility bindings."""

import sys
import types

import tools.merge_sources as _merge_sources
import tools.merge_store as _merge_store
import tools.merge_record as _merge_record
import tools.merge_job as _merge_job

from contextlib import closing, contextmanager
import hashlib
import json
import os
import sqlite3
import re
import shutil
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from core.data_merge import _PlanHash, iter_csv_merge_records, plan_csv_merge, plan_csv_merge_streaming
from core.contract_base import normalize_paragraphs
from core.models import ToolResult
from core.ops.index import ShapeIndex
from core.operations import prepare_operations
from core.verification import reopened_content
from core.named_style_readback import canonical_color_references
from tools import live
from tools.merge_sources import (
    _sha, _digest, _content, _need, _source_paths, _inputs, plan_data_merge, _source_stamp,
    _guard_sources,
)
from tools.merge_store import _MergeCheckpointStore, _write_manifest, _checkpoint, _job_lock
from tools.merge_record import (
    _snapshot, _close, _preflight, _verify_values, _inspect_output, _verify_file, _record,
)
from tools.merge_job import merge_csv_records

_PARTS = (
    _merge_sources, _merge_store, _merge_record, _merge_job,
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
