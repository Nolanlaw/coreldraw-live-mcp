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
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from core.connection import get_connection
from core.constants import cdr

SessionMode = Literal["edit_active", "edit_file", "create_new", "duplicate_then_edit"]


@dataclass
class DocumentSession:
    session_id: str
    mode: SessionMode
    document_name: str
    file_path: str
    document_ordinal: int
    revision: int = 0
    fingerprint: str = ""
    created_at: str = ""
    identity_token: str = ""
    page_id: str = ""
    page_index: int = 1
    paused: bool = False
    display_mode: str = 'quick'
    recovery_required: bool = False

    def public(self):
        return {**asdict(self), "coordinate_space": "page_top_left", "unit": "mm",
                "instance_id": getattr(get_connection().status, "instance_id", None)}


def _safe_attr(obj, name, default=""):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _full_path(doc):
    folder = str(_safe_attr(doc, "FilePath", "") or "")
    name = str(_safe_attr(doc, "FileName", "") or _safe_attr(doc, "Name", "") or "Untitled")
    return os.path.normcase(os.path.abspath(os.path.join(folder, name))) if folder else ""


def semantic_document(doc):
    from core.operations import inspect_document_raw
    pages = []
    for page in doc.Pages:
        state = inspect_document_raw(doc, int(page.Index), max_shapes=100000, curve_detail=False)
        if state["truncated"]:
            raise RuntimeError("Document exceeds the verified inspection scope")
        pages.append({key: state[key] for key in ("canvas", "layers", "shapes")})
    return {"unit": int(_safe_attr(doc, "Unit", 3)),
            "reference_point": _safe_attr(doc, "ReferencePoint", None),
            "origin": [_safe_attr(doc, "DrawingOriginX", 0), _safe_attr(doc, "DrawingOriginY", 0)],
            "rulers": {"horizontal": _safe_attr(_safe_attr(doc, "Rulers", None), "HUnits", None),
                       "vertical": _safe_attr(_safe_attr(doc, "Rulers", None), "VUnits", None)},
            "pages": pages}


def _document_fingerprint(doc):
    return _state_fingerprint(semantic_document(doc))


