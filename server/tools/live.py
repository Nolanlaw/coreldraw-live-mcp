# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Compact, model-friendly MCP surface for safe live CorelDRAW editing."""

from __future__ import annotations

import os
import hashlib
import shutil
import tempfile
from pathlib import Path
from typing import Any
from typing import Literal

from core.models import ToolResult
from core.operations import apply_operations_raw, inspect_document_raw, prepare_operations, font_reports
from core.sessions import session_manager, semantic_document, _state_fingerprint
from core.connection import get_connection
from core.constants import SOURCE
from core.contracts import Operation, validate_batch, BATCH, Bounds
from core.journal import get_journal
from core.verification import differences, reopened_content, check_patch
from tools import export as export_tools


def _error(exc: Exception, code: str = "COREL_OPERATION_FAILED") -> ToolResult:
    text = str(exc)
    # A timeout is not evidence that a write did not occur.
    retryable = False
    if "Revision conflict" in text or "changed outside this MCP session" in text:
        code = "REVISION_CONFLICT"
    elif "no longer open" in text:
        code = "DOCUMENT_CLOSED"
    elif "Unknown or expired" in text:
        code = "SESSION_NOT_FOUND"
    return ToolResult.fail(text, code=code, retryable=retryable)


def _validated_destination(
    destination_path: str,
    *,
    suffixes: set[str],
    overwrite: bool,
) -> Path:
    path = Path(destination_path).expanduser()
    if not path.is_absolute():
        raise ValueError("destination_path must be absolute")
    path = path.resolve(strict=False)
    if path.suffix.lower() not in suffixes:
        raise ValueError(f"destination_path must end with one of: {', '.join(sorted(suffixes))}")
    output_root = os.environ.get("COREL_OUTPUT_ROOT", "").strip()
    if output_root:
        root = Path(output_root).expanduser().resolve(strict=False)
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise PermissionError(f"Destination is outside COREL_OUTPUT_ROOT: {root}") from exc
    if path.exists() and not overwrite:
        raise FileExistsError(f"Destination already exists: {path}")
    return path


def corel_status() -> ToolResult:
    """Return CorelDRAW connection health and all currently open documents."""
    try:
        docs = session_manager.list_documents()
        connection = get_connection()
        return ToolResult.ok("CorelDRAW is connected", connected=True, documents=docs,
                             version=connection.status.version, instance_id=connection.status.instance_id,
                             constants=SOURCE)
    except Exception as exc:
        return _error(exc, "COREL_NOT_CONNECTED")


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


def inspect_document(
    session_id: str,
    page_index: int = 0,
    include_shapes: bool = True,
    max_shapes: int = 500,
) -> ToolResult:
    """Inspect the exact session document using top-left millimetre coordinates and stable shape IDs."""
    try:
        payload = session_manager.execute(
            session_id,
            lambda doc: inspect_document_raw(doc, page_index, include_shapes, max_shapes, curve_detail=False),
            refresh_fingerprint=True,
            timeout=300.0,
        )
        return ToolResult.ok("Document inspection complete", **payload)
    except Exception as exc:
        return _error(exc, "INSPECTION_FAILED")


def inspect_objects(session_id: str, shape_ids: list[str] | None = None,
                    text_query: str | None = None, max_shapes: int = 50,
                    include_curve_geometry: bool = False, use_selection: bool = False,
                    region_mm: Bounds | None = None) -> ToolResult:
    """Find nested objects by stable IDs or text. Read only requested payloads.

    use_selection reads the bound document's actual native SelectionRange.
    region_mm returns objects whose page-relative bounds intersect that rectangle.
    Empty selection returns no objects; it never expands to the whole document.
    Full-document preservation checks still run. Request detailed nodes only for
    curves you intend to edit; ordinary inspection returns complete native
    geometry signatures instead of sending every coastline vertex to a model.
    """
    try:
        if not 1 <= max_shapes <= 500:
            raise ValueError('max_shapes must be between 1 and 500')
        region = Bounds.model_validate(region_mm).model_dump() if region_mm is not None else None
        def scoped(doc):
            ids = set(shape_ids) if shape_ids is not None else None
            if use_selection:
                selected = {str(shape.StaticID) for shape in doc.SelectionRange}
                ids = selected if ids is None else ids & selected
            value = inspect_document_raw(doc, max_shapes=max_shapes, shape_ids=ids,
                text_query=text_query, curve_detail=include_curve_geometry, region_mm=region)
            if use_selection or region is not None:
                value['scope'] = {'native_selection': use_selection, 'region_mm': region,
                                  'shape_ids': sorted(ids) if ids is not None else None}
            return value
        payload = session_manager.execute(session_id, scoped,
            refresh_fingerprint=True, timeout=300.0)
        return ToolResult.ok('Scoped inspection complete', **payload)
    except Exception as exc:
        return _error(exc, 'INSPECTION_FAILED')


