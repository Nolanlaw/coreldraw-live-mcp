"""Cold entry, compatibility facades and portable launcher checks. No native actions."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tomllib
from types import SimpleNamespace

import pytest

from test_coreldraw_phase1_tx_protocol import MOVE, bridge, submit

ROOT = Path(__file__).resolve().parents[1]
PYTHON = [sys.executable, "-s", "-B", "-X", "utf8"]


def load(relative):
    spec = importlib.util.spec_from_file_location("entry_test_" + Path(relative).stem, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def probe(source):
    p = subprocess.run([*PYTHON, "-c", source], cwd=ROOT, capture_output=True, timeout=30)
    assert p.returncode == 0 and not p.stderr, p.stderr.decode(errors="replace")


def test_lazy_package_exports():
    probe("""
import sys
import server, server.core
heavy = {"pydantic", "win32com", "pythoncom"}
assert not heavy.intersection(sys.modules)
assert not any(m.endswith((".connection", ".models", ".retry")) for m in sys.modules if m.startswith("server."))
assert len(server.__all__) == 16 and server.__all__ == server.core.__all__
from server import CorelDrawConnection, with_retry
from server.core import CorelDrawConnection as native, with_retry as retry
assert native is CorelDrawConnection and retry is with_retry
assert not heavy.intersection(sys.modules)
for name in server.__all__:
    assert name in dir(server) and getattr(server, name) is getattr(server.core, name)
assert not hasattr(server, "unknown") and not hasattr(server.core, "unknown")
assert "pydantic" in sys.modules and not {"win32com", "pythoncom"}.intersection(sys.modules)
""")


def test_standalone_entry_and_status_avoid_write_stack():
    probe("""
