# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Document attachment, saves, history and explicit detach."""
from __future__ import annotations

import os
from pathlib import Path

from .common import ToolResult, _error, _file_receipt, _validated_destination, session_manager


def list_open_documents() -> ToolResult:
    """List open CorelDRAW documents before choosing one for a live-edit session."""
    try:
        docs = session_manager.list_documents()
        return ToolResult.ok(f"Found {len(docs)} open document(s)", documents=docs)
    except Exception as exc:
        return _error(exc)


def attach_active_document() -> ToolResult:
    """Attach to the document currently active in CorelDRAW; never creates or opens a document."""
    try:
        session = session_manager.attach_active("edit_active")
        return ToolResult.ok("Attached to the active CorelDRAW document", **session.public())
    except Exception as exc:
        return _error(exc, "ATTACH_FAILED")


def attach_open_document(name_or_path: str) -> ToolResult:
    """Attach to a specifically named document that is already open in CorelDRAW."""
    try:
        session = session_manager.attach_by_name(name_or_path, "edit_file")
        return ToolResult.ok("Attached to the requested CorelDRAW document", **session.public())
    except Exception as exc:
        return _error(exc, "ATTACH_FAILED")


def open_existing_document(path: str) -> ToolResult:
    """Open and bind an existing absolute CDR path, or reuse its open document.

    The file is not edited or saved by this call. For a protected source, save
    the opened document to a new path before making changes. If opening times out,
    inspect list_open_documents before trying again.
    """
    try:
        session, opened_new = session_manager.open_file(path)
        return ToolResult.ok('Opened or attached the existing CorelDRAW document',
                             opened_new=opened_new, **session.public())
    except Exception as exc:
        return _error(exc, 'OPEN_DOCUMENT_FAILED')


def create_new_document(width_mm: float, height_mm: float) -> ToolResult:
    """Explicitly create a blank CorelDRAW document and return its create_new session."""
    try:
        session = session_manager.create_new(width_mm, height_mm)
        return ToolResult.ok("Created a new CorelDRAW document", **session.public())
    except Exception as exc:
        return _error(exc, "CREATE_DOCUMENT_FAILED")


def undo_last_edit(session_id: str) -> ToolResult:
    """Undo the latest CorelDRAW command group in the attached document."""
    try:
        session_manager.undo(session_id)
        session = session_manager.get(session_id)
        return ToolResult.ok("Undid the last CorelDRAW edit", revision=session.revision, session=session.public())
    except Exception as exc:
        return _error(exc, "UNDO_FAILED")


def redo_last_edit(session_id: str) -> ToolResult:
    """Redo the latest undone CorelDRAW command group in the attached document."""
    try:
        payload=session_manager.undo(session_id, redo=True)
        session = session_manager.get(session_id)
        return ToolResult.ok("Redid the last CorelDRAW edit", revision=session.revision, session=session.public(),
                             history=payload.get('result'))
    except Exception as exc:
        return _error(exc, "REDO_FAILED")


def close_bound_document(session_id: str, expected_revision: int) -> ToolResult:
    """Close the exact bound document only when saved and unchanged since inspection.

    Unsaved changes are rejected. Save explicitly first. The document's other
    bound sessions expire too. On timeout, list_open_documents before retrying.
    """
    try:
        return ToolResult.ok('Closed the saved bound CorelDRAW document',
            **session_manager.close(session_id,expected_revision=expected_revision))
    except Exception as exc:return _error(exc,'CLOSE_DOCUMENT_FAILED')


def save_current_document(session_id: str) -> ToolResult:
    """Save to the document's existing path; never performs Save As or invents a filename."""
    try:
        def _save(doc):
            folder = str(getattr(doc, "FilePath", "") or "")
            name = str(getattr(doc, "FileName", "") or "")
            if not folder or not name:
                raise RuntimeError("DOCUMENT_HAS_NO_PATH: use save_document_as for this new document")
            doc.Save()
            return _file_receipt(Path(folder) / name)

        payload = session_manager.execute(session_id, _save, mode="persist")
        return ToolResult.ok("Saved the current CorelDRAW document", **payload)
    except Exception as exc:
        code = "DOCUMENT_HAS_NO_PATH" if "DOCUMENT_HAS_NO_PATH" in str(exc) else "SAVE_FAILED"
        return _error(exc, code)


def save_document_as(session_id: str, destination_path: str, overwrite: bool = False) -> ToolResult:
    """Explicitly save the attached document to a new absolute .cdr path."""
    try:
        path = _validated_destination(
            destination_path,
            suffixes={".cdr"},
            overwrite=overwrite,
        )

        def _save_as(doc):
            for opened in doc.Application.Documents:
                if str(opened.FullFileName) and Path(str(opened.FullFileName)).resolve() == path and opened._oleobj_ != doc._oleobj_:
                    raise RuntimeError("Save As destination is already open in a different native document")
            path.parent.mkdir(parents=True, exist_ok=True)
            options = doc.Application.CreateStructSaveAsOptions()
            options.Overwrite = overwrite
            doc.SaveAs(str(path), options)
            return _file_receipt(path)

        payload = session_manager.execute(session_id, _save_as, mode="persist")
        session = session_manager.get(session_id)
        session.file_path = os.path.normcase(os.path.abspath(str(path)))
        session.document_name = path.name
        payload["session"] = session.public()
        return ToolResult.ok("Saved the CorelDRAW document to a new path", **payload)
    except Exception as exc:
        return _error(exc, "SAVE_AS_FAILED")


def bind_document_page(session_id: str, page_index: int) -> ToolResult:
    """Explicitly bind a session to a page; switching the UI alone never retargets edits."""
    try:
        return ToolResult.ok("Bound target page", **session_manager.bind_page(session_id, page_index))
    except Exception as exc:
        return _error(exc)


def detach_document(session_id: str) -> ToolResult:
    """End an MCP document session without closing or saving the CorelDRAW document."""
    try:
        session_manager.get(session_id)
        session_manager.detach(session_id)
        return ToolResult.ok("Detached the live-edit session; CorelDRAW remains open")
    except Exception as exc:
        return _error(exc, "SESSION_NOT_FOUND")
