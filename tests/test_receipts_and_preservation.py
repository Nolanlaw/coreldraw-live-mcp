import copy
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from core.journal import Journal
from core.verification import check_patch
from core.operations import inspect_document_raw
from test_operations import Document, Shape


def test_request_deduplication_and_payload_mismatch(tmp_path):
    journal = Journal(tmp_path / "events.sqlite3")
    body = {"session_id": "s", "operations": [{"op": "text.set_content", "value": "F2"}]}
    _, fresh = journal.claim("same-request", body)
    assert fresh
    journal.set("same-request", "committed", {"revision": 1})
    receipt, fresh = journal.claim("same-request", body)
    assert not fresh and receipt["result"]["revision"] == 1
    with pytest.raises(ValueError, match="REQUEST_ID_REUSED"):
        journal.claim("same-request", {**body, "operations": []})


def test_restart_keeps_unknown_outcome_and_completed_history(tmp_path):
    path = tmp_path / "events.sqlite3"
    first = Journal(path)
    first.claim("delayed", {"session_id": "s"})
    first.set("delayed", "running")
    first.claim("finished", {"session_id": "s"})
    first.set("finished", "committed", {"revision": 1})
    after_restart = Journal(path)
    assert after_restart.get("delayed")["status"] == "outcome_unknown_after_restart"
    assert after_restart.get("finished")["status"] == "committed"


def test_patch_rejects_changes_to_unrelated_object():
    doc = Document()
    doc.ActivePage.Shapes.values.extend([Shape(1, 1, 10, 10, 20, 20), Shape(2, 1, 50, 50, 20, 20)])
    before = inspect_document_raw(doc)
    after = copy.deepcopy(before)
    after["shapes"][0]["bounds"]["x"] = 12
    after["shapes"][1]["bounds"]["y"] = 99
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        check_patch(before, after, [{"op": "shape.move", "shape_id": "1", "x": 12, "y": before["shapes"][0]["bounds"]["y"]}],
                    [{"shape_id": "1"}])


def test_allowed_scope_is_not_treated_as_proof_that_edit_happened():
    doc = Document()
    doc.ActivePage.Shapes.values.append(Shape(1, 1, 10, 10, 20, 20))
    state = inspect_document_raw(doc)
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        check_patch(state, copy.deepcopy(state), [{"op": "shape.move", "shape_id": "1", "x": 100, "y": 200}], [{"shape_id": "1"}])
