# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Verified checkpoint publication and recovery to a distinct native document."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from core.native_identity import _same_native
from core.session_snapshot import _full_path
from core.sessions import _state_fingerprint, semantic_document
from core.verification import differences, reopened_content
from .common import (
    ToolResult, _Request, _data_root, _error, _file_receipt, _publish_copy, _validated_destination, get_journal, session_manager,
)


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
            root = _data_root()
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
                if _file_receipt(temporary)["sha256"] != original_hash:
                    raise RuntimeError("Source changed while creating the checkpoint")
                phase["phase"] = "open_checkpoint"
                existing = [doc, *doc.Application.Documents]
                reopened = doc.Application.OpenDocument(str(temporary))
                if (any(_same_native(reopened, item) for item in existing)
                        or Path(str(reopened.FullFileName)).resolve() != temporary.resolve()):
                    raise RuntimeError("Checkpoint reopen did not return the staged document")
                try:
                    phase["phase"] = "checkpoint_readback"
                    delta = differences(reopened_content(before), reopened_content(semantic_document(reopened)))
                    if delta:
                        raise RuntimeError(f"Checkpoint native reopen differs from source: {delta}")
                    phase["phase"] = "close_checkpoint"
                finally:
                    try:
                        reopened.Activate()
                        reopened.Close()
                    finally:
                        doc.Activate()
                phase["phase"] = "verify_association"
                if association != (str(doc.FilePath), str(doc.FileName)):
                    raise RuntimeError("Source association changed during checkpoint verification")
                if (bool(doc.Dirty) or _file_receipt(source)["sha256"] != original_hash or
                        _file_receipt(temporary)["sha256"] != original_hash):
                    raise RuntimeError("Source or staged bytes changed during checkpoint verification")

                # Register a separate immutable copy first. No failed proof or
                # journal write may replace the user's last convenience copy.
                phase["phase"] = "store_checkpoint"
                root = _data_root()
                stored = root / "checkpoints" / (original_hash + ".cdr")
                stored.parent.mkdir(parents=True, exist_ok=True)
                if not stored.exists():
                    with tempfile.NamedTemporaryFile(dir=stored.parent, delete=False) as pending:
                        staging = Path(pending.name)
                    try:
                        shutil.copyfile(temporary, staging)
                        if _file_receipt(staging)["sha256"] != original_hash:
                            raise RuntimeError("Immutable checkpoint staging differs from its verification")
                        try:
                            _publish_copy(staging, stored, overwrite=False)
                        except FileExistsError:
                            pass  # Another verified writer may have published the same hash.
                    finally:
                        staging.unlink(missing_ok=True)
                receipt = _file_receipt(stored)
                if receipt["sha256"] != original_hash:
                    raise RuntimeError("Immutable checkpoint storage differs from its native verification")
                receipt.update(association_preserved=True, native_reopen_verified=True,
                               method="verified_saved_native_bytes", source_path=str(source),
                               content_fingerprint=_state_fingerprint(reopened_content(before)))
                phase["phase"] = "register_checkpoint"
                checkpoint = get_journal().add_checkpoint(session_id, {**receipt, "requested_path": str(path)})
                phase.update(phase="publish_checkpoint", checkpoint_id=checkpoint["checkpoint_id"])
                if path != stored.resolve():
                    _publish_copy(temporary, path, overwrite=overwrite)
                return {**receipt, "path": str(path), "checkpoint_id": checkpoint["checkpoint_id"]}
            finally:
                temporary.unlink(missing_ok=True)

        payload = session_manager.execute(session_id, save, mode="persist")
        return ToolResult.ok("Saved a checkpoint copy", **payload)
    except Exception as exc:
        result = _error(exc, 'SAVE_COPY_FAILED')
        result.details = phase
        return result


def _restored_ordinal(app, restored, path, existing):
    if any(_same_native(restored, item) for item in existing):
        raise RuntimeError("OpenDocument returned a previously open document")
    matches = [i for i, item in enumerate(app.Documents, 1) if _same_native(restored, item)]
    if len(matches) != 1:
        raise RuntimeError("Restored document identity could not be verified")
    expected = os.path.normcase(os.path.abspath(path))
    if _full_path(restored) != expected or Path(str(restored.FullFileName)).resolve() != path:
        raise RuntimeError("Restored document path differs from the requested working copy")
    return matches[0]


