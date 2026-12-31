# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Document-bound sessions and verified command groups.

Adapted from CubicDev1/corel-mcp (Apache-2.0). Native references stay on the
single COM apartment. Names/ordinals never rebind a closed production session.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from core.connection import get_connection,operation_timeout
from core.constants import cdr
from core.spatial_index import ConfirmedSnapshotCache, MIN_INDEX_SHAPES
import sys
import types

from core import session_snapshot, session_binding, session_pages, session_transaction, session_history
from core.native_identity import _same_native
from core.session_snapshot import (
    DocumentSession, SessionMode, OperationMode, _safe_attr, _full_path,
    semantic_document, _semantic_document, _document_fingerprint, _state_fingerprint,
)
from core.session_transaction import _CommandGroup


class SessionManager(session_binding.SessionBinding, session_pages.SessionPages,
                     session_transaction.SessionTransaction, session_history.SessionHistory):
    """One registry shared by binding, page, transaction and history operations."""


session_manager = SessionManager()

_parts = (session_snapshot, session_binding, session_pages, session_transaction, session_history,)
_owners = {key: tuple(part for part in _parts if key in vars(part)) for key in tuple(globals()) if not key.startswith('__')}


class _FacadeModule(types.ModuleType):
    """Keep imported compatibility names and their consumers in sync."""

    def __setattr__(self, name, value):
        for part in _owners.get(name, ()):
            setattr(part, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name):
        for part in _owners.get(name, ()):
            if name in vars(part):
                delattr(part, name)
        super().__delattr__(name)


sys.modules[__name__].__class__ = _FacadeModule
