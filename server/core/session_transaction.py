# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""One STA execution with independent preflight, action, verification and receipt."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional

from core.connection import get_connection
from core.native_identity import _same_native
from core.session_snapshot import (
    OperationMode, DocumentSession, _document_fingerprint, _state_fingerprint, semantic_document,
)
from core.spatial_index import MIN_INDEX_SHAPES


class _CommandGroup:
    """Own one native undo step. Neither End nor cleanup may be retried."""

    def __init__(self):
        self.state: Literal["none", "opening", "open", "closing", "closed", "unknown"] = "none"
        self.action_failed = False
        self.cleanup_errors = []

    def run(self, doc, app, label, action):
        optimization = app.Optimization
        self.state = "opening"
        try:
            doc.BeginCommandGroup(label[:120])
        except BaseException as exc:
            self.state = "unknown"
            self.cleanup_errors.append(f"BeginCommandGroup: {exc}")
            raise
        self.state = "open"
        try:
            app.Optimization = True
            value = action()
        except BaseException:
            self.action_failed = True
            raise
        finally:
            self.state = "closing"
            try:
                doc.EndCommandGroup()
                self.state = "closed"
            except Exception as exc:
                self.state = "unknown"
                self.cleanup_errors.append(f"EndCommandGroup: {exc}")
            finally:
                try:
                    app.Optimization = optimization
                except Exception as exc:
                    self.cleanup_errors.append(f"Optimization: {exc}")
                try:
                    app.Refresh()
                except Exception as exc:
                    self.cleanup_errors.append(f"Refresh: {exc}")
        if self.cleanup_errors:
            raise RuntimeError(", ".join(self.cleanup_errors))
        return value