import sys
from types import SimpleNamespace
sys.path.insert(0, "server")
import core
assert not {"pydantic", "win32com", "pythoncom"}.intersection(sys.modules)
from core import get_connection, connection, sessions
from tools import live
assert get_connection is connection.get_connection
assert live.session_manager is sessions.session_manager
live.get_connection = lambda: SimpleNamespace(status=SimpleNamespace(version="21", instance_id="fixture"))
live.session_manager = SimpleNamespace(list_documents=lambda: [], list_sessions=lambda: [])
live.get_journal = lambda: SimpleNamespace(history=lambda *a: [], recorded_sessions=lambda: [])
assert live.corel_status().success
assert live.corel_capabilities().success
assert live.get_execution_state().success
banned = {"core.contracts", "core.operations", "core.batch_compiler", "core.verification", "pythoncom", "win32com"}
assert not banned.intersection(sys.modules), banned.intersection(sys.modules)
""")


def test_real_registration_order_and_catalog_guards(monkeypatch):
    monkeypatch.setenv("COREL_TOOL_PROFILE", "compact")
    monkeypatch.setenv("FASTMCP_CHECK_FOR_UPDATES", "off")
    entry = load("server/server.py")
    names = []
    monkeypatch.setattr(entry, "_register_tool", lambda fn: names.append(fn.__name__))
    monkeypatch.setattr(entry, "init_connection", lambda: pytest.fail("registration attempted connection"))
    entry.register_tools()
    raw = (ROOT / "server/generated/catalog.json").read_bytes()
    tools = json.loads(raw)["tools"]
    assert names == [t["name"] for t in tools]
    assert len(names) == len(set(names)) == 34
    assert len(raw) <= 32768 and b"$ref" not in raw
    builder = load("scripts/build_catalog.py")
    schema = next(t["inputSchema"] for t in tools if t["name"] == "apply_operations")
    ops = schema["properties"]["operations"]["items"]["properties"]["op"]["enum"]
    builder.validate_compact(raw, ops)
    for invalid in (raw.ljust(32769), raw.replace(b"request_id", b"$ref"),
                    json.dumps({"tools": tools[:-1]}).encode()):
        with pytest.raises(ValueError):
            builder.validate_compact(invalid, ops)
    with pytest.raises(ValueError, match="147"):
        builder.validate_compact(raw, ops[:-1])


def test_connection_and_agent_forward_patches(monkeypatch):
    from agent import runner, tool_registry
    from core import connection, connection_host, connection_sta

    original = connection.pythoncom
    with monkeypatch.context() as patch:
        fake = SimpleNamespace(CoInitialize=lambda: "test")
        patch.setattr(connection, "pythoncom", fake)
        patch.setattr(connection, "win32com", fake)
        assert connection_sta.pythoncom.CoInitialize() == "test" and connection_host.win32com is fake
        patch.delattr(connection, "pythoncom")
        assert not hasattr(connection_sta, "pythoncom")
        patch.setattr(runner, "_TOOL_REGISTRY", {"mock": lambda: {"success": True}})
        assert runner._execute_tool("mock", {})["success"]
        assert runner._TOOL_REGISTRY is tool_registry._TOOL_REGISTRY
    assert connection.pythoncom is connection_sta.pythoncom is original


def test_manual_diagnostic_is_opt_in(monkeypatch):
    import test_e2e
    from manual_steps import base, document, geometry

    assert test_e2e.__test__ is False
    for part in (base, document, geometry):
        for name, function in vars(part).items():
            if name.startswith("test_step"):
                assert getattr(test_e2e, name) is function
    monkeypatch.setattr(test_e2e, "get_connection", lambda: "fake")
    assert all(module.get_connection() == "fake" for module in (base, document, geometry))


@pytest.mark.parametrize("fault", [True, False])
def test_https_private_per_launch_cleanup(tmp_path, monkeypatch, fault):
    https = load("server/server_https.py")
    monkeypatch.setattr(sys, "argv", ["server_https.py"])
    monkeypatch.setattr(https.tempfile, "tempdir", str(tmp_path))
    dirs = []

    def generate(cert, key):
        folder = Path(cert).parent
        assert folder == Path(key).parent and folder.parent == tmp_path and not list(folder.iterdir())
        dirs.append(folder)
        Path(key).write_bytes(b"fake")
        if fault:
            raise OSError("cert failed")
        Path(cert).write_bytes(b"fake")

    monkeypatch.setattr(https, "generate_self_signed_cert", generate)
    monkeypatch.setattr(https, "_serve", lambda args, cert, key: None)
    for _ in range(2):
        if fault:
            with pytest.raises(OSError, match="cert failed"):
                https.main()
        else:
            https.main()
    assert len(set(dirs)) == 2 and not any(p.exists() for p in dirs)


def test_host_backups_merge_and_repeat(tmp_path, monkeypatch):
    hosts = load("scripts/configure_hosts.py")
    home, root = tmp_path / "home", tmp_path / "project"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(hosts, "ROOT", root)
    (root / "integrations").mkdir(parents=True)
    for name in ("codex.toml", "dsh.patch.yml"):
        (root / "integrations" / name).write_bytes((ROOT / "integrations" / name).read_bytes())
    project = root / ".codex/config.toml"
    originals = {
        home / ".codex/config.toml": b'model="keep"\n',
        home / ".dsh/profiles/desktop/cordis.patch.yml": b"keep: yes\n",
        project: (b'[mcp_servers.coreldraw_local]\ncommand="python"\n[mcp_servers.coreldraw_local.env]\n'
                  b'OLD="old"\n[mcp_servers.other]\ncommand="keep"\n'),
    }
    for path, data in originals.items():
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
    monkeypatch.setattr(sys, "argv", ["configure_hosts.py"])
    hosts.main()
    assert all(p.read_bytes() == d for p, d in originals.items())
    assert not list(tmp_path.rglob("*.bak"))
    monkeypatch.setattr(sys, "argv", ["configure_hosts.py", "--apply"])
    hosts.main()
    for path, data in originals.items():
        backup, = path.parent.glob(path.name + ".*.bak")
        assert backup.read_bytes() == data and backup.name[1 + len(path.name):][:8].isdigit()
    merged = tomllib.loads(project.read_text(encoding="utf-8"))["mcp_servers"]
    assert merged["other"]["command"] == "keep" and merged["coreldraw_local"]["url"].endswith(":18765/mcp")
    assert "env" not in merged["coreldraw_local"]
    hosts.main()
    assert len(list(tmp_path.rglob("*.bak"))) == 3
    with pytest.raises(RuntimeError, match="concurrently"):
        hosts.atomic_replace(project, originals[project], b"wrong")


def test_manage_refuses_non_windows_native_paths(monkeypatch, tmp_path):
    manager = load("scripts/manage.py")
    monkeypatch.setattr(manager, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(manager.subprocess, "run", lambda *a, **k: pytest.fail("process started"))
    for function, args in ((manager.process_info, (123,)), (manager.terminate_owned, (tmp_path, {}, None)),
                           (manager.stop, (tmp_path,))):
        with pytest.raises(RuntimeError, match="Windows"):
            function(*args)
    assert manager.client_config(18765)["generic_http"]["transport"] == "streamable-http"


def test_lazy_facade_restores_consumers_loaded_inside_patch():
    probe("""
import sys
from unittest.mock import patch
sys.path.insert(0, "server")
from core.sessions import session_manager
from tools import live
assert "session_manager" not in vars(live)
for _ in range(2):
    temporary = object()
    with patch.object(live, "session_manager", temporary):
        from tools.live_parts import commit, common, documents
        assert commit.session_manager is documents.session_manager is common.session_manager is temporary
    assert live.session_manager is commit.session_manager is common.session_manager is session_manager
    assert documents.session_manager is session_manager
