"""Project tool results without modifying receipts, sessions or replay data."""
from .catalog import MODES, encode

_KEEP = frozenset("""
    success message code error retryable warnings details request_id status revision session_id
    page_id page_index current_page document_name file_path instance_id checkpoint_id binding_generation
    fingerprint paused display_mode updated deduplicated command_group_closed preservation_verified
    protected_objects_unchanged response_scope truncated is_truncated region_count_complete snapshot_complete
    shape_count_returned total_matches returned offset next_offset records_omitted total_objects_verified
    total_shapes total_pages total count counts findings_count checks_status batch_size kind unchanged sha256
    native_state replay_only_committed protocol_version response_modes resources server_info limitations
    checkpoint native_wait_budget total_regions_found
""".split())
_DIAGNOSTIC = frozenset("""
    id op type name layer path page field key index loc location level severity reason text_excerpt
    phase sequence label progress before after old new expected actual bounds properties filename row_number
    timing timings phase_timings phase_timings_ms timings_ms duration_ms elapsed_ms
""".split())
_COUNTS = {
    "shapes": "shape_count", "objects": "returned", "changed": "changed_count", "created": "created_count",
    "deleted": "deleted_count", "records": "record_count", "operations": "operation_count",
    "results": "operation_count", "findings": "finding_count", "regions": "region_count",
    "history": "history_count", "sessions": "session_count", "checkpoints": "checkpoint_count",
    "samples": "sample_count", "batch_ranges": "batch_count", "layers": "layer_count",
}
_SAFETY = frozenset("""
    error errors details warning warnings validation_errors next_tool next_step next_steps next_action
    instruction instructions remediation action_required do_not_resubmit do_not_retry native_committed
    safe_to_retry retry_instructions outcome_unknown rollback rollback_failed failed_operation error_location
    failure failure_reason failed_at stage suggested_action recommended_action
""".split())


def _safety_key(key):
    return (key in _SAFETY or "recover" in key or key.endswith(("_error", "_errors", "_warnings"))
            or key.startswith(("error_", "retry_", "rollback_")))


def _marker(value):
    if not isinstance(value, str):
        return False
    text = value.upper()
    return "OUTCOME_UNKNOWN" in text or "RECOVERY_REQUIRED" in text


def _failed(record):
    return (record.get("success") is False or bool(record.get("error"))
            or record.get("status") in ("error", "fail", "failed", "rejected_or_rolled_back")
            or _marker(record.get("code")) or _marker(record.get("status")))


_PROOFS = ("preservation_verified", "protected_objects_unchanged", "verified",
           "native_reopen_verified", "association_preserved", "rollback_verified")
_WRITE_TOOLS = {"apply_operations", "apply_operation_file", "merge_csv_records"}
_CONTAINER = (dict, list, tuple)
_MAX_DEPTH = 800


def _check_depth(value):
    # Preserved safety rows and full-mode replies bypass the pruning stack.
    # Check their actual nesting independently of the interpreter's JSON limit.
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if depth > _MAX_DEPTH:
            raise ValueError("Response nesting exceeds the wire depth limit")
        children = item.values() if isinstance(item, dict) else item
        stack.extend((child, depth + 1) for child in children if isinstance(child, _CONTAINER))


def _write_record(item):
    result = item.get("result")
    return (item.get("mode") == "edit" or item.get("mutation") is True
            or item.get("tool_name") in _WRITE_TOOLS or item.get("kind") in _WRITE_TOOLS
            or bool(item.get("operations"))
            or (isinstance(result, dict) and bool(result.get("operations"))))


def _needs_attention(value, *, writing=False):
    """Scan the entire row, including failures outside the sample budget."""
    stack = [(value, writing)]
    seen = set()
    while stack:
        item, write = stack.pop()
        if not isinstance(item, _CONTAINER):
            if _marker(item):
                return True
            continue
        identity = id(item), write
        if identity in seen:
            continue
        seen.add(identity)
        if isinstance(item, dict):
            write = write or _write_record(item)
            if (_failed(item) or any(item.get(k) is False for k in _PROOFS)
                    or (write and item.get("command_group_closed") is False)
                    or item.get("level") in ("error", "warning") or item.get("severity") in ("error", "warning")
                    or any(_safety_key(k) and v for k, v in item.items())):
                return True
            item = item.values()
        stack.extend((v, write) for v in item)
    return False