@dataclass
class _Execution:
    manager: Any
    session: DocumentSession
    action: Callable
    mode: OperationMode
    label: str
    with_snapshot: bool
    refresh: bool
    indexed: bool
    changes_pages: bool
    postflight: Callable | None
    group: _CommandGroup = field(default_factory=_CommandGroup)
    abandoned: bool = False
    validating: bool = False
    before_state: dict | None = None
    after_state: dict | None = None
    index: Any = None

    def prepare(self, page_id, generation, expected_revision, preflight, use_snapshot):
        mgr, session = self.manager, self.session
        if self.mode != "read":
            mgr.invalidate_snapshot(session.session_id)
        if ((page_id is not None and page_id != session.page_id) or
                (generation is not None and generation != session.binding_generation)):
            raise RuntimeError("PAGE_CONFLICT: the bound page changed while this request was queued")
        self.doc = doc = mgr._resolve_document(session)
        if self.mode != "read":
            mgr._invalidate_document(session, doc)
        mgr._guard(session, doc, self.mode)
        if expected_revision is not None and expected_revision != session.revision:
            raise RuntimeError(f"Revision conflict: expected {expected_revision}, current {session.revision}")
        self.page = mgr._resolve_page(session, doc)
        self.before_binding = {"page_id": session.page_id, "page_index": int(self.page.Index)}
        if self.changes_pages:
            self.original_pages = tuple(doc.Pages)
        if self.with_snapshot:
            self.before_state = semantic_document(doc)
            self.before = _state_fingerprint(self.before_state)
        else:
            self.before = _document_fingerprint(doc)
        if session.fingerprint and self.before != session.fingerprint:
            if self.mode == "read":
                mgr._invalidate_document(session, doc)
            if self.mode == "edit":
                raise RuntimeError("Document changed outside this MCP session. Inspect it again before applying changes.")
        doc.Activate()
        self.page.Activate()
        if preflight is not None:
            if use_snapshot:
                preflight(doc, self.before_state)
            else:
                preflight(doc)
        if self.indexed and sum(len(p["shapes"]) for p in self.before_state["pages"]) >= MIN_INDEX_SHAPES:
            self.index = mgr._snapshot_cache.index_for_read(session, self.before_state, self.before)

    def check(self, *, document_only=False):
        self.manager._verify_binding(self.session, self.doc, None if document_only else self.page)

    def invoke(self):
        # BeginCommandGroup and setting Optimization can both re-enter the host.
        if self.mode == "edit":
            self.check()
        if self.indexed:
            return self.action(self.doc, self.before_state, self.index)
        if self.with_snapshot:
            return self.action(self.doc, self.before_state)
        return self.action(self.doc)

    def rebind(self, value):
        self.check(document_only=True)
        operation = value["operations"][0]
        order = operation["page_order"]
        position = operation["bound_page_index"]
        previous = self.before_binding["page_index"]
        deleted = operation["op"] == "page.delete" and previous not in order
        # Only deletion of the bound page permits a different survivor. It
        # must still be the original native object designated by the plan.
        expected = self.original_pages[order[position - 1] - 1] if deleted else self.page
        if not _same_native(self.doc.Pages.Item(position), expected):
            raise RuntimeError("Page identity changed during the page operation")
        self.manager._transaction_page(self.session, self.doc, {
            "page_id": uuid.uuid4().hex if deleted else self.session.page_id,
            "page_index": position})
        self.page = expected

    def verify(self, value):
        if self.changes_pages:
            self.rebind(value)
        elif self.mode == "history":
            # Owned page history may restore a previously deleted native page.
            self.page = self.manager._pages.get(self.session.page_id, self.page)
        self.check()
        if self.postflight is not None or (self.mode == "read" and self.refresh):
            self.after_state = semantic_document(self.doc)
            self.after = _state_fingerprint(self.after_state)
        else:
            self.after = _document_fingerprint(self.doc)
        if self.postflight is not None:
            self.validating = True
            value = self.postflight(self.doc, self.before_state, self.after_state, value)
            self.validating = False
        self.check()
        return value

    def commit_edit(self, value):
        session = self.session
        batch = {"before": self.before, "after": self.after, "label": self.label}
        if self.changes_pages:
            batch.update(before_binding=self.before_binding, after_binding={
                "page_id": session.page_id, "page_index": session.page_index},
                before_state=self.before_state, after_state=self.after_state)
            page_action = value["operations"][0]
            if page_action["op"] in {"page.move", "page.reorder"}:
                batch["page_replay_order"] = list(page_action["page_order"])
        if self.postflight is not None and any(s.get("native_type") == 14
                for state in (self.before_state, self.after_state)
                for p in state.get("pages", []) for s in p.get("shapes", [])):
            batch.update(before_state=self.before_state, after_state=self.after_state)
        self.manager._undo[session.session_id].append(batch)
        self.manager._redo[session.session_id].clear()
        session.revision += 1
        session.fingerprint = self.after

    def commit(self, value):
        session = self.session
        if self.mode == "edit":
            self.commit_edit(value)
        elif self.mode == "read":
            if self.before != self.after:
                self.manager._invalidate_document(session, self.doc)
                if self.refresh:
                    raise RuntimeError("READ_CHANGED_NATIVE_STATE: inspect the document again")
        elif self.refresh:
            session.fingerprint = self.after
        public = session.public()
        if self.mode == "read" and self.refresh:
            public["fingerprint"] = self.after
        return {"result": value, "verification": {"before": self.before, "after": self.after,
                "command_group_closed": self.group.state == "closed"}, "revision": session.revision,
                "session": public}

    def rollback(self):
        self.check(document_only=self.changes_pages)
        self.doc.Undo()
        if self.changes_pages:
            self.manager._transaction_page(self.session, self.doc, self.before_binding)
            self.page = self.manager._pages[self.session.page_id]
        self.check()
        if _document_fingerprint(self.doc) != self.before:
            raise RuntimeError("Undo did not restore the before fingerprint")
        self.check()

    def handle_failure(self, exc):
        group = self.group
        errors = list(group.cleanup_errors)
        if group.state == "closed":
            self.manager._redo.get(self.session.session_id, []).clear()
            if group.action_failed or self.validating:
                try:
                    self.rollback()
                except Exception as rollback:
                    errors.append(f"Rollback failed: {rollback}")
            else:
                errors.append("closed group could not be verified")
        if errors or group.state == "unknown" or (self.session.recovery_required and self.mode == "history"):
            self.manager._mark_recovery(self.session, self.doc)
            details = ", ".join(reason for reason in errors if reason not in str(exc))
            suffix = f" ({details})" if details else ""
            raise RuntimeError(f"RECOVERY_REQUIRED after {exc}{suffix}") from exc

    def run(self):
        try:
            self.check()
            if self.mode == "edit":
                value = self.group.run(self.doc, get_connection().app, self.label, self.invoke)
            else:
                value = self.invoke()
            return self.commit(self.verify(value))
        except Exception as exc:
            self.handle_failure(exc)
            raise
        finally:
            if self.changes_pages or self.group.state == "closed":
                self.manager._prune_pages()

    def finish(self, result, on_complete):
        if on_complete is not None:
            try:
                on_complete(result)
            except Exception as exc:
                if self.mode in {"edit", "history", "persist", "recovery"}:
                    self.manager._mark_recovery(self.session, self.doc)
                    raise RuntimeError(f"NATIVE_COMMITTED: RECOVERY_REQUIRED: {exc}") from exc
                raise
        if self.mode == "read" and self.refresh:
            session = self.session
            session.fingerprint = self.after
            with self.manager._lock:
                if (not self.abandoned and not session.paused and self.postflight is None
                        and self.manager._sessions.get(session.session_id) is session):
                    self.manager._snapshot_cache.store(session, self.after_state, self.index)
        return result