def apply_operations(
    session_id: str,
    expected_revision: int,
    label: str,
    operations: list[Operation],
    request_id: str,
    page_id: str | None = None,
    allowed_changes: list[dict[str, Any]] | None = None,
    timeout_seconds: float = 300.0,
    response_scope: Literal['changed', 'document'] = 'changed',
    record_process: bool | None = None,
) -> ToolResult:
    """Apply a typed, verified batch in page-relative mm. Keep request_id stable on retries.

    A timeout returns OUTCOME_UNKNOWN; query get_operation_status and never
    submit the same edit with a new ID merely because its reply was delayed.
    """
    try:
        session = session_manager.get(session_id)
        if not 0 < timeout_seconds <= 300:
            raise ValueError("timeout_seconds must be positive and at most 300")
        operations = validate_batch(operations)
        body = {"session_id": session_id, "page_id": page_id or session.page_id,
                "expected_revision": expected_revision, "label": label,
                "operations": operations, "allowed_changes": allowed_changes}
        journal = get_journal()
        progress = {"phase": "queued"}
        row, fresh = journal.claim(request_id, body)
        if not fresh:
            if row["status"] == "committed":
                return ToolResult.ok("Request already committed; no second write", request_id=request_id,
                                     deduplicated=True, **row["result"])
            return ToolResult.fail(f"Request has status {row['status']}; inspect its receipt before continuing",
                                   code="REQUEST_ALREADY_RECORDED", details={"request_id": request_id, "status": row["status"]})

        def preflight(doc):
            progress["phase"] = "preflight"
            if page_id is not None and page_id != session.page_id:
                raise RuntimeError("PAGE_CONFLICT: the request targets a different bound page")
            prepare_operations(doc, operations)

        def apply(doc, before_document):
            progress["phase"] = "before_readback"
            before = {**before_document['pages'][session.page_index-1],
                      'native_unit':before_document['unit'],
                      'reference_point':before_document['reference_point']}
            fonts = font_reports(doc, operations)
            progress["phase"] = "native_operations"
            def completed(item, total):
                progress.update(completed=item['index'] + 1, total=total,
                                object_name=item.get('name') or item.get('shape_id') or item['op'])
                journal.set(request_id, 'running', {'progress': dict(progress), 'label': label})

            results = apply_operations_raw(doc, operations, on_operation=completed)
            progress["phase"] = "after_readback"
            progress["operations"] = results
            after = inspect_document_raw(doc, max_shapes=100000, curve_detail=False)
            progress["phase"] = "preservation_check"
            # A standalone append changes the page set, rather than existing objects.
            if operations[0]["op"] in {"append_page", "page.append", "page.add", "add_page"}:
                preservation = {"page_appended": True}
            else:
                preservation = check_patch(before, after, operations, results, allowed_changes)
            changed_ids = {item.get('shape_id') for item in results}
            response_after = after if response_scope == 'document' else {
                **{key:value for key,value in after.items() if key != 'shapes'},
                'shapes':[shape for shape in after['shapes'] if shape['shape_id'] in changed_ids],
                'response_scope':'changed', 'total_objects_verified':len(after['shapes'])}
            return {"operations": results, "preservation": preservation, "after": response_after, "font_reports": fonts}

        payload = session_manager.execute(
            session_id,
            apply,
            mutation=True,
            with_before_snapshot=True,
            expected_revision=expected_revision,
            label=label or "AI edit",
            preflight=preflight,
            timeout=timeout_seconds,
            on_start=lambda: journal.set(request_id, "running"),
            on_complete=lambda value: journal.set(request_id, "committed", value),
            on_error=lambda exc: journal.set(request_id,
                "recovery_required" if "RECOVERY_REQUIRED" in str(exc) else "rejected_or_rolled_back",
                {"error": str(exc), "progress": progress}),
        )
        result = ToolResult.ok(f"Verified {len(operations)} operation(s)", request_id=request_id, **payload)
        result.warnings = [report for report in payload["result"]["font_reports"] if report.get("requires_native_preview")]
        if record_process is True or (record_process is None and session.display_mode != 'quick'):
            capture = render_preview(session_id, width_px=1440, request_id=request_id, include_vector=True)
            if capture.success:
                result.data['preview'] = get_journal().get(request_id)['result']['preview']
            else:
                result.warnings.append({'process_capture_failed': capture.error,
                                        'native_edit_committed': True, 'do_not_resubmit': True})
        return result
    except Exception as exc:
        if "timed out" in str(exc).lower():
            get_journal().pending(request_id)
            return ToolResult.fail(str(exc), code="OUTCOME_UNKNOWN", retryable=False,
                                   details={"request_id": request_id, "next_tool": "get_operation_status"})
        return _error(exc)


