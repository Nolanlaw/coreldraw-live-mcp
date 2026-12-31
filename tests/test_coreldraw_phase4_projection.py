import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from frontend.response_mode import project_response


@pytest.mark.parametrize("mode", ["summary", "diagnostic", "full"])
@pytest.mark.parametrize("depth", [620, 1600])
def test_deep_receipt_keeps_recovery(mode, depth):
    obj = dict(request_id="original", code="OUTCOME_UNKNOWN", error="RECOVERY_REQUIRED",
               do_not_resubmit=True, warnings=["retain"], details={"next_tool": "get_operation_status"})
    for _ in range(depth):
        obj = {"child": obj}
    body = {"status": "outcome_unknown", "history": [obj]}
    result = project_response(body, mode)
    raw = json.dumps(result)
    assert all(s in raw for s in ("original", "OUTCOME_UNKNOWN", "RECOVERY_REQUIRED",
                                  "get_operation_status", "retain", "do_not_resubmit"))
    if depth == 620:
        assert result["history"] == body["history"]
    else:
        assert result["truncated"] and len(raw) < 8192


@pytest.mark.parametrize("mode", ["summary", "diagnostic"])
@pytest.mark.parametrize("proof", ["protected_objects_unchanged", "verified", "native_reopen_verified",
                                   "association_preserved", "rollback_verified", "command_group_closed"])
def test_late_failure(mode, proof):
    last = {"request_id": "late", "verification": {proof: False}}
    payload = {"history": [{"request_id": str(i)} for i in range(33)] + [last]}
    assert project_response(payload, mode, tool_name="apply_operations")["history"][-1] == last
    if proof == "command_group_closed":
        assert last not in project_response(payload, mode, tool_name="query_objects")["history"]