class _WorkingCopy:
    """Hold native references only during the STA callback. Never close an ambiguous handle."""

    def __init__(self, progress, checkpoint):
        self.progress = progress
        self.checkpoint = checkpoint
        self.restored = self.metadata = None

    def open(self, doc, before, path):
        app = doc.Application
        self.existing = [doc, *app.Documents]
        self.progress.update(stage="open_working_copy", opened=None)
        restored = app.OpenDocument(str(path))
        self.progress.update(stage="verify_restored_document", opened=True)
        _restored_ordinal(app, restored, path, self.existing)
        self.restored = restored
        doc.Activate()
        self.verify_content()
        self.progress["stage"] = "verify_source"
        if differences(before, semantic_document(doc)):
            raise RuntimeError("SOURCE_CHANGED_DURING_RESTORE: inspect source; it has not been overwritten")
        self.progress["stage"] = "activate_working_copy"
        restored.Activate()
        self.progress["stage"] = "final_readback"

    def verify_content(self):
        state = semantic_document(self.restored)
        if _state_fingerprint(reopened_content(state)) != self.checkpoint["content_fingerprint"]:
            raise RuntimeError("CHECKPOINT_NATIVE_MISMATCH: original is retained; inspect the new working copy")
        return _state_fingerprint(state)

    def release(self, *, quarantine=False):
        try:
            if self.metadata is not None:
                session_manager._discard_pending(self.metadata)
                self.metadata = None
            if quarantine and self.restored is not None:
                session_manager._quarantine_document(self.restored)
        finally:
            self.existing = self.restored = None

    def verify(self, doc, before, after, result):
        if differences(before, after):
            raise RuntimeError("SOURCE_CHANGED_DURING_RESTORE")
        path = Path(self.progress["path"])
        app = doc.Application
        ordinal = _restored_ordinal(app, self.restored, path, self.existing)
        fingerprint = self.verify_content()
        self.metadata = session_manager._metadata(self.restored, ordinal)
        if (self.metadata["fingerprint"] != fingerprint or self.metadata["recovery_required"]
                or not _same_native(app.ActiveDocument, self.restored)
                or _file_receipt(path)["sha256"] != self.checkpoint["sha256"]):
            raise RuntimeError("Final working copy verification failed")
        _restored_ordinal(app, self.restored, path, self.existing)
        return result

    def publish(self, payload, journal, request_id):
        session = None
        try:
            self.progress["stage"] = "register_session"
            session = session_manager._register(self.metadata, "duplicate_then_edit")
            self.metadata = None
            payload["result"]["new_session"] = session.public()
            self.progress["stage"] = "commit_receipt"
            journal.set(request_id, "committed", payload)
        except Exception:
            if session is not None:
                session_manager._expire(session)
            self.release(quarantine=True)
            raise
        self.release()


def restore_checkpoint(session_id: str, checkpoint_id: str, request_id: str) -> ToolResult:
    """Open a verified checkpoint as a NEW bound working copy, retaining the source.

    Original documents, including unsaved human edits, are never overwritten or
    closed. Keep request_id stable; an unknown outcome must be queried before retry.
    """
    request = _Request(request_id)
    progress = {"stage": "validate_checkpoint", "opened": False, "original_retained": True}
    try:
        journal = get_journal()
        checkpoint = journal.checkpoint(checkpoint_id, session_id, session_manager.get(session_id).file_path)['receipt']
        body = {'session_id': session_id, 'kind': 'restore_checkpoint',
                'checkpoint_id': checkpoint_id, 'label': '恢复检查点到新工作副本'}
        row, fresh = request.claim(journal, body)
        if not fresh:
            if row['status'] == 'committed':
                return ToolResult.ok('Checkpoint already restored', deduplicated=True, **row['result'])
            return ToolResult.fail('Restore is already recorded; query get_operation_status',
                code='REQUEST_ALREADY_RECORDED', details={'request_id': request_id, 'status': row['status']})

        working = _WorkingCopy(progress, checkpoint)

        def restore(doc, before):
            progress["stage"] = "verify_checkpoint_bytes"
            source = Path(checkpoint['path'])
            if _file_receipt(source)['sha256'] != checkpoint['sha256']:
                raise RuntimeError('CHECKPOINT_CHANGED: checkpoint bytes no longer match its verified receipt')
            root = _data_root()
            path = root / 'recovery' / ('restored-' + hashlib.sha256(request_id.encode()).hexdigest()[:24] + '.cdr')
            path = _validated_destination(str(path.resolve()), suffixes={'.cdr'}, overwrite=False)
            progress.update(stage="copy_checkpoint", path=str(path))
            path.parent.mkdir(parents=True, exist_ok=True)
            with source.open('rb') as original, path.open('xb') as target:
                progress["copy_created"] = True
                shutil.copyfileobj(original, target)
            if _file_receipt(path)['sha256'] != checkpoint['sha256']:
                raise RuntimeError('Restored copy bytes differ from the selected checkpoint')
            working.open(doc, before, path)
            return {**_file_receipt(path),
                    'original_retained': True, 'native_reopen_verified': True,
                    'source_unchanged': True, 'checkpoint_id': checkpoint_id}

        def failed(exc):
            working.release(quarantine=True)
            if progress["opened"]:
                status = "recovery_required"
            elif progress["stage"] == "open_working_copy":
                status = "outcome_unknown"
            elif progress.get("copy_created"):
                status = "restore_failed"
            else:
                status = "rejected_or_rolled_back"
            journal.set(request_id, status, {"error": str(exc), **progress})

        def complete(value):
            working.publish(value, journal, request_id)

        payload = request.execute(session_id, restore, mode="recovery", with_before_snapshot=True, postflight=working.verify,
            on_start=lambda: journal.set(request_id, 'running'),
            on_complete=complete, on_error=failed)
        return ToolResult.ok('Restored selected checkpoint to a new working copy', **payload)
    except Exception as exc:
        session_manager.invalidate_snapshot(session_id)
        return request.error(exc, "RESTORE_FAILED", **progress)
    finally:
        request.close()
