"""Offline Track 1 acceptance. The only server subprocess uses lazy stdio."""
import base64
import json
import os
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

import test_operations as native
import test_sessions as fixtures
from core import connection, operations, sessions
from core.contracts import PDFOptions, validate_batch
from core.journal import Journal
from tools import live


TOOLS = """corel_status corel_capabilities get_operation_status set_execution_paused
get_execution_state set_display_mode restore_checkpoint export_process_replay
list_open_documents attach_active_document attach_open_document open_existing_document
create_new_document inspect_document inspect_objects query_objects preflight_document
analyze_reference_image plan_geological_diagram apply_operation_file apply_operations
render_preview view_document undo_last_edit redo_last_edit save_current_document
save_document_as save_document_copy bind_document_page export_document detach_document
close_bound_document plan_data_merge merge_csv_records""".split()
BOUNDS = dict(x=1, y=2, width=30, height=40)
MOVE = dict(op="shape.move", shape_id="1", x=20, y=30)


def assert_no_corel():
    if sys.platform == "win32":
        listing = subprocess.check_output(["tasklist.exe", "/FI", "IMAGENAME eq CorelDRW.exe", "/NH"])
        assert b"coreldrw.exe" not in listing.lower()


def test_stdio_initialize_list_and_clean_eof(tmp_path):
    assert_no_corel()
    env = dict(os.environ, COREL_LAZY_CONNECT="1", COREL_ATTACH_POLICY="existing_only",
               COREL_LOGS_DIR=str(tmp_path), COREL_TOOL_PROFILE="compact",
               COREL_JOURNAL=str(tmp_path / "offline.sqlite"))
    with subprocess.Popen([sys.executable, "-s", "-B", "-X", "utf8", "server/server.py",
                           "--transport", "stdio"], cwd=ROOT, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        def send(method, params, number=None):
            request = dict(jsonrpc="2.0", method=method, params=params)
            if number is not None:
                request["id"] = number
            process.stdin.write((json.dumps(request) + "\n").encode())
            process.stdin.flush()
            if number is not None:
                response = json.loads(process.stdout.readline())
                assert response["id"] == number and "error" not in response
                return response["result"]

        timer = threading.Timer(45, process.kill)
        timer.start()
        try:
            hello = send("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                                            clientInfo=dict(name="offline", version="1")), 1)
            assert hello["serverInfo"]["name"] == "coreldraw-live"
            send("notifications/initialized", {})
            tools = send("tools/list", {}, 2)["tools"]
            assert_no_corel()
            process.stdin.close()
            assert process.wait(timeout=15) == 0
            assert process.stdout.read() == b""
            assert process.stderr.read() == b""
        finally:
            timer.cancel()
            timer.join()
            if process.poll() is None:
                process.kill()
    assert_no_corel()
    assert [tool["name"] for tool in tools] == TOOLS
    for tool in tools:
        assert tool["annotations"]["openWorldHint"] is False
        if tool["name"].startswith("attach_"):
            assert tool["annotations"]["readOnlyHint"] is False


@pytest.fixture
def drawing():
    doc = native.Document()
    for sid, name in ((1, "123"), (42, "human")):
        shape = native.Shape(sid, 1, 0, 0, 10, 10)
        shape.Name = name
        doc.ActivePage.Shapes.values.append(shape)
    doc.ActivePage.ActiveLayer.Editable = True
    return doc


def test_tx02_strict_ids_and_replacements(drawing):
    index = operations.ShapeIndex(drawing.ActivePage)
    assert index.resolve("123").StaticID == 1
    with pytest.raises(ValueError, match="not found"):
        operations.prepare_operations(drawing, [dict(MOVE, shape_id="123")], index=index)
    index.replacements = {"90": "91", "91": "42"}
    assert index.resolve_by_id("90").StaticID == 42
    assert index.resolve_op_target(dict(MOVE, shape_id="90", target="human")).StaticID == 42
    with pytest.raises(ValueError):
        operations.prepare_operations(drawing, [dict(op="shape.create_rectangle", name="new", bounds=BOUNDS),
                                                dict(MOVE, shape_id="new")], index=index)


@pytest.mark.parametrize("target", ["human", "42", "new"])
def test_tx03_conflicting_selectors_are_never_ignored(drawing, target):
    with pytest.raises(ValueError, match="TARGET_CONFLICT"):
        operations.prepare_operations(drawing, [dict(op="shape.create_rectangle", name="new", bounds=BOUNDS),
                                                dict(MOVE, target=target)])
    assert operations.prepare_operations(drawing, [dict(MOVE, target="123")])


def test_binding_created_name_cannot_shadow_static_id(drawing):
    idx = operations.ShapeIndex(drawing.ActivePage)
    with pytest.raises(ValueError, match="unique|collid"):
        operations.prepare_operations(drawing, [dict(op="shape.create_rectangle", name="42", bounds=BOUNDS),
                                                dict(op="shape.delete", target="42")], index=idx)
    assert idx.resolve("42").Name == "human" and len(idx.by_id) == 2


@pytest.mark.parametrize("delete,follow", [
    ({"target": "human"}, {"shape_id": "42"}),
    ({"shape_id": "42"}, {"target": "human"}),
    ({"target": "42"}, {"target": "human"}),
])
def test_tx04_deleted_identity_rejected_by_all_aliases(drawing, delete, follow):
    with pytest.raises(ValueError, match="deleted"):
        operations.prepare_operations(drawing, [dict(op="shape.delete", **delete),
                                                dict(op="shape.move", x=4, y=5, **follow)])


def test_virtual_and_secondary_references_do_not_outlive_deletion(drawing):
    with pytest.raises(ValueError, match="deleted"):
        operations.prepare_operations(drawing, [
            dict(op="shape.create_rectangle", name="v", bounds=BOUNDS),
            dict(op="shape.delete", target="v"),
            dict(op="connector.create", source_id="v", target_id="human")])
    with pytest.raises(ValueError, match="deleted"):
        operations.prepare_operations(drawing, [dict(op="shape.delete", target="human"),
                                                dict(op="shape.group", shape_ids=["1", "42"])])


def test_t01_and_b01_preflight(drawing, monkeypatch, tmp_path):
    monkeypatch.setitem(operations.SOURCE, "major", 21)
    with pytest.raises(ValueError, match="20000|supplementary|Unicode"):
        operations.prepare_operations(drawing, [dict(op="table.create", rows=2, columns=2, bounds=BOUNDS,
                                                      initial_texts=[["ok", ""], ["", "\U00020000"]])])
    source = tmp_path / "image.png"
    source.write_bytes(b"offline")
    with pytest.raises(ValueError, match="Destructive crop needs the pixel-grid preservation verifier"):
        operations.prepare_operations(drawing, [dict(op="bitmap.import", path=str(source), name="bm", bounds=BOUNDS),
                                                dict(op="bitmap.crop", target="bm", destructive=True)])


@pytest.mark.parametrize("fraction,expected", [(0, 0), (.01, 1), (.25, 25), (.999, 100), (1, 100)])
def test_v01_native_roundness_is_integer_percent(fraction, expected):
    doc = native.Document()
    layer = doc.ActivePage.ActiveLayer
    create = layer.CreateRectangle
    observed = []

    def capture(*args):
        observed.extend(args[-4:])
        return create(*args)

    layer.CreateRectangle = capture
    operations.apply_operations_raw(doc, [dict(op="shape.create_rectangle", corner_radius=fraction, bounds=BOUNDS)])
    assert observed == [expected] * 4 and all(type(value) is int for value in observed)


@pytest.mark.parametrize("value", [True, False, 1.8, 49.9, -1, 256])
@pytest.mark.parametrize("op", ["fill.set_rgb", "fill.set_cmyk", "outline.set"])
def test_a01_channels(op, value):
    def batch(v):
        fields = dict(width_mm=1, rgb=[v, 0, 0]) if op == "outline.set" else dict(
            value=[v, 0, 0] + ([0] if op.endswith("cmyk") else []))
        return [dict(op=op, target="x", **fields)]
    with pytest.raises(ValueError):
        validate_batch(batch(value))
    assert validate_batch(batch(100.0 if op.endswith("cmyk") else 255.0))


@pytest.mark.parametrize("field", ["Locked", "Editable", "PowerClip"])
def test_v04_real_protection_getter_failure_is_fatal(field):
    class Broken:
        _oleobj_ = object()

        def __getattr__(self, name):
            raise RuntimeError("protection fault")

    with pytest.raises(RuntimeError, match="protection fault"):
        operations._safe_attr(Broken(), field, False)
    assert operations._safe_attr(SimpleNamespace(), field, "fixture") == "fixture"


@pytest.mark.parametrize("option", [dict(color_mode="rgb"), dict(embed_fonts=False)])
def test_e06_pdfx1a_contradictions(option):
    with pytest.raises(ValueError):
        PDFOptions(pdfx_version="PDFX1a", **option)
    assert PDFOptions(pdfx_version="PDFX1a", color_mode="cmyk").embed_fonts


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    doc = native.Document()
    doc.Unit = 3
    doc.Activate = lambda: None
    doc.begin_calls = doc.end_calls = doc.undo_calls = doc.redo_calls = 0

    def count(key):
        def bump(*args):
            setattr(doc, key, getattr(doc, key) + 1)
        return bump

    doc.BeginCommandGroup = count("begin_calls")
    doc.EndCommandGroup = count("end_calls")
    doc.Undo = count("undo_calls")
    doc.Redo = count("redo_calls")
    operations.apply_operations_raw(doc, [dict(op="shape.create_rectangle", name="box", bounds=BOUNDS)])
    conn = fixtures.DocumentConnection(doc)
    conn.host_pid = 77
    conn.instance_generation = 1
    doc.Application = conn.app
    monkeypatch.setattr(sessions, "get_connection", lambda: conn)
    monkeypatch.setattr(live, "get_connection", lambda: conn)
    manager = sessions.SessionManager()
    session = manager.attach_active()
    journal = Journal(tmp_path / "journal.sqlite")
    monkeypatch.setattr(live, "get_journal", lambda: journal)
    monkeypatch.setattr(live, "session_manager", manager)
    monkeypatch.setenv("COREL_OUTPUT_ROOT", str(tmp_path))
    return SimpleNamespace(doc=doc, conn=conn, manager=manager, session=session,
                           sid=session.session_id, journal=journal)


def submit(b, request_id="edit", ops=None, **kwargs):
    return live.apply_operations(b.sid, 0, "move", ops or [MOVE], request_id,
                                 record_process=False, **kwargs)


def race(function, count=100):
    ready = threading.Barrier(count, timeout=30)

    def worker(number):
        ready.wait()
        return function(number)

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(worker, range(count)))


def test_tx09_tx10_concurrent_claim_and_live_submit(bridge):
    b = bridge
    claims = race(lambda n: b.journal.claim("direct", {"session_id": "direct"})[1])
    assert claims.count(True) == 1 and claims.count(False) == 99
    with pytest.raises(ValueError, match="REQUEST_ID_REUSED"):
        b.journal.claim("direct", {"session_id": "other"})
    results = race(lambda n: submit(b))
    assert all(r.success or r.code == "REQUEST_ALREADY_RECORDED" for r in results)
    assert sum(r.success and not r.data.get("deduplicated") for r in results) == 1
    assert b.doc.begin_calls == b.doc.end_calls == b.session.revision == 1
    assert b.journal.get("edit")["status"] == "committed"
    mismatches = race(lambda n: submit(b, ops=[dict(MOVE, x=n+100)]))
    assert all(not r.success and r.code == "REQUEST_ID_REUSED" for r in mismatches)
    assert b.doc.begin_calls == 1


@pytest.mark.parametrize("lease", ["live_writer", "active_request"])
def test_tx11_writer_lease_and_read_only_client(tmp_path, lease):
    path = tmp_path / "events.sqlite3"
    journal = Journal(path)
    with getattr(journal, lease)(*(["r"] if lease == "active_request" else [])):
        journal.claim("r", {"session_id": "s"})
        for state in ("queued", "running", "outcome_unknown"):
            journal.set("r", state)
            assert Journal(path).get("r")["status"] == state
            assert Journal(path, read_only=True).get("r")["status"] == state
    assert Journal(path, read_only=True).get("r")["status"] == "outcome_unknown"
    assert Journal(path, recover_stale=False).get("r")["status"] == "outcome_unknown"
    assert Journal(path).get("r")["status"] == "outcome_unknown_after_restart"


def test_tx11_live_writer_lease_covers_apply_preflight_and_commit(bridge, monkeypatch):
    b = bridge
    original = b.journal.set
    observed = []

    def observe(request_id, status, result=None):
        observed.append(Journal(b.journal.path).get(request_id)["status"])
        original(request_id, status, result)

    monkeypatch.setattr(b.journal, "set", observe)
    result = submit(b)
    assert result.success, result.error
    assert observed[0] == "queued" and observed[-1] == "running"


def test_tx11_live_foreign_pid_then_exited_owner(tmp_path):
    path = tmp_path / "events.sqlite3"
    script = """
import os, sys
from core.journal import Journal
j = Journal(sys.argv[1])
j.claim('foreign', {'session_id': 's'})
j.set('foreign', 'running')
print(os.getpid(), flush=True)
sys.stdin.readline()
"""
    with subprocess.Popen([sys.executable, "-s", "-B", "-X", "utf8", "-c", script, str(path)],
                          cwd=ROOT / "server", stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            worker_pid = int(child.stdout.readline())
            row = Journal(path).get("foreign")
            assert row["status"] == "running" and row["owner_pid"] == worker_pid
            assert row["owner_created_at"] and row["owner_instance_id"]
        finally:
            child.stdin.close()
            child.wait(timeout=15)
    assert Journal(path).get("foreign")["status"] == "outcome_unknown_after_restart"


def test_tx11_migration_and_read_only_legacy_history(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE requests(id TEXT PRIMARY KEY,digest TEXT,body TEXT,status TEXT,result TEXT,updated TEXT)")
        db.execute("INSERT INTO requests VALUES ('old','digest',?,'running',NULL,'date')",
                   (json.dumps({"session_id": "s"}),))
    db.close()
    old_bytes = path.read_bytes()
    reader = Journal(path, read_only=True)
    assert reader.history("s")[0]["status"] == "running"
    with pytest.raises((PermissionError, sqlite3.OperationalError)):
        reader.set("old", "committed")
    assert path.read_bytes() == old_bytes
    journal = Journal(path)
    assert journal.history("s")[0]["status"] == "outcome_unknown_after_restart"
    with journal.connect() as db:
        plan = db.execute("EXPLAIN QUERY PLAN SELECT * FROM requests WHERE session_id='s'").fetchall()
        assert any("INDEX" in row[-1] for row in plan)
    journal.claim("another", {"session_id": "other"})
    assert [row["id"] for row in journal.history("s", 1)] == ["old"]
    assert not journal.history("absent")


def test_tx01_implicit_page_frozen_before_queuing(bridge, monkeypatch):
    b = bridge
    original = b.conn.safe_call
    initial_page = b.session.page_id

    def delayed(call, *args, **kwargs):
        monkeypatch.setattr(b.conn, "safe_call", original)
        b.manager.bind_page(b.sid, 1)
        return original(call, *args, **kwargs)

    monkeypatch.setattr(b.conn, "safe_call", delayed)
    result = submit(b)
    assert not result.success and "PAGE_CONFLICT" in result.error
    assert b.journal.get("edit")["body"]["page_id"] == initial_page
    assert b.doc.begin_calls == 0 and b.session.revision == 0


def test_page_rebinding_prunes_only_unreferenced_handles(bridge):
    b = bridge
    first = b.session.page_id
    b.manager._undo[b.sid].append({"before_binding": {"page_id": first}})
    b.manager.bind_page(b.sid, 1)
    second = b.session.page_id
    b.manager._redo[b.sid].append({"after_binding": {"page_id": second}})
    for _ in range(3):
        b.manager.bind_page(b.sid, 1)
    assert b.session.binding_generation == 4
    assert set(b.manager._pages) == {first, second, b.session.page_id}
    b.manager.detach(b.sid)
    assert not b.manager._pages


@pytest.mark.parametrize("bad", [[{}], {}, [{"object_id": "", "properties": []}],
                                [{"object_id": 1, "properties": ["bounds"]}],
                                [{"object_id": "1", "properties": "all"}],
                                [{"object_id": "1", "properties": [" "]}],
                                [{"object_id": "1", "properties": [False]}],
                                [{"object_id": "1", "properties": ["bounds"], "extra": 1}]])
def test_tx05_preflight_rejects_malformed_allowlist(bridge, bad):
    result = submit(bridge, allowed_changes=bad)
    assert not result.success and "allowed_changes" in result.error
    assert bridge.doc.begin_calls == bridge.doc.end_calls == 0


@pytest.mark.parametrize("bad", [dict(MOVE, x=float("inf")), dict(MOVE, shape_id="absent"),
                                 dict(MOVE, shape_id="box"), dict(MOVE, target="absent")])
def test_tx05_last_bad_operation_never_opens_group(bridge, bad):
    result = submit(bridge, ops=[MOVE, bad])
    assert not result.success
    assert bridge.doc.begin_calls == bridge.doc.end_calls == 0


def fail(message):
    def raise_error(*args, **kwargs):
        raise RuntimeError(message)
    return raise_error


@pytest.mark.parametrize("action_fails", [False, True])
def test_tx06_unknown_end_is_never_retried(bridge, action_fails):
    b = bridge

    def end():
        b.doc.end_calls += 1
        raise RuntimeError("end fault")

    b.doc.EndCommandGroup = end
    with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED") as err:
        b.manager.execute(b.sid, fail("action fault") if action_fails else lambda d: None, mutation=True)
    assert ("action fault" if action_fails else "end fault") in str(err.value)
    assert b.doc.end_calls == 1 and b.doc.undo_calls == 0
    assert b.session.recovery_required and not b.conn.app.Optimization


@pytest.mark.parametrize("fault", ["none", "refresh", "optimization", "undo", "mismatch"])
def test_tx06_rollback_verification_preserves_primary(bridge, fault):
    b = bridge
    if fault == "refresh":
        b.conn.app.Refresh = fail("refresh fault")
    if fault == "optimization":
        class App(fixtures.App):
            def __setattr__(self, name, value):
                if name == "Optimization" and not value:
                    raise RuntimeError("restore fault")
                super().__setattr__(name, value)
        b.conn.app.__class__ = App

    def undo():
        b.doc.undo_calls += 1
        if fault == "undo":
            raise RuntimeError("undo fault")
        if fault != "mismatch":
            b.doc.ActivePage.Shapes(1).PositionX = 1

    def action(doc):
        doc.ActivePage.Shapes(1).PositionX = 50
        raise ValueError("primary action fault")

    b.doc.Undo = undo
    with pytest.raises(RuntimeError, match="primary action fault"):
        b.manager.execute(b.sid, action, mutation=True)
    assert b.doc.end_calls == b.doc.undo_calls == 1
    assert b.session.recovery_required is (fault != "none")
    assert b.session.revision == 0


def test_tx07_unverified_closed_write_blocks_all_sessions(bridge, monkeypatch):
    b = bridge
    peer = b.manager.attach_active()
    read = sessions._document_fingerprint

    def readback(doc):
        if doc.end_calls:
            raise ValueError("readback failure")
        return read(doc)

    monkeypatch.setattr(sessions, "_document_fingerprint", readback)
    with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
        b.manager.execute(b.sid, lambda d: None, mutation=True)
    monkeypatch.setattr(sessions, "_document_fingerprint", read)
    assert b.doc.undo_calls == 0 and b.session.recovery_required
    for sid in [peer.session_id, b.manager.attach_active().session_id]:
        with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
            b.manager.execute(sid, lambda d: None, mutation=True)
    assert b.doc.begin_calls == 1


def test_tx08_commit_persistence_failure_has_typed_unknown_outcome(bridge, monkeypatch):
    b = bridge
    original = b.journal.set

    def disk_fault(request_id, status, result=None):
        if status == "committed":
            raise OSError("disk full")
        original(request_id, status, result)

    monkeypatch.setattr(b.journal, "set", disk_fault)
    result = submit(b)
    assert not result.success and result.code == "OUTCOME_UNKNOWN" and result.retryable is False
    assert result.details["native_committed"] and result.details["recovery_required"]
    assert result.details["request_id"] == "edit"
    assert b.session.revision == 1 and b.session.recovery_required
    assert b.journal.get("edit")["status"] == "outcome_unknown"
    recovery = live.get_operation_status("edit").data["result"]
    assert recovery["native_committed"] and recovery["recovery_required"]
    assert b.doc.end_calls == 1 and b.doc.undo_calls == 0
    assert not submit(b).success
    with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
        b.manager.execute(b.sid, lambda d: None, mutation=True)
    assert b.doc.begin_calls == 1


@pytest.mark.parametrize("redo", [False, True])
@pytest.mark.parametrize("flag,reason", [("paused", "PAUSED"), ("recovery_required", "RECOVERY_REQUIRED")])
def test_tx13_history_gates_before_native_call(bridge, flag, reason, redo):
    b = bridge
    b.manager.execute(b.sid, lambda d: None, mutation=True)
    if redo:
        b.manager.undo(b.sid)
    before = (b.doc.undo_calls, b.doc.redo_calls)
    setattr(b.session, flag, True)
    with pytest.raises(RuntimeError, match=reason):
        b.manager.undo(b.sid, redo=redo)
    assert (b.doc.undo_calls, b.doc.redo_calls) == before


def test_tx13_peer_recovery_lock_blocks_history_save_and_close(bridge):
    b = bridge
    peer = b.manager.attach_active()
    b.manager.execute(peer.session_id, lambda d: None, mutation=True)
    b.session.recovery_required = True
    with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
        b.manager.undo(peer.session_id)
    with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
        b.manager.close(peer.session_id, expected_revision=1)
    save = live.save_current_document(peer.session_id)
    assert "RECOVERY_REQUIRED" in save.error
    assert b.doc.undo_calls == 0
    assert live.inspect_document(peer.session_id).success


def test_tx14_pause_resume_human_change_invalidates_prior_revision(bridge):
    b = bridge
    assert live.set_execution_paused(b.sid, True).success
    b.doc.ActivePage.Shapes(1).PositionX = 77
    assert live.set_execution_paused(b.sid, False).success
    assert not b.session.paused and b.session.revision == 1
    assert b.session.fingerprint == sessions._document_fingerprint(b.doc)
    assert live.set_execution_paused(b.sid, False).success and b.session.revision == 1
    assert submit(b).code == "REVISION_CONFLICT" and b.doc.begin_calls == 0


@pytest.mark.parametrize("tool", ["query_objects", "inspect_document", "inspect_objects"])
def test_failed_or_unstable_read_does_not_refresh_fingerprint(bridge, monkeypatch, tool):
    b = bridge
    before = b.session.fingerprint
    read = sessions.semantic_document
    calls = 0

    def changing(doc):
        nonlocal calls
        calls += 1
        if calls == 2:
            doc.ActivePage.Shapes(1).PositionX += 10
        return read(doc)

    monkeypatch.setattr(sessions, "semantic_document", changing)
    result = getattr(live, tool)(b.sid)
    assert not result.success and b.session.fingerprint == before


def test_tx12_reconnect_invalidates_every_old_session_before_native_access(bridge):
    b = bridge
    other = b.manager.attach_active()
    assert b.session.host_pid == 77 and b.session.instance_generation == 1
    b.conn.instance_generation += 1
    b.conn.host_pid += 1
    b.conn.app.Documents = None
    for sid in (b.sid, other.session_id):
        with pytest.raises(RuntimeError, match="STALE_SESSION"):
            b.manager.execute(sid, fail("wrong instance"), mutation=True)
    assert not b.manager.list_sessions()
    assert b.doc.begin_calls == 0


def fake_apartment(monkeypatch):
    module = SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None,
                             PumpWaitingMessages=lambda: None)
    monkeypatch.setattr(connection, "pythoncom", module, raising=False)
    return module


def test_tx12_writer_mutex_rotates_on_sta_for_process_and_window(monkeypatch):
    fake_apartment(monkeypatch)
    app = SimpleNamespace(AppWindow=SimpleNamespace(Handle=31), Version="21", Documents=[])
    app.Documents = SimpleNamespace(Count=0)
    events = []
    unavailable = set()

    def record(action, name):
        events.append((action, name, threading.get_ident()))

    def mutex(_, owned, name):
        record("create", name)
        return SimpleNamespace(name=name, Close=lambda: record("close", name))

    win_events = SimpleNamespace(CreateMutex=mutex, ReleaseMutex=lambda m: record("release", m.name),
                                 WaitForSingleObject=lambda m, ms: 258 if m.name in unavailable else 0,
                                 WAIT_OBJECT_0=0, WAIT_ABANDONED=128)
    processes = SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (1, 77 if hwnd == 31 else 78))
    monkeypatch.setitem(sys.modules, "win32event", win_events)
    monkeypatch.setitem(sys.modules, "win32process", processes)
    monkeypatch.setattr(connection, "win32com", SimpleNamespace(client=SimpleNamespace(
        GetActiveObject=lambda name: app, gencache=SimpleNamespace(EnsureDispatch=lambda obj: obj))), raising=False)
    monkeypatch.setattr(connection, "load_from_application", lambda app: None)
    monkeypatch.setattr("core.native_style_reader.bind_native_reader", lambda app: (None, {}))
    conn = connection.CorelDrawConnection()
    try:
        assert conn.connect(), conn.status.last_error
        generation = conn.instance_generation
        assert conn.host_pid == 77 and conn.connect() and conn.instance_generation == generation
        app.AppWindow.Handle = 32
        assert conn.connect() and conn.host_pid == 78 and conn.instance_generation == generation + 1
        app.AppWindow.Handle = 33
        assert conn.is_alive() and conn.instance_generation == generation + 2
        assert conn.status.instance_id == "pid:78/hwnd:33"
        assert [name for op, name, _ in events if op == "create"] == [
            r"Local\CorelAgentWriter-77", r"Local\CorelAgentWriter-78", r"Local\CorelAgentWriter-78"]
        unavailable.add(r"Local\CorelAgentWriter-77")
        app.AppWindow.Handle = 31
        assert not conn.connect() and "already controls this CorelDRAW window" in conn.status.last_error
        assert not conn.safe_call(lambda: pytest.fail("unowned writer"))["success"]
    finally:
        conn.disconnect()
    assert not conn._com_thread.is_alive()
    assert [name for op, name, _ in events if op == "release"] == [
        r"Local\CorelAgentWriter-77", r"Local\CorelAgentWriter-78", r"Local\CorelAgentWriter-78"]
    assert all(thread == conn._com_thread.ident for _, _, thread in events)


def test_singleton_get_and_init_share_one_instance(monkeypatch):
    created, closed = [], []

    class Fake:
        def __init__(self, config=None):
            created.append(self)

        def connect(self):
            return True

        def disconnect(self):
            closed.append(self)

    monkeypatch.setattr(connection, "_connection", None)
    monkeypatch.setattr(connection, "CorelDrawConnection", Fake)

    def get(number):
        if number % 2:
            assert connection.init_connection()
        return connection.get_connection()

    results = race(get)
    connection.close_connection()
    assert created == closed == [results[0]]
    assert all(client is results[0] for client in results)


def test_default_write_never_retries_and_sta_is_bounded(monkeypatch):
    fake_apartment(monkeypatch)
    conn = connection.CorelDrawConnection(connection.ConnectionConfig(max_retries=3))
    attempts = []

    def write():
        attempts.append(1)
        raise RuntimeError("operation failed")

    try:
        assert 0 < conn._com_thread._queue.maxsize <= 256
        assert not conn.safe_call(write)["success"]
        assert attempts == [1]
        assert conn.safe_call(lambda: conn.safe_call(lambda: 42)["result"])["result"] == 42
    finally:
        conn.close()
    assert not conn._com_thread.is_alive()


def test_startup_failure_reaches_constructor_without_waiting_forever(monkeypatch):
    fake_apartment(monkeypatch)
    monkeypatch.setattr(connection.pythoncom, "CoInitialize", fail("initialization fault"))
    with pytest.raises(RuntimeError, match="initialization fault"):
        connection.CorelDrawConnection()


def saved_drawing(bridge, directory):
    source = directory / "source.cdr"
    source.write_bytes(b"saved drawing")
    doc = bridge.doc
    doc.FilePath, doc.FileName, doc.FullFileName = str(directory), source.name, str(source)
    doc.Dirty = False
    return source


@pytest.mark.parametrize("failure", ["open", "mismatch", "association", "journal", None])
def test_tx15_checkpoint_publish_only_after_proof(bridge, tmp_path, monkeypatch, failure):
    b = bridge
    source = saved_drawing(b, tmp_path)
    path = tmp_path / "convenience.cdr"
    path.write_bytes(b"previous checkpoint")
    stages = []
    closed = []

    def reopen(filename):
        stages.append((Path(filename), path.read_bytes()))
        if failure == "open":
            raise RuntimeError("cannot open stage")
        doc = native.Document()
        doc.FullFileName = filename
        doc.Activate = lambda: None
        doc.Close = lambda: closed.append(filename)
        if failure != "mismatch":
            doc.pages_list = b.doc.pages_list
            doc.ActivePage = b.doc.ActivePage
        if failure == "association":
            b.doc.FileName = "retargeted.cdr"
        return doc

    if failure == "journal":
        monkeypatch.setattr(b.journal, "add_checkpoint", fail("journal unavailable"))
    b.conn.app.OpenDocument = reopen
    result = live.save_document_copy(b.sid, str(path), overwrite=True)
    assert stages and stages[0][0] != path and stages[0][1] == b"previous checkpoint"
    assert not stages[0][0].exists() and source.read_bytes() == b"saved drawing"
    assert bool(closed) == (failure != "open")
    if failure:
        assert not result.success and path.read_bytes() == b"previous checkpoint"
    else:
        assert result.success, result.error
        receipt = b.journal.checkpoint(result.data["result"]["checkpoint_id"], b.sid)["receipt"]
        assert path.read_bytes() == source.read_bytes() == Path(receipt["path"]).read_bytes()
        assert receipt["requested_path"] == str(path) and receipt["native_reopen_verified"]


def test_tx16_restore_post_open_failure_retains_stage_and_copy(bridge, tmp_path):
    b = bridge
    source = saved_drawing(b, tmp_path)
    checkpoint = b.journal.add_checkpoint(b.sid, {**live._file_receipt(source), "source_path": str(source),
        "native_reopen_verified": True, "association_preserved": True, "content_fingerprint": "different"})
    opened = []

    def open_copy(path):
        opened.append(path)
        return native.Document()

    b.conn.app.OpenDocument = open_copy
    result = live.restore_checkpoint(b.sid, checkpoint["checkpoint_id"], "restore")
    row = b.journal.get("restore")
    assert not result.success and row["status"] == "recovery_required"
    assert row["result"]["stage"] == result.details["stage"] == "verify_restored_document"
    assert result.details["opened"] and result.details["path"] == opened[0]
    assert Path(opened[0]).read_bytes() == source.read_bytes()
    assert not live.restore_checkpoint(b.sid, checkpoint["checkpoint_id"], "restore").success
    assert len(opened) == 1


@pytest.mark.parametrize("fmt", ["png", "jpeg", "jpg", "svg", "dxf"])
def test_non_pdf_export_supplies_bound_identity_if_supported(bridge, tmp_path, monkeypatch, fmt):
    b = bridge
    called = []

    def export(path, *, doc=None, page=None, **kwargs):
        called.append((doc, page, kwargs))
        return live.ToolResult.ok("test", path=path)

    name = "export_" + ("jpeg" if fmt == "jpg" else fmt)
    monkeypatch.setattr(live.export_tools, name, export)
    file = tmp_path / ("copy." + fmt)
    result = live.export_document(b.sid, fmt, str(file))
    assert result.success, result.error
    assert called == [(b.doc, b.doc.ActivePage, {} if fmt in {"svg", "dxf"} else {"dpi": 300})]
    monkeypatch.setattr(live.export_tools, name, lambda path, dpi=300: live.ToolResult.ok("old", path=path))
    assert live.export_document(b.sid, fmt, str(file)).success


def test_agent_compact_order_and_structured_schemas(monkeypatch):
    from agent import runner

    monkeypatch.setattr(connection, "init_connection", lambda: pytest.fail("registration called COM"))
    monkeypatch.setattr(runner, "_TOOL_REGISTRY", {})
    runner._register_tools()
    assert list(runner._TOOL_REGISTRY) == TOOLS
    schemas = {name: runner._build_tool_def_anthropic(fn)["input_schema"]
               for name, fn in runner._TOOL_REGISTRY.items()}
    ops = schemas["apply_operations"]
    assert ops["properties"]["operations"]["type"] == "array"
    items = ops["properties"]["operations"]["items"]
    assert items["discriminator"]["propertyName"] == "op"
    primitive = ops["$defs"]["CreatePrimitive"]
    assert primitive["properties"]["bounds"]["$ref"] == "#/$defs/Bounds"
    assert schemas["merge_csv_records"]["properties"]["field_map"]["additionalProperties"]["type"] == "array"
    assert "request_id" in ops["required"] and "page_id" not in ops["required"]
    assert runner._build_tool_def_openai(live.apply_operations)["function"]["parameters"] == ops
    json.dumps(schemas, allow_nan=False)


@pytest.mark.parametrize("name", ["export_preview_png", "render_preview", "view_document"])
def test_agent_handles_inline_and_file_previews(monkeypatch, tmp_path, name):
    from agent import runner

    image = b"\x89PNG\r\n\x1a\nfixture"
    encoded = base64.b64encode(image).decode()
    path = tmp_path / "test.png"
    path.write_bytes(image)
    if name == "view_document":
        value = [SimpleNamespace(type="text", text='{"success":true,"data":{"revision":7}}'),
                 SimpleNamespace(type="image", data=encoded, mimeType="image/png")]
    elif name == "render_preview":
        value = live.ToolResult.ok("test", result={"path": str(path)})
    else:
        value = live.ToolResult.ok("test", path=str(path))
    monkeypatch.setattr(runner, "_TOOL_REGISTRY", {name: lambda: value})
    result, filename, data = runner._execute_with_preview(name, {})
    assert data == encoded and result["success"]
    assert encoded not in json.dumps(result)
    if name == "view_document":
        assert result["data"]["revision"] == 7
    else:
        assert filename == str(path)


def test_timeout_keeps_outstanding_lease_until_the_actual_sta_callback(bridge, monkeypatch):
    b = bridge
    queue = []
    original = b.conn.safe_call

    def delayed(fn, **kwargs):
        queue.append(fn)
        return {"success": False, "error": "COM call timed out after 1s"}

    monkeypatch.setattr(b.conn, "safe_call", delayed)
    result = submit(b)
    assert result.code == "OUTCOME_UNKNOWN" and not result.retryable
    assert Journal(b.journal.path).get("edit")["status"] == "outcome_unknown"
    assert not submit(b).success
    assert len(queue) == 1 and b.doc.begin_calls == 0
    monkeypatch.setattr(b.conn, "safe_call", original)
    queue.pop()()
    assert Journal(b.journal.path).get("edit")["status"] == "committed"
    assert submit(b).data["deduplicated"] and b.doc.begin_calls == 1


def test_immediate_queue_rejection_does_not_leave_a_phantom_writer(bridge, monkeypatch):
    b = bridge
    monkeypatch.setattr(b.conn, "safe_call", lambda *a, **kw: {
        "success": False, "error": "STA_QUEUE_FULL: operation was not submitted"})
    result = submit(b)
    assert not result.success and b.doc.begin_calls == 0
    assert b.journal.get("edit")["status"] == "rejected_or_rolled_back"


def test_full_sta_queue_refuses_new_work_and_drains_accepted_work(monkeypatch):
    fake_apartment(monkeypatch)
    sta = connection._COMThread()
    started, release = threading.Event(), threading.Event()
    completed = []

    def block():
        started.set()
        assert release.wait(10)

    sta.start_and_wait()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(sta.call, block)
            try:
                assert started.wait(5)
                for n in range(sta._queue.maxsize):
                    sta._queue.put_nowait(connection._COMTask(completed.append, (n,), {}))
                with pytest.raises(RuntimeError, match="STA_QUEUE_FULL"):
                    sta.call(fail("rejected task ran"), timeout=.2)
                sta.shutdown(wait=False)
            finally:
                release.set()
            first.result(timeout=5)
    finally:
        sta.shutdown()
    assert not sta.is_alive() and completed == list(range(sta._queue.maxsize))


def test_stale_owner_creation_time_and_stop_guards(tmp_path, monkeypatch):
    import runpy
    import importlib.util

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "shared-service.json").write_text('{"pid": 42}', encoding="utf8")
    path = tmp_path / "output" / "events.sqlite3"
    journal = Journal(path)
    journal.claim("restart", {"session_id": "s"})
    with journal.connect() as db:
        db.execute("UPDATE requests SET owner_pid=?,owner_created_at='older process'", (os.getppid(),))
    assert Journal(path).get("restart")["status"] == "outcome_unknown_after_restart"
    spec = importlib.util.spec_from_file_location("track1_manage", ROOT / "scripts" / "manage.py")
    manage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(manage)
    monkeypatch.setattr(manage, "process_info", lambda pid: object())
    monkeypatch.setattr(manage, "owns_process", lambda *a: True)
    monkeypatch.setattr(manage, "terminate_owned", fail("stop must not run"))
    with pytest.raises(RuntimeError, match="restart .*outcome_unknown_after_restart"):
        manage.stop(tmp_path, check_only=True)
    state = runpy.run_path(str(ROOT / "scripts" / "service_state.py"))
    assert state["pending_requests"](path) == [{"request_id": "restart", "status": "outcome_unknown_after_restart"}]