""")


def test_session_stops_before_second_operation_if_owner_disappears(bridge):
    target = bridge.doc.ActivePage.Shapes(1)
    original = target.SetPosition
    moves = []

    def remove_document(x, y):
        moves.append(x)
        original(x, y)
        bridge.conn.app.Documents.values.clear()

    target.SetPosition = remove_document
    result = submit(bridge, ops=[dict(MOVE), dict(MOVE, x=31)])
    assert result.code == "RECOVERY_REQUIRED" and moves == [20]
    assert bridge.doc.undo_calls == bridge.session.revision == 0
    assert bridge.journal.get("edit")["status"] == "recovery_required"


def test_existing_document_alias_is_never_closed_on_open_failure(bridge, tmp_path):
    path = tmp_path / "other.cdr"
    path.write_bytes(b"fixture")
    bridge.doc.Dirty = False
    closed = []
    bridge.doc.Close = lambda: closed.append(True)
    bridge.conn.app.OpenDocument = lambda filename: bridge.doc
    with pytest.raises(RuntimeError):
        bridge.manager.open_file(path)
    assert not closed and len(bridge.manager.list_sessions()) == 1


@pytest.mark.parametrize("field,raw", [("result", "[]"), ("body", '{"operations":null}')])
def test_malformed_receipt_shape_does_not_block_listing(bridge, field, raw):
    from tools import live

    body = {"session_id": bridge.sid}
    for rid in ("good", "bad"):
        bridge.journal.claim(rid, body)
        bridge.journal.set(rid, "committed", {"preview": {"path": "image.png"}})
    with bridge.journal.connect() as db:
        db.execute(f"UPDATE requests SET {field}=? WHERE id='bad'", (raw,))
    result = live.get_execution_state()
    assert result.success, result.error
    bad, good = result.data["history"]
    assert bad["corrupt"] and not bad["replayable"] and good["replayable"]
    for read in (lambda: bridge.journal.get("bad"), lambda: bridge.journal.claim("bad", body),
                 lambda: bridge.journal.committed(bridge.sid)):
        with pytest.raises(ValueError):
            read()


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_agent_turns_use_patched_registry(monkeypatch, provider):
    from agent import runner

    calls = []

    def mock_tool(value: str):
        calls.append(value)
        return {"success": True}

    monkeypatch.setattr(runner, "_TOOL_REGISTRY", {"mock_tool": mock_tool})
    agent = runner.SignageAgent(provider=provider, api_key="local-fixture")
    if provider == "anthropic":
        use = SimpleNamespace(type="tool_use", name="mock_tool", input={"value": "ok"}, id="call")
        first = SimpleNamespace(stop_reason="tool_use", content=[use])
        last = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="done")])
    else:
        function = SimpleNamespace(name="mock_tool", arguments='{"value":"ok"}')
        message = SimpleNamespace(content="", tool_calls=[SimpleNamespace(id="call", function=function)])
        first = SimpleNamespace(choices=[SimpleNamespace(message=message)])
        done = SimpleNamespace(content="done", tool_calls=None)
        last = SimpleNamespace(choices=[SimpleNamespace(message=done, finish_reason="stop")])
    replies = iter([first, last, first, last])
    client = SimpleNamespace(create=lambda **kw: next(replies))
    agent._client = SimpleNamespace(messages=client, chat=SimpleNamespace(completions=client))
    assert agent.run_single("example", system_prompt="prompt")["message"] == "done"
    events = list(agent.run_single_stream("example", system_prompt="prompt"))
    assert events[-1]["type"] == "final" and events[-1]["message"] == "done"
    assert calls == ["ok", "ok"]


def test_mixed_import_layouts_share_public_connection():
    probe("""
import sys
sys.path.insert(1, "server")
import server, server.core, core
from core import connection
assert server.get_connection is server.core.get_connection is connection.get_connection
assert not {"win32com", "pythoncom", "pydantic"}.intersection(sys.modules)
for name in core.__all__:
    assert getattr(core, name) is getattr(server, name)
""")


def test_lifecycle_edit_cannot_rebind_a_replaced_page(bridge, monkeypatch):
    from copy import copy

    collection = type(bridge.doc.Pages)
    monkeypatch.setattr(collection, "Item", collection.__call__, raising=False)

    def replace(doc, before):
        doc.pages_list[0] = copy(doc.ActivePage)
        return {"operations": [{"op": "page.duplicate", "bound_page_index": 1, "page_order": [1, "copy"]}]}

    with pytest.raises(RuntimeError, match="RECOVERY_REQUIRED"):
        bridge.manager.execute(bridge.sid, replace, mutation=True, changes_pages=True,
                               with_before_snapshot=True, postflight=lambda *args: args[-1])
    assert bridge.session.recovery_required and bridge.session.revision == 0


@pytest.mark.parametrize("bad", [{"engine": "invented"}, {"palette_colors": True},
                                 {"text_exclusions": [[[float("inf")]]]}])
def test_offline_unions_and_literals_checked_before_handler(monkeypatch, bad):
    from frontend import offline_dispatch

    def forbidden(**kwargs):
        pytest.fail("invalid offline request reached handler")

    monkeypatch.setitem(offline_dispatch._OFFLINE, "analyze_reference_image", (forbidden, "failed"))
    payload = offline_dispatch.dispatch("analyze_reference_image",
                                        dict(source_path="x", destination_path="y", overwrite=True, **bad))
    assert payload["code"] == "INVALID_ARGUMENTS"