def _state_fingerprint(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True,
                                    ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def _same_native(left, right):
    if left is right:
        return True
    if hasattr(left, "_oleobj_") and hasattr(right, "_oleobj_"):
        if left._oleobj_ == right._oleobj_:
            return True
        # Corel 2019 returns a fresh COM identity for the same Page on each
        # query. Its native object-manager tree handle is stable while alive.
        try:
            return int(left.TreeNode.Handle) == int(right.TreeNode.Handle)
        except Exception:
            return False
    return False


class SessionManager:
    def __init__(self):
        self._sessions = {}
        self._documents = {}
        self._pages = {}
        self._undo = {}
        self._redo = {}
        self._lock = threading.RLock()

    def list_sessions(self):
        with self._lock:
            return [{**session.public(), 'can_undo': bool(self._undo.get(key)),
                     'can_redo': bool(self._redo.get(key))}
                    for key, session in self._sessions.items()]

    def _ensure_connected(self):
        conn = get_connection()
        if conn.status.connected and conn.is_alive():
            return
        with self._lock:
            if not conn.connect():
                raise RuntimeError(conn.status.last_error or "CorelDRAW is not connected")

    def _metadata(self, doc, ordinal):
        token, page_id = uuid.uuid4().hex, uuid.uuid4().hex
        self._documents[token] = doc
        self._pages[page_id] = doc.ActivePage
        return {"name": str(_safe_attr(doc, "FileName") or _safe_attr(doc, "Name", "Untitled")),
                "path": _full_path(doc), "ordinal": ordinal,
                "fingerprint": _document_fingerprint(doc), "identity_token": token,
                "page_id": page_id, "page_index": int(doc.ActivePage.Index)}

    def list_documents(self):
        self._ensure_connected()
        conn = get_connection()

        def read():
            from core.coordinates import PageGeometry
            active = conn.app.ActiveDocument if int(conn.app.Documents.Count) else None
            result = []
            for ordinal in range(1, int(conn.app.Documents.Count) + 1):
                doc = conn.app.Documents(ordinal)
                page = doc.ActivePage
                geo = PageGeometry.read(doc, page)
                result.append({"ordinal": ordinal, "name": str(doc.FileName or doc.Name),
                               "path": _full_path(doc), "active": active is not None and _same_native(doc, active),
                               "modified": bool(_safe_attr(doc, "Dirty", _safe_attr(doc, "Modified", False))), "pages": int(doc.Pages.Count),
                               "current_page": int(page.Index), "native_unit": int(doc.Unit),
                               "width_mm": round(page.SizeWidth * geo.factor, 5),
                               "height_mm": round(page.SizeHeight * geo.factor, 5)})
            return result
        return self._call(read)

    def _call(self, function, **kwargs):
        result = get_connection().safe_call(function, **kwargs)
        if not result["success"]:
            raise RuntimeError(result.get("error") or "CorelDRAW operation failed")
        return result["result"]

    def _register(self, metadata, mode):
        session = DocumentSession(
            session_id=f"sess_{uuid.uuid4().hex[:16]}", mode=mode,
            document_name=str(metadata["name"]), file_path=str(metadata["path"]),
            document_ordinal=int(metadata["ordinal"]), fingerprint=str(metadata.get("fingerprint", "")),
            created_at=datetime.now(timezone.utc).isoformat(),
            identity_token=metadata.get("identity_token", ""), page_id=metadata.get("page_id", ""),
            page_index=metadata.get("page_index", 1),
        )
        with self._lock:
            self._sessions[session.session_id] = session
            self._undo[session.session_id] = []
            self._redo[session.session_id] = []
        return session

    def attach_active(self, mode="edit_active"):
        self._ensure_connected()
        conn = get_connection()

        def attach():
            if not int(conn.app.Documents.Count):
                raise RuntimeError("No document is open in CorelDRAW")
            active = conn.app.ActiveDocument
            for ordinal in range(1, int(conn.app.Documents.Count) + 1):
                doc = conn.app.Documents(ordinal)
                if _same_native(active, doc):
                    return self._metadata(doc, ordinal)
            raise RuntimeError("Active document identity could not be verified")
        return self._register(self._call(attach, timeout=300.0), mode)

    def attach_by_name(self, name_or_path, mode="edit_file"):
        self._ensure_connected()
        conn = get_connection()
        target_path = os.path.normcase(os.path.abspath(name_or_path)) if os.path.isabs(name_or_path) else ""
        target_name = os.path.normcase(name_or_path)

        def attach():
            matches = []
            for ordinal in range(1, int(conn.app.Documents.Count) + 1):
                doc = conn.app.Documents(ordinal)
                if target_path:
                    matches_target = _full_path(doc) == target_path
                else:
                    matches_target = target_name in {os.path.normcase(str(doc.FileName)), os.path.normcase(str(doc.Name))}
                if matches_target:
                    matches.append((doc, ordinal))
            if len(matches) != 1:
                raise RuntimeError(f"Document lookup requires one exact match; found {len(matches)}")
            return self._metadata(*matches[0])
        return self._register(self._call(attach, timeout=300.0), mode)

    def open_file(self, source_path):
        """Open an existing CDR once, or attach the exact already-open document."""
        source = Path(source_path)
        if not source.is_absolute() or source.suffix.lower() != '.cdr' or not source.is_file():
            raise ValueError('Source must be an existing absolute .cdr file')
        target = os.path.normcase(os.path.abspath(str(source)))
        self._ensure_connected()
        conn = get_connection()

        def open_or_attach():
            matches = [(doc, ordinal) for ordinal, doc in enumerate(conn.app.Documents, 1)
                       if _full_path(doc) == target]
            if len(matches) > 1:
                raise RuntimeError('More than one open document has this exact path')
            if matches:
                return self._metadata(*matches[0]), False
            opened = conn.app.OpenDocument(str(source))
            try:
                if _full_path(opened) != target:
                    raise RuntimeError('Opened document path differs from the requested file')
                matches = [(doc, ordinal) for ordinal, doc in enumerate(conn.app.Documents, 1)
                           if _same_native(doc, opened)]
                if len(matches) != 1:
                    raise RuntimeError('Opened document identity could not be verified')
                return self._metadata(*matches[0]), True
            except Exception as exc:
                # A human could have edited the newly opened document while
                # its inspection was running. Never discard a dirty document.
                if not bool(_safe_attr(opened, 'Dirty', True)):
                    opened.Close()
                    raise
                raise RuntimeError(f'OPEN_DOCUMENT_LEFT_OPEN: newly opened document is dirty; inspect it before closing: {exc}') from exc

        metadata, opened_new = self._call(open_or_attach, timeout=300.0)
        return self._register(metadata, 'edit_file'), opened_new

    def create_new(self, width_mm, height_mm):
        self._ensure_connected()
        if not (0 < width_mm < float("inf") and 0 < height_mm < float("inf")):
            raise ValueError("Document dimensions must be positive finite millimetres")
        conn = get_connection()

        def create():
            doc = conn.app.CreateDocument()
            doc.Unit = cdr("cdrMillimeter")
            doc.ActivePage.SetSize(width_mm, height_mm)
            return self._metadata(doc, int(conn.app.Documents.Count))
        return self._register(self._call(create, idempotent=False), "create_new")

    def get(self, session_id):
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Unknown or expired session: {session_id}")
        return session

    def detach(self, session_id):
        session = self.get(session_id)

        def release():
            self._documents.pop(session.identity_token, None)
            self._pages.pop(session.page_id, None)
        self._call(release, idempotent=False)
        with self._lock:
            self._sessions.pop(session_id, None)
            self._undo.pop(session_id, None)
            self._redo.pop(session_id, None)

    def _resolve_document(self, session):
        conn = get_connection()
        live = [conn.app.Documents(i) for i in range(1, int(conn.app.Documents.Count) + 1)]
        if session.identity_token:
            bound = self._documents.get(session.identity_token)
            for doc in live:
                if _same_native(bound, doc):
                    return doc
            raise RuntimeError("The document bound to this session is no longer open; attach explicitly")
        # Compatibility with non-COM test fixtures only. Production metadata
        # always contains an identity token and never takes this branch.
        if any(hasattr(doc, "_oleobj_") for doc in live):
            raise RuntimeError("Production document identity token is missing")
        matches = [doc for doc in live if _full_path(doc) == session.file_path]
        if len(matches) != 1:
            raise RuntimeError("The document bound to this session is no longer open")
        return matches[0]

    def _resolve_page(self, session, doc):
        if session.page_id:
            bound = self._pages.get(session.page_id)
            for page in doc.Pages:
                if _same_native(page, bound):
                    session.page_index = int(page.Index)
                    return page
            raise RuntimeError("The page bound to this session is no longer open")
        return doc.Pages(session.page_index)

    def bind_page(self, session_id, page_index):
        session = self.get(session_id)

        def bind():
            doc = self._resolve_document(session)
            page = doc.Pages(page_index)
            session.page_id = uuid.uuid4().hex
            self._pages[session.page_id] = page
            session.page_index = int(page.Index)
            session.fingerprint = _document_fingerprint(doc)
            return session.public()
        return self._call(bind, idempotent=False)

    def execute(self, session_id, action: Callable[[Any], Any], *, mutation=False,
                expected_revision: Optional[int] = None, label="AI edit",
                refresh_fingerprint=False, timeout=300.0, preflight=None,
                on_start=None, on_complete=None, on_error=None, with_before_snapshot=False):
        session = self.get(session_id)
        conn = get_connection()

        def execute():
            if mutation:
                if session.paused:
                    raise RuntimeError("PAUSED: resume this session before submitting another batch")
                if session.recovery_required:
                    raise RuntimeError("RECOVERY_REQUIRED: resolve the previous transaction before writing")
                if expected_revision is not None and expected_revision != session.revision:
                    raise RuntimeError(f"Revision conflict: expected {expected_revision}, current {session.revision}")
            doc = self._resolve_document(session)
            page = self._resolve_page(session, doc)
            before_state = semantic_document(doc) if with_before_snapshot else None
            before = _state_fingerprint(before_state) if with_before_snapshot else _document_fingerprint(doc)
            if mutation and session.fingerprint and before != session.fingerprint:
                raise RuntimeError("Document changed outside this MCP session. Inspect it again before applying changes.")
            doc.Activate()
            page.Activate()
            if preflight is not None:
                preflight(doc)
            group_started = False
            group_closed = False
            optimization = _safe_attr(conn.app, "Optimization", False)
            try:
                if mutation:
                    doc.BeginCommandGroup(label[:120])
                    group_started = True
                    conn.app.Optimization = True
                value = action(doc,before_state) if with_before_snapshot else action(doc)
                if group_started:
                    doc.EndCommandGroup()
                    group_started = False
                    group_closed = True
                after = _document_fingerprint(doc)
                if mutation:
                    session.revision += 1
                    session.fingerprint = after
                    if after != before:
                        self._undo[session_id].append({"before": before, "after": after, "label": label})
                        self._redo[session_id].clear()
                elif refresh_fingerprint:
                    session.fingerprint = after
                return {"result": value, "verification": {"before": before, "after": after,
                        "command_group_closed": group_closed}, "revision": session.revision,
                        "session": session.public()}
            except Exception as exc:
                if group_started:
                    try:
                        doc.EndCommandGroup()
                        group_closed = True
                    except Exception:
                        session.recovery_required = True
                    # An empty group must never undo a preceding human command.
                    try:
                        changed = _document_fingerprint(doc) != before
                        if changed and group_closed:
                            doc.Undo()
                            if _document_fingerprint(doc) != before:
                                session.recovery_required = True
                    except Exception:
                        session.recovery_required = True
                elif mutation and group_closed:
                    # The native write has closed, but post-commit readback
                    # failed. Its outcome must not be labelled rolled back.
                    session.recovery_required = True
                if session.recovery_required:
                    raise RuntimeError(f"RECOVERY_REQUIRED after {exc}") from exc
                raise
            finally:
                if mutation:
                    conn.app.Optimization = optimization
                    conn.app.Refresh()

        def tracked_execute():
            if on_start is not None:
                on_start()
            try:
                result = execute()
            except Exception as exc:
                if on_error is not None:
                    on_error(exc)
                raise
            if on_complete is not None:
                on_complete(result)
            return result

        return self._call(tracked_execute, timeout=timeout, idempotent=False)

    def undo(self, session_id, redo=False):
        session = self.get(session_id)
        source = self._redo[session_id] if redo else self._undo[session_id]
        destination = self._undo[session_id] if redo else self._redo[session_id]

        def undo(doc):
            if not source:
                raise RuntimeError("There is no verified Agent batch to redo" if redo else "There is no verified Agent batch to undo")
            batch = source[-1]
            expected, wanted = (batch["before"], batch["after"]) if redo else (batch["after"], batch["before"])
            if _document_fingerprint(doc) != expected:
                raise RuntimeError("Document changed outside this MCP session; cannot undo a human edit")
            if redo:
                doc.Redo()
            else:
                doc.Undo()
            if _document_fingerprint(doc) != wanted:
                session.recovery_required = True
                raise RuntimeError("RECOVERY_REQUIRED: native undo did not restore the verified Agent state")
            source.pop()
            destination.append(batch)
            session.revision += 1
        return self.execute(session_id, undo, refresh_fingerprint=True)


session_manager = SessionManager()