def test_recovery_lock_survives_detach_but_does_not_follow_new_host(bridge):
    b = bridge
    b.doc.EndCommandGroup = fail("end fault")
    with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
        b.manager.execute(b.sid, lambda doc: None, mutation=True)
    b.manager.detach(b.sid)
    peer = b.manager.attach_active()
    assert peer.recovery_required
    b.conn.host_pid += 1
    b.conn.instance_generation += 1
    new = b.manager.attach_active()
    assert not new.recovery_required
    assert set(b.manager._pages) == {new.page_id}
    with pytest.raises(RuntimeError, match="STALE_SESSION"):
        b.manager.get(peer.session_id)


def test_resume_invalidates_stale_revision_even_after_paused_inspection(bridge):
    b = bridge
    assert live.set_execution_paused(b.sid, True).success
    b.doc.ActivePage.Shapes(1).PositionX += 5
    assert live.inspect_document(b.sid).success
    assert live.set_execution_paused(b.sid, False).success
    assert b.session.revision == 1 and submit(b).code == "REVISION_CONFLICT"


@pytest.mark.parametrize("op", [
    dict(op="shape.group", name="self", shape_ids=["box", "self"]),
    dict(op="connector.create", source_id="box", target_id="self", name="self"),
    dict(op="fill.copy", target="created", source_id="missing"),
    dict(op="text.set_content", target="created", value="wrong type"),
    dict(op="bitmap.crop", target="created", rect=BOUNDS),
])
def test_tx05_late_invalid_virtual_dependencies_never_open_native_group(bridge, op):
    result = submit(bridge, ops=[dict(op="shape.create_rectangle", name="created", bounds=BOUNDS), op])
    assert not result.success
    assert bridge.doc.begin_calls == 0