def get_operation_status(request_id: str) -> ToolResult:
    """Read a durable request receipt immediately, even while COM is still busy."""
    try:
        row = get_journal().get(request_id)
        return ToolResult.ok("Request receipt", request_id=request_id, status=row["status"],
                             updated=row["updated"], result=row["result"])
    except Exception as exc:
        return _error(exc)


def set_execution_paused(session_id: str, paused: bool) -> ToolResult:
    """Pause/resume subsequent batches. A currently executing native batch finishes first."""
    try:
        session = session_manager.get(session_id)
        if paused:
            session.paused = True
        else:
            # Human edits made during a pause must be read before resuming.
            session_manager.execute(session_id, lambda doc: None, refresh_fingerprint=True)
            session.paused = False
        return ToolResult.ok("Paused subsequent batches" if paused else "Resumed", **session.public())
    except Exception as exc:
        return _error(exc)


def get_execution_state(session_id: str | None = None, limit: int = 30) -> ToolResult:
    """Read session, progress, checkpoint and receipt metadata without waiting for COM.

    Session fingerprints describe the last confirmed read. Inspect/resume reads
    the actual document before another mutation. Only committed rows are replayable.
    """
    try:
        journal = get_journal()
        all_sessions = session_manager.list_sessions()
        sessions = all_sessions
        if session_id:
            session_manager.get(session_id)
            sessions = [item for item in sessions if item['session_id'] == session_id]
        history = []
        for row in journal.history(session_id, limit):
            payload = row.get('result') or {}
            history.append({'request_id': row['id'], 'status': row['status'],
                'sequence': row.get('sequence'), 'updated': row['updated'],
                'label': row['body'].get('label', row['body'].get('kind', '操作')),
                'operation_count': len(row['body'].get('operations', [])),
                'progress': payload.get('progress'), 'error': payload.get('error'),
                'preview': bool(payload.get('preview')),
                'replayable': row['status'] == 'committed' and bool(payload.get('preview'))})
        return ToolResult.ok('Execution metadata', sessions=sessions, all_sessions=all_sessions,
            recorded_sessions=journal.recorded_sessions(), history=history,
            checkpoints=journal.checkpoints(session_id, session_manager.get(session_id).file_path) if session_id else [],
            native_state='last_confirmed_read', replay_only_committed=True)
    except Exception as exc:
        return _error(exc)


def set_display_mode(session_id: str, mode: Literal['quick', 'objects', 'strokes']) -> ToolResult:
    """Select presentation and future snapshot capture; drawing geometry is unchanged.

    Objects/strokes capture verified native SVG+PNG after each committed batch.
    Stroke presentation follows saved command/object order, never inferred pen motion.
    """
    try:
        if mode not in {'quick', 'objects', 'strokes'}:
            raise ValueError('Unknown display mode')
        session = session_manager.get(session_id)
        session.display_mode = mode
        return ToolResult.ok('Display mode selected', **session.public())
    except Exception as exc:
        return _error(exc)


