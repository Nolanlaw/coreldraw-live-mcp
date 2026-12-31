"""Run the real WAL, recovery, and verification code with an offline CDR adapter."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.models import ToolResult
from tools import data_merge_live as merge


class Interrupted(BaseException):
    pass


class Documents:
    operation_timeout = staticmethod(merge.live.operation_timeout)
    _validated_destination = staticmethod(merge.live._validated_destination)

    def __init__(self):
        self.session_manager = self
        self.sessions = {}
        self.edits = []
        self.saves = []
        self.fault = None

    def trip(self, stage):
        if self.fault == stage:
            self.fault = None
            raise (Interrupted if stage == "abrupt" else OSError)(stage)

    def open_existing_document(self, name):
        path = Path(name)
        if path.name.startswith("000002-"):
            self.trip("open")
        if path.name == "B.cdr":
            self.trip("reopen")
            self.trip("abrupt")
        self.sessions[name] = SimpleNamespace(path=path, text=path.read_text(encoding="utf8"),
                                              revision=1, recovery_required=False)
        return ToolResult.ok(opened_new=True, session_id=name)

    def get(self, sid):
        return self.sessions[sid]

    def bind_document_page(self, sid, number):
        assert sid in self.sessions and number == 1
        return ToolResult.ok()

    def apply_operations(self, sid, rev, label, ops, request_id, **kwargs):
        self.edits.append(request_id)
        self.get(sid).text = ops[0]["value"]
        return ToolResult.ok()

    def save_document_as(self, sid, name, overwrite):
        path = Path(name)
        assert not path.exists() and not overwrite
        if path.name == "B.cdr":
            self.trip("before_save")
        self.saves.append(path.name)
        path.write_text(self.get(sid).text, encoding="utf8")
        return ToolResult.ok()

    def save_current_document(self, sid):
        self.get(sid).path.write_text(self.get(sid).text, encoding="utf8")
        return ToolResult.ok()

    def close_bound_document(self, sid, revision):
        self.sessions.pop(sid)
        return ToolResult.ok()

    def snapshot(self, sid, timeout, contract_version=None):
        shape = dict(name="T", shape_id="7", parent_path=[], native_type=6, editable_text=True,
                     text=self.get(sid).text, text_overflow=False)
        page = dict(canvas=dict(native_units_to_mm=1), shapes=[shape], layers=[])
        return dict(origin=[0, 0], pages=[page])


@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    api = Documents()
    monkeypatch.setattr(merge, "live", api)
    monkeypatch.setattr(merge, "_preflight", lambda sid, plan, timeout: list(plan["records"]))
    monkeypatch.setattr(merge, "_snapshot", api.snapshot)
    template, data, out = tmp_path / "t.cdr", tmp_path / "d.csv", tmp_path / "out"
    template.write_bytes(b"template")
    data.write_bytes(b"value,file\none,A\ntwo,B\nthree,C\n")

    def run():
        return merge.merge_csv_records(str(template), str(data), {"value": [{"page_index": 1, "target": "T"}]},
                                       "file", str(out), "J", merge._sha(template), merge._sha(data))

    return api, run, out


def second_row(out):
    return json.loads((out / "coreldraw-merge-J.json").read_bytes())["records"][1]


def check_resume(api, run, out):
    result = run()
    assert result.success, result.error
    assert run().success
    assert api.edits == [f"merge-J-r{i}-p1" for i in range(1, 4)]
    assert api.saves == ["A.cdr", "B.cdr", "C.cdr"]
    assert [p.read_bytes() for p in sorted(out.glob("*.cdr"))] == [b"one", b"two", b"three"]
    assert not api.sessions
    assert not (out / ".coreldraw-merge-J-work").exists()


def test_ready_to_save_copy_is_reconciled_without_reedit(job):
    api, run, out = job
    api.fault = "before_save"
    assert "before_save" in run().error
    row = second_row(out)
    assert row["status"] == "ready_to_save" and row["session_id"] is None
    assert Path(row["working_copy"]).read_bytes() == b"two"
    check_resume(api, run, out)
    assert Path(second_row(out)["recovery_copy"]).read_bytes() == b"two"


@pytest.mark.parametrize("stage", ["open", "reopen", "abrupt"])
def test_recovered_rows_release_only_pristine_working_copies(job, stage):
    api, run, out = job
    api.fault = stage
    if stage == "abrupt":
        with pytest.raises(Interrupted):
            run()
    else:
        assert stage in run().error
        assert Path(second_row(out)["working_copy"]).read_bytes() == b"template"
    check_resume(api, run, out)


@pytest.mark.parametrize("fault", ["missing", "changed", "foreign"])
def test_unverifiable_copy_never_replays_an_edit(job, fault):
    api, run, out = job
    api.fault = "before_save"
    assert "before_save" in run().error
    path = Path(second_row(out)["working_copy"])
    if fault == "missing":
        path.unlink()
    elif fault == "changed":
        path.write_bytes(b"manual edit")
    else:
        mf = out / "coreldraw-merge-J.json"
        state = json.loads(mf.read_bytes())
        other = path.with_name("000002-deadbeef.cdr")
        other.write_bytes(path.read_bytes())
        state["records"][1]["working_copy"] = str(other)
        mf.write_text(json.dumps(state), encoding="utf8")
    result = run()
    assert not result.success and "RECOVERY_REQUIRED" in result.error
    assert len(api.edits) == 2 and not api.sessions
    assert not (out / "B.cdr").exists()


def test_pristine_hash_alone_does_not_authorize_cleanup(job):
    api, run, out = job
    api.fault = "reopen"
    assert "reopen" in run().error
    path = Path(second_row(out)["working_copy"])
    path.rename(path.with_suffix(".saved"))
    path.write_bytes(b"template")
    assert run().success
    assert path.read_bytes() == b"template"