def test_tx05_valid_property_set_and_integral_float_channels(bridge):
    result = submit(bridge, allowed_changes=[{"object_id": "1", "properties": {"bounds"}}])
    assert result.success, result.error
    assert bridge.journal.get("edit")["body"]["allowed_changes"][0]["properties"] == ["bounds"]
    assert validate_batch([dict(op="fill.set_rgb", shape_id="1", value=[255.0, 1.0, 0])])[0]["value"] == [255, 1, 0]


def test_tx11_cross_process_lock_alone_protects_running_writer(tmp_path):
    journal = Journal(tmp_path / "lease.sqlite")
    probe = """
import sys
from core import journal
journal.is_process_alive = lambda pid, created_at: False
print(journal.Journal(sys.argv[1]).get('r')['status'])
"""
    def inspect_from_another_process():
        return subprocess.check_output([sys.executable, "-s", "-B", "-X", "utf8", "-c", probe,
                                        str(journal.path)], cwd=ROOT / "server", timeout=15).strip()

    with journal.live_writer():
        journal.claim("r", {"session_id": "s"})
        journal.set("r", "running")
        assert inspect_from_another_process() == b"running"
    assert inspect_from_another_process() == b"outcome_unknown_after_restart"


def test_tx11_sqlite_busy_then_success_keeps_one_claim(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "busy.sqlite")
    blocker = sqlite3.connect(journal.path)
    try:
        blocker.execute("BEGIN IMMEDIATE")
        released = []
        def release_on_busy_retry(delay):
            blocker.rollback()
            released.append(delay)

        monkeypatch.setattr("core.journal.time.sleep", release_on_busy_retry)
        assert journal.claim("retry", {"session_id": "s"})[1]
        assert released and not journal.claim("retry", {"session_id": "s"})[1]
    finally:
        blocker.close()


