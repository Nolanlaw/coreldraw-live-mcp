# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Document registry, host lifetime, and shared recovery state."""
from __future__ import annotations

import os
import threading
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from core.connection import get_connection, operation_timeout
from core.constants import cdr
from core.native_identity import _same_native
from core.session_snapshot import DocumentSession, _document_fingerprint, _full_path, _safe_attr
from core.spatial_index import ConfirmedSnapshotCache


class SessionBinding:
    def __init__(self):
        self._sessions = {}
        self._documents = {}
        self._pages = {}
        self._undo = {}
        self._redo = {}
        self._pending_pages = set()
        self._recovery_documents = []
        self._pause_fingerprints = {}
        self._host = None
        self._stale_sessions = set()
        self._lock = threading.RLock()
        self._snapshot_cache = ConfirmedSnapshotCache()

    def read_confirmed_snapshot(self, session_id):
        """Return an isolated historical read, without claiming native freshness."""
        session = self.get(session_id)
        return deepcopy(self._snapshot_cache.get(session))

    def invalidate_snapshot(self, session_id):
        """Also safe on submission failures before an STA callback starts."""
        if isinstance(session_id, str):
            self._snapshot_cache.invalidate(session_id)

    def _invalidate_document(self, session, doc):
        """Run on the STA. Several identity tokens can refer to the same CDR."""
        with self._lock:
            for other in self._sessions.values():
                if other is session or _same_native(doc, self._documents.get(other.identity_token)):
                    self._snapshot_cache.invalidate(other.session_id)

    def list_sessions(self):
        with self._lock:
            entries = [(session, bool(self._undo.get(key)), bool(self._redo.get(key)))
                       for key, session in self._sessions.items()]
        if not entries:
            return []
        conn = get_connection()
        return [{**session.public(), "can_undo": undo, "can_redo": redo}
                for session, undo, redo in entries if self._current_host(session, conn)]

    def _ensure_connected(self):
        conn = get_connection()
        if conn.status.connected and conn.is_alive():
            return
        self._snapshot_cache.invalidate()
        if not conn.connect():
            raise RuntimeError(conn.status.last_error or "CorelDRAW is not connected")

    @staticmethod
    def _current_host(session, conn):
        return ((session.instance_generation is None or
                 session.instance_generation == getattr(conn, "instance_generation", None)) and
                (session.host_pid is None or session.host_pid == getattr(conn, "host_pid", None)))

    def _check_host(self, session, conn):
        if not self._current_host(session, conn):
            self._snapshot_cache.invalidate(session.session_id)
            raise RuntimeError("STALE_SESSION: CorelDRAW instance changed; attach the document again")

    def invalidate_host(self):
        """Drop native references on their owning apartment before a host switch."""
        with self._lock:
            self._snapshot_cache.invalidate()
            self._stale_sessions.update(self._sessions)
            self._sessions.clear()
            self._documents.clear()
            self._pages.clear()
            self._pending_pages.clear()
            self._undo.clear()
            self._redo.clear()
            self._recovery_documents.clear()
            self._pause_fingerprints.clear()
            self._host = None

    def _prune_pages(self):
        # Only the STA may drop a native reference. A freshly inspected page
        # can still be waiting for the caller to register its session.
        with self._lock:
            keep = self._pending_pages | {s.page_id for s in self._sessions.values()}
            for history in (self._undo, self._redo):
                for batches in history.values():
                    for batch in batches:
                        for key in ("before_binding", "after_binding"):
                            if key in batch:
                                keep.add(batch[key]["page_id"])
            for token in self._pages.keys() - keep:
                del self._pages[token]

    def _expire(self, session):
        with self._lock:
            self._snapshot_cache.invalidate(session.session_id)
            self._documents.pop(session.identity_token, None)
            for registry in (self._sessions, self._undo, self._redo, self._pause_fingerprints):
                registry.pop(session.session_id, None)
            self._prune_pages()

    def _needs_recovery(self, doc):
        with self._lock:
            return (any(_same_native(doc, item) for item in self._recovery_documents) or
                    any(s.recovery_required and _same_native(doc, self._documents.get(s.identity_token))
                        for s in self._sessions.values()))

    def _mark_recovery(self, session, doc):
        session.recovery_required = True
        self._quarantine_document(doc)
        self.invalidate_snapshot(session.session_id)

    def _guard(self, session, doc, mode):
        if mode in {"read", "recovery"}:
            return
        if session.recovery_required or self._needs_recovery(doc):
            self._mark_recovery(session, doc)
            raise RuntimeError("RECOVERY_REQUIRED: resolve the previous transaction before writing")
        if session.paused:
            raise RuntimeError("PAUSED: resume this session before submitting another batch")

    def _metadata(self, doc, ordinal):
        conn = get_connection()
        host = (getattr(conn, "instance_generation", None), getattr(conn, "host_pid", None))
        if self._host is not None and self._host != host:
            self.invalidate_host()
        self._host = host
        if hasattr(conn, "track_sessions"):
            conn.track_sessions(self)
        token, page_id = uuid.uuid4().hex, uuid.uuid4().hex
        page = doc.ActivePage
        fingerprint = _document_fingerprint(doc)
        metadata = {"name": str(_safe_attr(doc, "FileName") or _safe_attr(doc, "Name", "Untitled")),
                "path": _full_path(doc), "ordinal": ordinal,
                "fingerprint": fingerprint, "identity_token": token,
                "instance_generation": host[0], "host_pid": host[1],
                "recovery_required": self._needs_recovery(doc),
                "page_id": page_id, "page_index": int(page.Index)}
        self._documents[token] = doc
        self._pages[page_id] = page
        self._pending_pages.add(page_id)
        return metadata

    def _discard_pending(self, metadata):
        with self._lock:
            self._documents.pop(metadata["identity_token"], None)
            self._pending_pages.discard(metadata["page_id"])
            self._prune_pages()

    def _quarantine_document(self, doc):
        """Lock even future explicit attachments to an unverified working copy."""
        with self._lock:
            if not any(_same_native(doc, other) for other in self._recovery_documents):
                self._recovery_documents.append(doc)
            for session in self._sessions.values():
                if _same_native(doc, self._documents.get(session.identity_token)):
                    session.recovery_required = True
                    self.invalidate_snapshot(session.session_id)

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
        kwargs['timeout']=operation_timeout(kwargs.get('timeout'))
        kwargs.setdefault("idempotent", False)
        result = get_connection().safe_call(function, **kwargs)
        if not result["success"]:
            error = str(result.get("error") or "CorelDRAW operation failed")
            if "RECOVERY_REQUIRED" in error or "OUTCOME_UNKNOWN" in error or "timed out" in error.lower():
                self._snapshot_cache.invalidate()
            raise RuntimeError(error)
        return result["result"]

    def _register(self, metadata, mode):
        session = DocumentSession(
            session_id=f"sess_{uuid.uuid4().hex[:16]}", mode=mode,
            document_name=str(metadata["name"]), file_path=str(metadata["path"]),
            document_ordinal=int(metadata["ordinal"]), fingerprint=str(metadata.get("fingerprint", "")),
            created_at=datetime.now(timezone.utc).isoformat(),
            identity_token=metadata.get("identity_token", ""), page_id=metadata.get("page_id", ""),
            page_index=metadata.get("page_index", 1),
            instance_generation=metadata.get("instance_generation"),
            host_pid=metadata.get("host_pid"),
            recovery_required=metadata.get("recovery_required", False),
        )
        with self._lock:
            self._sessions[session.session_id] = session
            self._pending_pages.discard(session.page_id)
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
        return self._register(self._call(attach), mode)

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
        return self._register(self._call(attach), mode)

    def open_file(self, source_path):
        """Open an existing CDR once, or attach the exact already-open document."""
        source = Path(source_path)
        if not source.is_absolute() or source.suffix.lower() != '.cdr' or not source.is_file():
            raise ValueError('Source must be an existing absolute .cdr file')
        target = os.path.normcase(os.path.abspath(str(source)))
        self._ensure_connected()
        conn = get_connection()

        def open_or_attach():
            existing = list(conn.app.Documents)
            matches = [(doc, ordinal) for ordinal, doc in enumerate(existing, 1)
                       if _full_path(doc) == target]
            if len(matches) > 1:
                raise RuntimeError('More than one open document has this exact path')
            if matches:
                return self._metadata(*matches[0]), False
            opened = conn.app.OpenDocument(str(source))
            # Cleanup is only safe after proving this is our new document.
            if any(_same_native(opened, item) for item in existing):
                raise RuntimeError("OpenDocument returned a previously open document")
            if _full_path(opened) != target:
                raise RuntimeError("Opened document path differs from the requested file")
            matches = [(doc, ordinal) for ordinal, doc in enumerate(conn.app.Documents, 1)
                       if _same_native(doc, opened)]
            if len(matches) != 1:
                raise RuntimeError("Opened document identity could not be verified")
            try:
                return self._metadata(*matches[0]), True
            except Exception as exc:
                # A human could have edited the newly opened document while
                # its inspection was running. Never discard a dirty document.
                if not bool(_safe_attr(opened, 'Dirty', True)):
                    opened.Close()
                    raise
                raise RuntimeError(f'OPEN_DOCUMENT_LEFT_OPEN: newly opened document is dirty; inspect it before closing: {exc}') from exc

        metadata, opened_new = self._call(open_or_attach)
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
