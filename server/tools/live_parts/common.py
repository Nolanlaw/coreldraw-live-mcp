# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Shared result mapping, request leases and file publication."""
from __future__ import annotations

import hashlib
import os
from contextlib import ExitStack
from pathlib import Path

from pydantic import ValidationError

from core.connection import get_connection, operation_timeout
from core.journal import get_journal
from core.models import ToolResult
from core.sessions import session_manager


def _error(exc: Exception, code: str = "COREL_OPERATION_FAILED") -> ToolResult:
    if isinstance(exc,ValidationError):
        errors=exc.errors(include_url=False,include_input=False,include_context=False)
        text='Invalid operation parameters: '+'; '.join(
            '.'.join(str(x) for x in row['loc'])+': '+
            (row['msg'].partition(' does not match any of the expected tags')[0]+' is unsupported; consult corel_capabilities'
             if row['type']=='union_tag_invalid' else row['msg']) for row in errors)
        return ToolResult.fail(text,code=code,retryable=False,details={'validation_errors':errors})
    text = str(exc)
    # A timeout is not evidence that a write did not occur.
    retryable = False
    if text.startswith("RECOVERY_REQUIRED"):
        code = "RECOVERY_REQUIRED"
    elif "Revision conflict" in text or "changed outside this MCP session" in text:
        code = "REVISION_CONFLICT"
    elif "no longer open" in text:
        code = "DOCUMENT_CLOSED"
    elif "Unknown or expired" in text:
        code = "SESSION_NOT_FOUND"
    elif text.startswith(("REQUEST_ID_REUSED:", "PAGE_CONFLICT:", "TARGET_CONFLICT:",
                          "STALE_SESSION:", "PAUSED:", "RECOVERY_REQUIRED")):
        code = text.split(":", 1)[0].split()[0]
    return ToolResult.fail(text, code=code, retryable=retryable)


class _Request:
    """Keep the writer lease until the STA finishes, even after client timeout."""

    def __init__(self, request_id):
        self.request_id = request_id
        self.lease = ExitStack()
        self.submitted = False
        self.timed_out = False
        self.receipt_failed = False

    def claim(self, journal, body):
        self.journal = journal
        self.lease.enter_context(journal.active_request(self.request_id))
        return journal.claim(self.request_id, body)

    def execute(self, *args, on_start, on_complete, on_error, **kwargs):
        started = False

        def start():
            nonlocal started
            started = True
            on_start()

        def complete(payload):
            try:
                on_complete(payload)
            except Exception as exc:
                # Best effort only. A full disk may also prevent this update.
                self.receipt_failed = True
                self._pending({"native_committed": True, "recovery_required": True,
                               "revision": payload.get("revision"), "error": str(exc)})
                raise
            finally:
                self.lease.close()

        def failed(exc):
            try:
                on_error(exc)
            finally:
                self.lease.close()

        self.submitted = True
        try:
            return session_manager.execute(*args, on_start=start, on_complete=complete, on_error=failed, **kwargs)
        except Exception as exc:
            # A full/shut-down queue or expired session can reject before
            # tracked_execute runs. A timeout can still start on the STA later.
            if not started and "timed out" not in str(exc).lower():
                failed(exc)
            raise

    def _pending(self, recovery=None):
        try:
            self.journal.pending(self.request_id, recovery=recovery)
        except Exception:
            pass

    def error(self, exc, default="COREL_OPERATION_FAILED", **details):
        committed = self.receipt_failed or str(exc).startswith("NATIVE_COMMITTED:")
        self.timed_out = self.submitted and "timed out" in str(exc).lower() and not committed
        if committed or self.timed_out or details.get("stage") == "open_working_copy":
            if committed:
                details.update(native_committed=True, recovery_required=True)
            else:
                self._pending()
            return ToolResult.fail(str(exc), code="OUTCOME_UNKNOWN", retryable=False,
                                   details={"request_id": self.request_id, "next_tool": "get_operation_status",
                                            **details})
        result = _error(exc, default)
        if details:
            result.details = {**(result.details or {}), **details}
        return result

    def close(self):
        if not self.timed_out:
            self.lease.close()


def _data_root() -> Path:
    """Folder for checkpoints, previews and recovered copies.

    COREL_DATA_ROOT only says where these go. COREL_OUTPUT_ROOT also limits where results may be saved.
    """
    configured = os.environ.get("COREL_OUTPUT_ROOT", "").strip() or os.environ.get("COREL_DATA_ROOT", "").strip()
    return Path(configured or Path(__file__).resolve().parents[3] / "output")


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


def _file_receipt(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"Expected a nonempty saved file: {path}")
    return {"path": str(path), "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _publish_copy(staged, destination, *, overwrite):
    if overwrite:
        os.replace(staged, destination)
    elif os.name == "nt":
        os.rename(staged, destination)  # refuses existing destinations on Windows
    else:
        os.link(staged, destination)  # caller unlinks the same-volume stage