def _keep(parent, key, value, failed, diagnostic):
    if failed and key not in ("data", "result") and key not in _COUNTS:
        return True
    if diagnostic and (key in ("timing", "timings", "phase_timings", "timings_ms")
                       or key.endswith(("_ms", "_seconds"))):
        return True
    return (key in _KEEP or key.endswith(("_count", "_sha256", "_path")) or _safety_key(key)
            or _marker(value) or (parent == "verification" and key in ("before", "after"))
            or (key in _PROOFS and value is False))


class _Projection:
    def __init__(self, diagnostic, writing):
        self.diagnostic = diagnostic
        self.remaining = 12_000 if diagnostic else 640
        self.writing = writing

    def sample(self, values, key):
        rows = []
        limit = 32 if self.diagnostic else (2 if key in ("history", "sessions") else 0)
        for item in values:
            if _needs_attention(item, writing=self.writing):
                rows.append(item)
                continue
            if len(rows) >= limit or self.remaining <= 0:
                continue
            if isinstance(item, dict):
                row = yield item, key
                if not row:
                    continue
            elif isinstance(item, (list, tuple)):
                continue
            else:
                row = item
            size = len(encode(row)) + 1
            if size <= self.remaining:
                self.remaining -= size
                rows.append(row)
        return rows

    def record(self, record, parent):
        out = {}
        failed = _failed(record)
        for key, value in record.items():
            if _keep(parent, key, value, failed, self.diagnostic):
                out[key] = value
            elif isinstance(value, dict):
                nested = yield value, key
                if nested or key in ("data", "result", "verification"):
                    out[key] = nested
            elif isinstance(value, (list, tuple)):
                count = _COUNTS.get(key)
                if count and count not in record:
                    out[count] = len(value)
                rows = yield value, key
                if rows:
                    out[key] = rows
                if len(rows) != len(value) and (rows or self.diagnostic):
                    out.setdefault(key + "_omitted", len(value) - len(rows))
            elif self.diagnostic and (key in _DIAGNOSTIC or key.endswith("_id")):
                out[key] = value[:240] if isinstance(value, str) else value
        return out

    def run(self, payload):
        # Each suspended iterator consumes one child result. No Python call
        # chain grows with the number of nested dictionaries or arrays.
        stack = [self.record(payload, "")]
        result = None
        while stack:
            if len(stack) > _MAX_DEPTH:
                raise ValueError("Response projection depth exceeded")
            try:
                value, key = stack[-1].send(result)
            except StopIteration as done:
                stack.pop()
                result = done.value
            else:
                step = self.record if isinstance(value, dict) else self.sample
                stack.append(step(value, key))
                result = None
        return result


def _bounded_field(value):
    if isinstance(value, str):
        return value[:512].encode("utf-8", "replace").decode("utf-8")
    try:
        if len(encode(value)) <= 1024:
            return value
    except (ValueError, TypeError, RecursionError, OverflowError):
        pass
    return {"truncated": True}


def _skeleton(payload):
    """Salvage recovery instructions even from circular or non-JSON receipts."""
    keys = ("request_id", "status", "code", "error", "warnings", "do_not_resubmit",
            "details", "next_tool", "stage", "recovery_required", "retryable")
    out = {"truncated": True}
    markers, seen, stack = set(), set(), [payload]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            for word in ("OUTCOME_UNKNOWN", "RECOVERY_REQUIRED"):
                if word in item.upper():
                    markers.add(word)
            continue
        if not isinstance(item, _CONTAINER) or id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, dict):
            for proof in _PROOFS:
                if item.get(proof) is False:
                    out[proof] = False
            for key in keys:
                if key in item and (not out.get(key) or _marker(item[key])):
                    out[key] = _bounded_field(item[key])
            item = item.values()
        stack.extend(item)
    if markers:
        out["recovery_markers"] = sorted(markers)
        out["do_not_resubmit"] = True
    out["success"] = False
    return out


def project_response(payload: dict, mode: str = "full", *, tool_name: str = "") -> dict:
    """Preserve receipt paths and reserve the sample budget for optional rows."""
    if mode not in MODES:
        raise ValueError(f"Invalid response_mode {mode!r}, expected summary, diagnostic or full")
    try:
        result = payload if mode == "full" else _Projection(mode == "diagnostic", tool_name in _WRITE_TOOLS).run(payload)
        _check_depth(result)
        encode(result)
        return result
    except (ValueError, TypeError, RecursionError, OverflowError):
        return _skeleton(payload)