def export_process_replay(session_id: str, destination_path: str | None = None, overwrite: bool = False) -> ToolResult:
    """Build an offline HTML replay from committed previews, without touching Corel."""
    try:
        from core.replay import build_replay
        if destination_path is None:
            import uuid
            root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
            destination_path = str(root / 'process' / ('replay-' + uuid.uuid4().hex + '.html'))
        path = _validated_destination(destination_path, suffixes={".html"}, overwrite=overwrite)
        result = build_replay(get_journal().committed(session_id), path)
        return ToolResult.ok("Exported offline replay", **result)
    except Exception as exc:
        return _error(exc)


def corel_capabilities(include_operation_schema: bool = False) -> ToolResult:
    """Return the installed host, current evidence boundary and typed operation contract."""
    connection = get_connection()
    return ToolResult.ok("Local capabilities", version=connection.status.version,
        instance_id=connection.status.instance_id, constants=SOURCE,
        operations_schema=BATCH.json_schema() if include_operation_schema else None,
        checkpoint="saved_clean_document_only; native 2019 SaveAsCopy is not association-safe",
        evidence_path=str(Path(__file__).resolve().parents[2] / "evidence"),
        live_features=["open_cdr_by_path", "bound_document_and_page", "typed_native_curves", "local_preservation",
                       "bitmap_import_and_native_trace", "move_top_level_objects_between_layers",
                       "character_format_checked_during_text_edit", "two_shape_boolean_preserving_inputs",
                       "request_deduplication", "durable_status", "batch_pause"],
        limits=["CorelDRAW 2019 connector outline edits are rejected before mutation; default bound connectors are supported",
                "unknown native attributes are preserved by surgical edits but not fully serialized",
                "native bitmap trace creates curves, not editable text or geological interpretation; verify against the source image",
                "moving an object to another layer may change its visual stacking; inspect the preview",
                "visual quality and fonts require task-specific preview review"])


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
        session_manager.undo(session_id, redo=True)
        session = session_manager.get(session_id)
        return ToolResult.ok("Redid the last CorelDRAW edit", revision=session.revision, session=session.public())
    except Exception as exc:
        return _error(exc, "REDO_FAILED")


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

        payload = session_manager.execute(session_id, _save, mutation=False)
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

        payload = session_manager.execute(session_id, _save_as, mutation=False)
        session = session_manager.get(session_id)
        session.file_path = os.path.normcase(os.path.abspath(str(path)))
        session.document_name = path.name
        payload["session"] = session.public()
        return ToolResult.ok("Saved the CorelDRAW document to a new path", **payload)
    except Exception as exc:
        return _error(exc, "SAVE_AS_FAILED")