def test_failed_read_completion_does_not_accept_a_new_baseline(bridge):
    b = bridge
    old = b.session.fingerprint
    b.doc.ActivePage.Shapes(1).PositionX += 1
    with pytest.raises(RuntimeError, match="delivery failed"):
        b.manager.execute(b.sid, lambda doc: None, refresh_fingerprint=True,
                          on_complete=fail("delivery failed"))
    assert b.session.fingerprint == old and not b.session.recovery_required


def test_explicit_page_rejected_at_submission_boundary(bridge):
    assert submit(bridge, page_id="no-longer-bound").code == "PAGE_CONFLICT"
    assert bridge.doc.begin_calls == 0


def test_unconfirmed_checkpoint_open_does_not_claim_rollback(bridge, tmp_path):
    b = bridge
    source = saved_drawing(b, tmp_path)
    checkpoint = b.journal.add_checkpoint(b.sid, {**live._file_receipt(source), "source_path": str(source),
        "native_reopen_verified": True, "association_preserved": True, "content_fingerprint": "fixture"})
    b.conn.app.OpenDocument = fail("open returned an error")
    result = live.restore_checkpoint(b.sid, checkpoint["checkpoint_id"], "open-fault")
    assert not result.success and result.code == "OUTCOME_UNKNOWN"
    receipt = b.journal.get("open-fault")
    assert receipt["status"] == "outcome_unknown"
    assert receipt["result"]["stage"] == "open_working_copy"
    assert receipt["result"]["opened"] is None
    assert Path(receipt["result"]["path"]).read_bytes() == source.read_bytes()