class SessionTransaction:
    def execute(self, session_id, action: Callable[[Any], Any], *, mutation=False,
                mode: OperationMode | None = None, frozen_page_id=None, binding_generation=None,
                expected_revision: Optional[int] = None, label="AI edit",
                refresh_fingerprint=False, timeout=None, preflight=None,
                on_start=None, on_complete=None, on_error=None, with_before_snapshot=False,
                postflight=None,preflight_uses_snapshot=False,changes_pages=False,
                indexed_snapshot=False):
        if mode is None:
            mode = "edit" if mutation else "read"
        if mode not in {"read", "edit", "history", "persist", "recovery", "close"} or (mutation and mode != "edit"):
            raise ValueError("Invalid operation mode for this mutation")
        if postflight is not None and not with_before_snapshot:
            raise ValueError('Postflight requires complete before/after snapshots')
        if preflight_uses_snapshot and not with_before_snapshot:
            raise ValueError('Snapshot preflight requires a complete before snapshot')
        if indexed_snapshot and not (mode == "read" and with_before_snapshot and refresh_fingerprint):
            raise ValueError("An indexed read requires a complete verified read-only snapshot")
        session = self.get(session_id)
        tx = _Execution(self, session, action, mode, label, with_before_snapshot,
                        refresh_fingerprint, indexed_snapshot, changes_pages, postflight)

        def tracked_execute():
            try:
                if on_start is not None:
                    on_start()
                tx.prepare(frozen_page_id, binding_generation, expected_revision, preflight, preflight_uses_snapshot)
                result = tx.run()
            except Exception as exc:
                self.invalidate_snapshot(session_id)
                if on_error is not None:
                    try:
                        on_error(exc)
                    except Exception as record_error:
                        raise RuntimeError(f"{exc} (failure receipt unavailable: {record_error})") from exc
                raise
            return tx.finish(result, on_complete)

        try:
            return self._call(tracked_execute, timeout=timeout, idempotent=False)
        except Exception:
            with self._lock:
                tx.abandoned = True
                self.invalidate_snapshot(session_id)
            raise