def _file_receipt(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"Expected a nonempty saved file: {path}")
    return {"path": str(path), "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def save_document_copy(session_id: str, destination_path: str | None = None, overwrite: bool = False) -> ToolResult:
    """Checkpoint a saved, clean CDR without changing its association; reopen and verify.

    Corel 2019 SaveAsCopy retargets the source. For this host, copy the saved
    native bytes instead. Dirty/unsaved documents fail before any write: call
    save_current_document/save_document_as explicitly first.
    """
    phase = {'phase': 'validate_destination'}
    try:
        if destination_path is None:
            import uuid
            root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
            destination_path = str(root / 'checkpoints' / (uuid.uuid4().hex + '.cdr'))
        path = _validated_destination(destination_path, suffixes={".cdr"}, overwrite=overwrite)

        def save(doc):
            phase['phase'] = 'source_readback'
            association = (str(doc.FilePath), str(doc.FileName))
            source = Path(str(doc.FullFileName))
            if bool(doc.Dirty) or not source.is_file():
                raise RuntimeError("CHECKPOINT_REQUIRES_SAVE: save the current native document explicitly first")
            if source.resolve() == path:
                raise ValueError("Checkpoint destination must differ from the associated source")
            for opened in doc.Application.Documents:
                if str(opened.FullFileName) and Path(str(opened.FullFileName)).resolve() == path:
                    raise RuntimeError("Checkpoint destination is open in CorelDRAW")
            path.parent.mkdir(parents=True, exist_ok=True)
            before = semantic_document(doc)
            phase['phase'] = 'copy_saved_bytes'
            original_hash = _file_receipt(source)["sha256"]
            descriptor, temporary = tempfile.mkstemp(prefix=".checkpoint-", suffix=".cdr", dir=path.parent)
            os.close(descriptor)
            temporary = Path(temporary)
            try:
                shutil.copyfile(source, temporary)
                if _file_receipt(temporary)["sha256"] != original_hash or _file_receipt(source)["sha256"] != original_hash:
                    raise RuntimeError("Source changed while creating the checkpoint")
                if path.exists() and not overwrite:
                    raise FileExistsError(path)
                if overwrite:
                    os.replace(temporary, path)
                else:
                    # Windows rename refuses an existing destination.
                    os.rename(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            phase['phase'] = 'open_checkpoint'
            reopened = doc.Application.OpenDocument(str(path))
            try:
                phase['phase'] = 'checkpoint_readback'
                delta = differences(reopened_content(before), reopened_content(semantic_document(reopened)))
                if delta:
                    raise RuntimeError(f"Checkpoint native reopen differs from source: {delta}")
            finally:
                phase['phase'] = 'close_checkpoint'
                reopened.Activate()
                reopened.Close()
                doc.Activate()
            phase['phase'] = 'verify_association'
            if association != (str(doc.FilePath), str(doc.FileName)):
                raise RuntimeError(f"SaveAsCopy association changed: {association!r} -> {(str(doc.FilePath), str(doc.FileName))!r}")
            return {**_file_receipt(path), "association_preserved": True,
                    "native_reopen_verified": True, "method": "verified_saved_native_bytes",
                    'source_path': str(source),
                    'content_fingerprint': _state_fingerprint(reopened_content(before))}

        payload = session_manager.execute(session_id, save)
        # Retain an immutable, content-addressed copy even when the caller later
        # overwrites its convenience path. A byte-identical copy shares reopen proof.
        receipt = payload['result']
        root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
        stored = root / 'checkpoints' / (receipt['sha256'] + '.cdr')
        stored.parent.mkdir(parents=True, exist_ok=True)
        if not stored.exists():
            with Path(receipt['path']).open('rb') as original, stored.open('xb') as target:
                shutil.copyfileobj(original, target)
        if _file_receipt(stored)['sha256'] != receipt['sha256']:
            raise RuntimeError('Immutable checkpoint storage differs from its native verification')
        checkpoint = get_journal().add_checkpoint(session_id,
            {**receipt, 'requested_path': receipt['path'], 'path': str(stored)})
        payload['result']['checkpoint_id'] = checkpoint['checkpoint_id']
        return ToolResult.ok("Saved a checkpoint copy", **payload)
    except Exception as exc:
        result = _error(exc, 'SAVE_COPY_FAILED')
        result.details = phase
        return result


def restore_checkpoint(session_id: str, checkpoint_id: str, request_id: str) -> ToolResult:
    """Open a verified checkpoint as a NEW bound working copy, retaining the source.

    Original documents, including unsaved human edits, are never overwritten or
    closed. Keep request_id stable; an unknown outcome must be queried before retry.
    """
    try:
        journal = get_journal()
        checkpoint = journal.checkpoint(checkpoint_id, session_id, session_manager.get(session_id).file_path)['receipt']
        body = {'session_id': session_id, 'kind': 'restore_checkpoint',
                'checkpoint_id': checkpoint_id, 'label': '恢复检查点到新工作副本'}
        row, fresh = journal.claim(request_id, body)
        if not fresh:
            if row['status'] == 'committed':
                return ToolResult.ok('Checkpoint already restored', deduplicated=True, **row['result'])
            return ToolResult.fail('Restore is already recorded; query get_operation_status',
                code='REQUEST_ALREADY_RECORDED', details={'request_id': request_id, 'status': row['status']})

        def restore(doc, before):
            source = Path(checkpoint['path'])
            if _file_receipt(source)['sha256'] != checkpoint['sha256']:
                raise RuntimeError('CHECKPOINT_CHANGED: checkpoint bytes no longer match its verified receipt')
            root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
            path = root / 'recovery' / ('restored-' + hashlib.sha256(request_id.encode()).hexdigest()[:24] + '.cdr')
            path = _validated_destination(str(path.resolve()), suffixes={'.cdr'}, overwrite=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            with source.open('rb') as original, path.open('xb') as target:
                shutil.copyfileobj(original, target)
            if _file_receipt(path)['sha256'] != checkpoint['sha256']:
                raise RuntimeError('Restored copy bytes differ from the selected checkpoint')
            restored = doc.Application.OpenDocument(str(path))
            doc.Activate()
            observed = semantic_document(restored)
            if _state_fingerprint(reopened_content(observed)) != checkpoint['content_fingerprint']:
                raise RuntimeError('CHECKPOINT_NATIVE_MISMATCH: original is retained; inspect the new working copy')
            if differences(before, semantic_document(doc)):
                raise RuntimeError('SOURCE_CHANGED_DURING_RESTORE: inspect source; it has not been overwritten')
            metadata = session_manager._metadata(restored, int(doc.Application.Documents.Count))
            session = session_manager._register(metadata, 'duplicate_then_edit')
            restored.Activate()
            return {**_file_receipt(path), 'new_session': session.public(),
                    'original_retained': True, 'native_reopen_verified': True,
                    'source_unchanged': True, 'checkpoint_id': checkpoint_id}

        payload = session_manager.execute(session_id, restore, with_before_snapshot=True,
            on_start=lambda: journal.set(request_id, 'running'),
            on_complete=lambda value: journal.set(request_id, 'committed', value),
            on_error=lambda exc: journal.set(request_id, 'rejected_or_rolled_back', {'error': str(exc)}))
        return ToolResult.ok('Restored selected checkpoint to a new working copy', **payload)
    except Exception as exc:
        if 'timed out' in str(exc).lower():
            get_journal().pending(request_id)
            return ToolResult.fail(str(exc), code='OUTCOME_UNKNOWN', retryable=False,
                                   details={'request_id': request_id, 'next_tool': 'get_operation_status'})
        return _error(exc, 'RESTORE_FAILED')


def bind_document_page(session_id: str, page_index: int) -> ToolResult:
    """Explicitly bind a session to a page; switching the UI alone never retargets edits."""
    try:
        return ToolResult.ok("Bound target page", **session_manager.bind_page(session_id, page_index))
    except Exception as exc:
        return _error(exc)


def render_preview(
    session_id: str,
    destination_path: str | None = None,
    width_px: int = 800,
    overwrite: bool = False,
    request_id: str | None = None,
    include_vector: bool = False,
) -> ToolResult:
    """Render the attached document page to a PNG without saving or changing the CDR file."""
    try:
        if destination_path is None:
            root = Path(os.environ.get('COREL_OUTPUT_ROOT', str(Path(__file__).resolve().parents[2] / 'output')))
            import uuid
            destination_path = str(root / 'process' / (uuid.uuid4().hex + '.png'))
        path = _validated_destination(
            destination_path,
            suffixes={".png"},
            overwrite=overwrite,
        )

        def _preview(doc):
            result = export_tools.export_preview_png(str(path), width_px=width_px)
            if not result.success:
                raise RuntimeError(result.error or "Preview export failed")
            receipt = _file_receipt(path)
            if include_vector:
                vector_path = path.with_suffix('.svg')
                if vector_path.exists() and not overwrite:
                    raise FileExistsError(vector_path)
                vector = export_tools.export_svg(str(vector_path))
                if not vector.success:
                    raise RuntimeError(vector.error or 'Native vector snapshot failed')
                receipt['vector'] = _file_receipt(vector_path)
                receipt['vector']['provenance'] = 'native_export_after_confirmed_batch'
            return {**(result.data or {}), **receipt}

        payload = session_manager.execute(
            session_id,
            _preview,
            mutation=False,
            timeout=300.0,
        )
        if payload["verification"]["before"] != payload["verification"]["after"]:
            raise RuntimeError("PREVIEW_CHANGED_NATIVE_STATE: inspect the document before continuing")
        if request_id:
            get_journal().attach_preview(request_id, payload["verification"]["after"], payload['result'])
        return ToolResult.ok("Rendered a preview of the live document", **payload)
    except Exception as exc:
        return _error(exc, "PREVIEW_FAILED")


def view_document(session_id: str, width_px: int = 1000, region_mm: dict[str, float] | None = None):
    """Return a bound page as MCP PNG content plus readback metadata; no CDR save.

    Adapted from Anhfurev/coreldraw-mcp's Apache-2.0 inline-image approach.
    Target binding, export and unchanged-state verification use this bridge.
    """
    import base64
    from mcp.types import ImageContent, TextContent

    if not 256 <= width_px <= 2400:
        raise ValueError("width_px must be between 256 and 2400")

    def capture(doc):
        output = Path(os.environ.get("COREL_OUTPUT_ROOT", str(Path(__file__).resolve().parents[2] / "output")))
        output.mkdir(parents=True, exist_ok=True)
        descriptor, filename = tempfile.mkstemp(prefix=".view-", suffix=".png", dir=output)
        os.close(descriptor)
        path = Path(filename)
        try:
            result = export_tools.export_preview_png(str(path), width_px=width_px, region_mm=region_mm)
            if not result.success:
                raise RuntimeError(result.error or "Native preview export failed")
            data = path.read_bytes()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError("Native preview is not a PNG")
            return {"image_bytes": data, "image_sha256": hashlib.sha256(data).hexdigest(),
                    "dimensions": {key: value for key, value in (result.data or {}).items()
                                   if key in {"actual_width_px", "actual_height_px", "dpi", "region_mm"}}}
        finally:
            path.unlink(missing_ok=True)

    payload = session_manager.execute(session_id, capture, mutation=False, timeout=300.0)
    if payload["verification"]["before"] != payload["verification"]["after"]:
        raise RuntimeError("PREVIEW_CHANGED_NATIVE_STATE: inspect the document before continuing")
    data = payload["result"].pop("image_bytes")
    metadata = ToolResult.ok("Verified bound page preview", **payload)
    return [TextContent(type="text", text=metadata.model_dump_json()),
            ImageContent(type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png")]


def export_document(
    session_id: str,
    format: str,
    destination_path: str,
    dpi: int = 300,
    overwrite: bool = False,
) -> ToolResult:
    """Export the attached document as pdf, dxf, svg, png, or jpeg without changing its CDR path."""
    try:
        fmt = format.strip().lower()
        allowed = {"pdf", "dxf", "svg", "png", "jpeg", "jpg"}
        if fmt not in allowed:
            raise ValueError(f"Unsupported export format: {fmt}")
        expected_suffix = ".jpg" if fmt == "jpg" else f".{fmt}"
        accepted_suffixes = {expected_suffix}
        if fmt in {"jpeg", "jpg"}:
            accepted_suffixes = {".jpg", ".jpeg"}
        path = _validated_destination(
            destination_path,
            suffixes=accepted_suffixes,
            overwrite=overwrite,
        )

        def _export(doc):
            if fmt == "pdf":
                result = export_tools.export_pdf(str(path))
            elif fmt == "dxf":
                result = export_tools.export_dxf(str(path))
            elif fmt == "svg":
                result = export_tools.export_svg(str(path))
            elif fmt == "png":
                result = export_tools.export_png(str(path), dpi=dpi)
            else:
                result = export_tools.export_jpeg(str(path), dpi=dpi)
            if not result.success:
                raise RuntimeError(result.error or f"{fmt} export failed")
            return result.data or {"path": str(path), "format": fmt}

        payload = session_manager.execute(
            session_id,
            _export,
            mutation=False,
            timeout=300.0,
        )
        if payload["verification"]["before"] != payload["verification"]["after"]:
            raise RuntimeError("EXPORT_CHANGED_NATIVE_STATE: inspect the document before continuing")
        return ToolResult.ok(f"Exported the live document as {fmt}", **payload)
    except Exception as exc:
        return _error(exc, "EXPORT_FAILED")


def detach_document(session_id: str) -> ToolResult:
    """End an MCP document session without closing or saving the CorelDRAW document."""
    try:
        session_manager.get(session_id)
        session_manager.detach(session_id)
        return ToolResult.ok("Detached the live-edit session; CorelDRAW remains open")
    except Exception as exc:
        return _error(exc, "SESSION_NOT_FOUND")
