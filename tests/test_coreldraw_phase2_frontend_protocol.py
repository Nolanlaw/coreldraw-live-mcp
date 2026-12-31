"""Exercise the compact stdio wire protocol without attaching to a host."""
import asyncio
import base64
import ctypes
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import zlib

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server" / "server.py"
PYTHON = [sys.executable, "-s", "-B", "-X", "utf8"]
ENV = dict(os.environ, COREL_TOOL_PROFILE="compact", COREL_FAST_STDIO="1",
           COREL_LAZY_CONNECT="1", COREL_ATTACH_POLICY="existing_only", MCP_TRANSPORT="stdio")
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MODES = ["summary", "diagnostic", "full"]
HEAVY = {"fastmcp", "mcp", "pydantic", "win32com", "pythoncom", "numpy", "PIL", "cv2", "dotenv", "loguru"}
OFFLINE_BANNED = {"fastmcp", "mcp", "tools.live", "tools.data_merge_live", "win32com", "pythoncom", "win32api"}


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def rpc(method, params=None, number=1):
    row = {"jsonrpc": "2.0", "method": method, "params": {} if params is None else params}
    if number is not None:
        row["id"] = number
    return encode(row) + b"\n"


def initialize(version=VERSIONS[0]):
    return rpc("initialize", {"protocolVersion": version, "capabilities": {},
                              "clientInfo": {"name": "test", "version": "1"}})


READY = rpc("notifications/initialized", number=None)
LIST = rpc("tools/list", number=2)


# Run the actual file under __main__. Observe import attempts as well as
# modules still resident at EOF, on a separate pipe from the JSON-RPC stream.
PROBE = """
import os, sys
seen = set()
class Observe:
    def find_spec(self, fullname, *args):
        seen.add(fullname)
sys.meta_path.insert(0, Observe())
sys.argv = sys.argv[1:]
__file__ = os.path.abspath(sys.argv[0])
sys.path.insert(0, os.path.dirname(__file__))
try:
    with open(__file__, "rb") as f:
        code = compile(f.read(), __file__, "exec")
    exec(code, globals())
finally:
    print(*sorted(seen.union(sys.modules)), file=sys.stderr)
"""


def exchange(body, *, env=ENV, banned=(), args=("--transport=stdio",)):
    cmd = PYTHON + (["-c", PROBE] if banned else []) + [str(SERVER), *args]
    result = subprocess.run(cmd, input=body, cwd=ROOT, capture_output=True, env=env, timeout=45, check=True)
    if banned:
        imports = set(result.stderr.decode().split())
        assert "frontend.stdio" in imports
        assert not banned.intersection(imports)
    else:
        assert not result.stderr
    return [json.loads(line) for line in result.stdout.splitlines()]


@pytest.fixture(scope="module")
def original():
    spec = importlib.util.spec_from_file_location("phase2_original", SERVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.register_tools()
    names = [fn.__name__ for fn in module.compact_tools()]
    tools = asyncio.run(module.mcp.list_tools())
    by_name = {t.name: t.to_mcp_tool().model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools}
    assert len(by_name) == len(names) == 34
    return {name: by_name[name] for name in names}


def test_catalog_contract(original):
    catalog = SERVER.parent / "generated" / "catalog.json"
    assert catalog.is_file()
    hello, listed = exchange(initialize() + READY + LIST)
    assert hello["result"]["serverInfo"] == {"name": "coreldraw-live", "version": "0.6.0"}
    payload = listed["result"]
    tools = payload["tools"]
    assert [t["name"] for t in tools] == list(original)
    raw = encode(payload)
    assert len(raw) <= 35_000 and b"$ref" not in raw
    assert raw == catalog.read_bytes()
    for tool in tools:
        name = tool["name"]
        reference = original[name]
        assert "outputSchema" not in tool
        assert tool["annotations"] == reference["annotations"]
        assert tool["annotations"]["openWorldHint"] is False
        if name.startswith("attach_"):
            assert tool["annotations"]["readOnlyHint"] is False
        assert f"coreldraw://docs/tools/{name}" in tool["description"]
        schema = tool["inputSchema"]
        assert schema.get("required") == reference["inputSchema"].get("required")
        props = schema["properties"]
        for key, value in reference["inputSchema"]["properties"].items():
            if key != "operations":
                assert props[key] == value
        if name != "view_document":
            assert props["response_mode"] == {"type": "string", "enum": MODES, "default": "full"}
    from core.contracts import BATCH
    ops = next(t for t in tools if t["name"] == "apply_operations")["inputSchema"]["properties"]["operations"]
    assert (ops["type"], ops["minItems"], ops["maxItems"]) == ("array", 1, 250)
    names = ops["items"]["properties"]["op"]["enum"]
    assert len(names) == 147
    assert set(names) == set(BATCH.json_schema()["items"]["discriminator"]["mapping"])


@pytest.mark.parametrize("version", [*VERSIONS, "unrecognized"])
def test_handshake_and_errors(version):
    wire = (initialize(version) + READY + rpc("notifications/cancelled", {"requestId": 3}, None)
            + rpc("ignored", number=None) + rpc("ping", number="测") + rpc("missing")
            + b"bad-json\n" + rpc("resources/read") + rpc("tools/call", {"name": "corel_status", "arguments": []})
            + rpc("tools/list", 7) + rpc("ping", number=0))
    hello, pong, *errors, last = exchange(wire, args=())
    assert hello["result"]["protocolVersion"] == (version if version in VERSIONS else VERSIONS[0])
    assert hello["result"]["capabilities"] == {
        "tools": {"listChanged": False}, "resources": {"subscribe": False, "listChanged": False}}
    assert pong == {"jsonrpc": "2.0", "id": "测", "result": {}}
    assert [e["error"]["code"] for e in errors] == [-32601, -32700, -32602, -32602, -32602]
    assert errors[1]["id"] is None
    assert last == {"jsonrpc": "2.0", "id": 0, "result": {}}


def test_discovery_and_lossless_resources(original):
    uris = [f"coreldraw://docs/tools/{name}" for name in original]
    move = "coreldraw://docs/operations/shape.move"
    wire = (initialize() + READY + rpc("ping") + LIST + rpc("resources/list") + rpc("resources/templates/list")
            + b"".join(rpc("resources/read", {"uri": uri}) for uri in [*uris, move, "coreldraw://docs/tools/nope"]))
    hello, pong, listing, resources, templates, *docs, operation, missing = exchange(wire, banned=HEAVY | OFFLINE_BANNED)
    items = resources["result"]["resources"]
    assert [r["uri"] for r in items] == uris
    assert [r["name"] for r in items] == list(original)
    assert all(r["description"] and r["mimeType"] == "application/json" for r in items)
    assert [t["uriTemplate"] for t in templates["result"]["resourceTemplates"]] == [
        "coreldraw://docs/tools/{name}", "coreldraw://docs/operations/{op}"]
    for response, uri, schema in zip(docs, uris, original.values(), strict=True):
        block, = response["result"]["contents"]
        assert block["uri"] == uri and block["mimeType"] == "application/json"
        assert json.loads(block["text"]) == schema
    variants = original["apply_operations"]["inputSchema"]["properties"]["operations"]["items"]["oneOf"]
    op_map = {}
    for variant in variants:
        tag = variant["properties"]["op"]
        for name in tag.get("enum", [tag.get("const")]):
            op_map[name] = variant
    bundle = json.loads(zlib.decompress((SERVER.parent / "generated" / "docs_bundle.zlib").read_bytes()))
    assert len(op_map) == 147 and bundle["operations"] == op_map
    assert json.loads(operation["result"]["contents"][0]["text"]) == op_map["shape.move"]
    assert missing["error"]["code"] == -32002


def processes():
    """Read PID, parent PID and name without a psutil dependency or WMI services."""
    if sys.platform != "win32":
        rows = subprocess.check_output(["ps", "-eo", "pid=,ppid=,comm="], text=True).splitlines()
        return {int(pid): (int(parent), name) for pid, parent, name in (row.split(None, 2) for row in rows)}

    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                    ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                    ("exe", wintypes.WCHAR * 260)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.CreateToolhelp32Snapshot(2, 0))
    assert handle.value != ctypes.c_void_p(-1).value
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(entry)
        assert kernel.Process32FirstW(handle, ctypes.byref(entry))
        result = {}
        while True:
            result[entry.pid] = (entry.parent, entry.exe)
            if not kernel.Process32NextW(handle, ctypes.byref(entry)):
                assert ctypes.get_last_error() == 18  # ERROR_NO_MORE_FILES
                return result
    finally:
        kernel.CloseHandle(handle)


def children(roots, baseline):
    rows = processes()
    assert not any(name.lower() == "coreldrw.exe" for _, name in rows.values())
    # A Windows process can outlive its parent and retain a recycled parent PID.
    # A process already present before Popen cannot be a child of this server.
    rows = {pid: row for pid, row in rows.items() if pid in roots or baseline.get(pid) != row}
    owned = set(roots)
    while True:
        descendants = {pid for pid, (parent, _) in rows.items() if parent in owned}
        if descendants <= owned:
            return owned.intersection(rows)
        owned.update(descendants)


def test_cold_stdio_30_runs():
    samples = []
    capabilities = {False: [], True: []}
    for _ in range(30):
        baseline = processes()
        assert not any(name.lower() == "coreldrw.exe" for _, name in baseline.values())
        start = time.perf_counter_ns()
        with subprocess.Popen([*PYTHON, "server/server.py", "--transport", "stdio"], env=ENV, cwd=ROOT,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            timer = threading.Timer(15, process.kill)
            timer.start()
            try:
                process.stdin.write(initialize())
                process.stdin.flush()
                hello = json.loads(process.stdout.readline())
                assert hello["id"] == 1 and hello["result"]["protocolVersion"] == VERSIONS[0]
                process.stdin.write(READY + LIST)
                process.stdin.flush()
                result = json.loads(process.stdout.readline())
                samples.append((time.perf_counter_ns() - start) / 1e6)
                assert result["id"] == 2 and len(result["result"]["tools"]) == 34
                for include, timings in capabilities.items():
                    frame = call("corel_capabilities", include_operation_schema=include)
                    sent = time.perf_counter_ns()
                    process.stdin.write(frame)
                    process.stdin.flush()
                    response = process.stdout.readline()
                    timings.append((time.perf_counter_ns() - sent) / 1e6)
                    data = payload(json.loads(response))["data"]
                    assert bool(data["operations_schema"]) is include
                owned = children({process.pid}, baseline)
                assert process.pid in owned
                process.stdin.close()
                assert process.wait(timeout=5) == 0
                assert process.stdout.read() == process.stderr.read() == b""
                assert not children(owned, baseline)
            finally:
                timer.cancel()
                timer.join()
                if process.poll() is None:
                    process.kill()
    p50 = statistics.median(samples)
    p95 = statistics.quantiles(samples, n=100, method="inclusive")[94]
    print(f"ready_ms n={len(samples)} p50={p50:.3f} p95={p95:.3f} min={min(samples):.3f} max={max(samples):.3f}")
    assert len(samples) == 30 and p50 < 70, samples
    for include, timings in capabilities.items():
        p50 = statistics.median(timings)
        p95 = statistics.quantiles(timings, n=100, method="inclusive")[94]
        print(f"capabilities_ms include_schema={include} p50={p50:.3f} p95={p95:.3f} max={max(timings):.3f}")
        assert p50 < 2, timings


def call(name, **arguments):
    return rpc("tools/call", {"name": name, "arguments": arguments})


def payload(response, *, success=True):
    result = response["result"]
    assert result["isError"] is (not success), result["content"][0]["text"][:1000]
    text, = result["content"]
    assert text["type"] == "text"
    value = json.loads(text["text"])
    assert value == result["structuredContent"]
    assert value["success"] is success
    return value


def test_static_manifest_and_readonly_receipts(tmp_path):
    journal = tmp_path / "含 #%.sqlite"
    db = sqlite3.connect(journal)
    try:
        db.execute("CREATE TABLE requests (id TEXT PRIMARY KEY, digest TEXT, body TEXT, status TEXT, "
                   "result TEXT, updated TEXT)")
        receipt = {"error": "OUTCOME_UNKNOWN", "recovery_required": True, "next_tool": "get_operation_status"}
        db.execute("INSERT INTO requests VALUES (?, ?, ?, ?, ?, ?)",
                   ("job", "digest", "{}", "outcome_unknown", json.dumps(receipt), "date"))
        db.commit()
    finally:
        db.close()
    before = journal.read_bytes()
    wire = (initialize() + READY + call("corel_capabilities")
            + call("corel_capabilities", include_operation_schema=True)
            + call("get_operation_status", request_id="job", response_mode="summary")
            + call("get_operation_status", request_id="missing") + call("get_operation_status")
            + call("corel_capabilities", response_mode="brief"))
    env = dict(ENV, COREL_JOURNAL=str(journal))
    _, caps, full, status, missing, invalid, mode = exchange(wire, env=env, banned=HEAVY | OFFLINE_BANNED)
    data = payload(caps)["data"]
    assert data["tool_count"] == 34 and data["operation_count"] == 147
    assert data["protocol_version"] == VERSIONS[0] and data["response_modes"] == MODES and data["resources"]
    from core.contracts import BATCH
    assert payload(full)["data"]["operations_schema"] == BATCH.json_schema()
    assert payload(status)["data"] == {"request_id": "job", "status": "outcome_unknown",
                                       "updated": "date", "result": receipt}
    for failure in (missing, invalid, mode):
        assert payload(failure, success=False)["error"]
    assert journal.read_bytes() == before
    absent = tmp_path / "missing.sqlite"
    error, = exchange(call("get_operation_status", request_id="job"),
                      env=dict(ENV, COREL_JOURNAL=str(absent)), banned=HEAVY | OFFLINE_BANNED)
    assert payload(error, success=False)["error"]
    assert not absent.exists()


def test_offline_planners_and_image(tmp_path):
    from PIL import Image
    root = tmp_path / "计划"
    root.mkdir()
    source = root / "rose.json"
    source.write_bytes(encode({"kind": "rose", "azimuths": [0, 89, 180, 269]}))
    operations = root / "ops.json"
    template, csv = tmp_path / "template.cdr", tmp_path / "data.csv"
    template.write_bytes(b"opaque template")
    csv.write_bytes("name,out\n甲,one\n乙,two\n".encode())
    image, analysis = root / "sample.png", root / "analysis.json"
    pixels = Image.new("RGB", (16, 16), (10, 30, 80))
    pixels.putpixel((0, 0), (255, 255, 255))
    pixels.save(image)
    before = {p: p.read_bytes() for p in (source, template, csv, image)}
    geology = dict(source_path=str(source), destination_path=str(operations))
    merge = dict(template_path=str(template), data_path=str(csv), filename_column="out",
                 field_map={"name": [{"page_index": 1, "target": "Title"}]}, preview_records=1)
    analyze = dict(source_path=str(image), destination_path=str(analysis), engine="none")
    wire = (initialize() + READY + call("plan_geological_diagram", **geology)
            + call("plan_data_merge", **merge) + call("analyze_reference_image", **analyze)
            + call("plan_geological_diagram", **geology)
            + call("plan_geological_diagram", **geology, overwrite=True, response_mode="summary")
            + call("plan_geological_diagram", source_path=str(source), destination_path=str(source), overwrite=True)
            + call("plan_geological_diagram", source_path=str(source), destination_path=str(tmp_path / "escape.json"))
            + call("plan_geological_diagram", source_path=str(source), destination_path="relative.json")
            + call("plan_data_merge", **{**merge, "data_path": "relative.csv"})
            + call("analyze_reference_image", **analyze, overwrite="false")
            + call("analyze_reference_image", **{**analyze, "destination_path": str(image)}, overwrite=True)
            + call("analyze_reference_image", **{**analyze, "destination_path": str(tmp_path / "escape.json")})
            + call("analyze_reference_image", **analyze, overwrite=True, response_mode="diagnostic"))
    env = dict(ENV, COREL_OUTPUT_ROOT=str(root))
    _, geo, planned, scanned, exists, small, *invalid, diag = exchange(wire, env=env, banned=OFFLINE_BANNED)
    g = payload(geo)["data"]
    meta = json.loads((root / "ops.metadata.json").read_bytes())
    assert g["operations_sha256"] == meta["operations_sha256"] == hashlib.sha256(operations.read_bytes()).hexdigest()
    assert g["operation_count"] == len(json.loads(operations.read_bytes())) > 0
    assert sum(batch["count"] for batch in meta["batch_ranges"]) == g["operation_count"]
    assert payload(small)["data"]["operations_sha256"] == g["operations_sha256"]
    assert payload(exists, success=False)["code"] == "GEOLOGY_PLAN_FAILED"
    assert not list(root.glob(".geology-*"))
    plan = payload(planned)["data"]
    assert plan["record_count"] == 2 and plan["records_omitted"] == 1
    assert len(plan["records"]) == 1 and plan["records"][0]["filename"] == "one.cdr"
    assert plan["template_sha256"] == hashlib.sha256(before[template]).hexdigest()
    assert plan["data_sha256"] == hashlib.sha256(before[csv]).hexdigest()
    scan = payload(scanned)["data"]
    assert scan["analysis_sha256"] == hashlib.sha256(analysis.read_bytes()).hexdigest()
    assert scan["returned_regions_count"] == len(json.loads(analysis.read_bytes())["regions"]) == 2
    assert payload(diag)["data"]["analysis_sha256"] == scan["analysis_sha256"]
    assert len(invalid) == 7
    for failure in invalid:
        assert payload(failure, success=False)["error"]
    assert not (tmp_path / "escape.json").exists()
    assert all(path.read_bytes() == body for path, body in before.items())


@pytest.mark.parametrize(("tool", "collection"), [
    ("inspect_document", "shapes"), ("query_objects", "objects"), ("apply_operations", "results"),
    ("preflight_document", "findings"), ("plan_geological_diagram", "samples"),
    ("plan_data_merge", "records"), ("analyze_reference_image", "regions"), ("get_execution_state", "history"),
])
def test_response_modes(tool, collection):
    from frontend.response_mode import project_response
    stable = {"request_id": "r", "status": "committed", "revision": 8, "session_id": "s",
              "shape_count": 500, "changed_count": 20, "created_count": 10, "deleted_count": 2,
              "total_matches": 500, "returned": 500, "record_count": 500, "operation_count": 20,
              "warning_count": 1, "preservation_verified": True,
              "verification": {"before": "b" * 64, "after": "a" * 64},
              "operations_sha256": "c" * 64, "analysis_sha256": "d" * 64}
    header = dict(success=True, message="ok", error=None, code=None, retryable=False, warnings=[{"font": "缺字"}])
    rows = [{"shape_id": str(i), "path": f"page/1/{i}", "name": "test", "detail": "测" * 500} for i in range(500)]
    full = dict(header, data={"result": {collection: rows, **stable}, "phase_timings": {"read_ms": 18}})
    raw = encode(full)
    assert project_response(full) is full and project_response(full, "full") is full
    small = project_response(full, "summary", tool_name=tool)
    diagnostic = project_response(full, "diagnostic", tool_name=tool)
    for result in (small, diagnostic):
        for key, value in header.items():
            assert result[key] == value
        for key, value in stable.items():
            assert result["data"]["result"][key] == value
    assert len(encode(small)) <= min(2048, len(raw) * .05)
    assert len(encode(diagnostic)) <= min(16384, len(raw) * .2)
    assert diagnostic["data"]["phase_timings"] == {"read_ms": 18}
    assert diagnostic["data"]["result"][collection][0]["shape_id"] == "0"
    assert encode(full) == raw
    print(tool, "bytes (full, summary, diagnostic)", len(raw), len(encode(small)), len(encode(diagnostic)))


@pytest.mark.parametrize("mode", ["summary", "diagnostic"])
def test_safety_beyond_truncation(mode):
    from frontend.response_mode import project_response
    late = {"request_id": "must-keep", "status": "recovery_required", "error": "RECOVERY_REQUIRED",
            "warnings": [{"do_not_resubmit": True}], "recovery_instructions": "Inspect before editing"}
    body = {"success": False, "code": "OUTCOME_UNKNOWN", "error": "Timed out", "retryable": False,
            "details": {"request_id": "original", "next_tool": "get_operation_status", "validation_errors": [
                {"loc": [2, "target"], "reason": "conflicting selector"}]},
            "data": {"history": [{"request_id": str(i), "text": "x" * 800} for i in range(500)] + [late]}}
    result = project_response(body, mode)
    assert result["details"] == body["details"]
    assert result["code"] == "OUTCOME_UNKNOWN" and result["error"] == body["error"]
    assert result["data"]["history"][-1] == late
    with pytest.raises(ValueError):
        project_response(body, "silent")


def test_lazy_native_after_offline_and_unknown_session(tmp_path):
    template, csv = tmp_path / "t.cdr", tmp_path / "t.csv"
    template.write_bytes(b"template")
    csv.write_bytes(b"out,text\none,abc\n")
    merge = call("plan_data_merge", template_path=str(template), data_path=str(csv), filename_column="out",
                 field_map={"text": [{"page_index": 1, "target": "Title"}]})
    # An unknown binding is rejected by SessionManager.get before any COM access.
    invalid_session = call("set_display_mode", mode="quick", session_id="missing", response_mode="diagnostic")
    batch = call("apply_operations", session_id="missing", expected_revision=1, label="test", request_id="fixed",
                 operations=[{"op": "shape.move", "shape_id": "1", "x": 2, "y": 1}])
    bad_view = call("view_document", session_id="missing", width_px=255)
    wire = initialize() + READY + merge + invalid_session + batch + bad_view + merge
    _, first, session, batch_result, view, again = exchange(wire, banned={"fastmcp"})
    assert payload(first) == payload(again)
    assert payload(session, success=False)["code"] == "SESSION_NOT_FOUND"
    assert payload(batch_result, success=False)["code"] == "SESSION_NOT_FOUND"
    assert "width_px" in payload(view, success=False)["error"]


def test_view_document_native_blocks(monkeypatch):
    from frontend.stdio import _handle
    from tools import live

    png = b"\x89PNG\r\n\x1a\nfixture"

    def capture(session_id, callback, **kwargs):
        assert session_id == "s" and kwargs["mutation"] is False
        return {"result": {"image_bytes": png, "image_sha256": hashlib.sha256(png).hexdigest()}}

    monkeypatch.setattr(live.session_manager, "execute", capture)
    result = json.loads(_handle(call("view_document", session_id="s")))["result"]
    assert result["isError"] is False
    meta, image = result["content"]
    assert meta["type"] == "text" and json.loads(meta["text"])["success"]
    assert image == {"type": "image", "mimeType": "image/png", "data": base64.b64encode(png).decode()}


def test_arguments_rejected_before_native_import():
    wire = (call("apply_operations", session_id="absent", operations=[], label="test", request_id="r",
                 expected_revision=1, response_mode="bad")
            + call("attach_open_document", name_or_path=0)
            + call("corel_capabilities", include_operation_schema="yes")
            + call("corel_capabilities", extra=True) + call("_validated_destination"))
    *errors, unknown = exchange(wire, banned=HEAVY | OFFLINE_BANNED)
    assert len(errors) == 4
    for response in errors:
        assert payload(response, success=False)["code"] == "INVALID_ARGUMENTS"
    assert unknown["error"]["code"] == -32602


def test_env_parser_retains_existing_values(tmp_path, monkeypatch):
    from frontend import load_env

    path = tmp_path / ".env"
    path.write_text("# comment\nexport COREL_OUTPUT_ROOT='ignored'\nCO_TEST_1=\"a#b\" # tail\n"
                    "CO_TEST_2=abc # note\nCO_TEST_3=海=洋\nmissing_equals\n", encoding="utf-8-sig")
    monkeypatch.setenv("COREL_OUTPUT_ROOT", "explicit")
    for name in ("CO_TEST_1", "CO_TEST_2", "CO_TEST_3"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    load_env(path)
    assert os.environ["COREL_OUTPUT_ROOT"] == "explicit"
    assert [os.environ[f"CO_TEST_{i}"] for i in range(1, 4)] == ["a#b", "abc", "海=洋"]


def test_nested_batch_preservation_and_recovery():
    from frontend.response_mode import project_response
    changes = [{"shape_id": str(i), "properties": ["fill", "bounds"]} for i in range(200)]
    preservation = {"protected_objects_unchanged": True, "changed": changes, "created": ["201"], "deleted": ["202"]}
    body = {"success": True, "data": {
        "session": {"revision": 11, "session_id": "s", "recovery_required": False},
        "verification": {"before": "a", "after": "b"},
        "result": {"preservation": preservation, "operations": [{"shape_id": str(i)} for i in range(201)],
                   "after": {"shapes": [{"shape_id": str(i), "curve": {"nodes": [[1, 2]] * 200}}
                                        for i in range(201)]}}}}
    summary = project_response(body, "summary", tool_name="apply_operations")
    assert summary["data"]["session"] == body["data"]["session"]
    assert summary["data"]["verification"] == body["data"]["verification"]
    result = summary["data"]["result"]
    assert result["preservation"] == {"protected_objects_unchanged": True, "changed_count": 200,
                                      "created_count": 1, "deleted_count": 1}
    assert result["after"]["shape_count"] == result["operation_count"] == 201
    details = project_response(body, "diagnostic", tool_name="apply_operations")["data"]["result"]
    kept = details["preservation"]["changed"]
    assert len(kept) + details["preservation"]["changed_omitted"] == 200
    assert kept[0] == changes[0] and details["preservation"]["created"] == ["201"]
    assert len(encode(summary)) < 2048 and len(encode(details)) < 16384
    receipt = {"status": "outcome_unknown_after_restart", "request_id": "r",
               "result": {"error": "RECOVERY_REQUIRED", "stage": "after_readback",
                          "instruction": "Check the journal", "safe_to_retry": False}}
    for mode in ("summary", "diagnostic"):
        assert project_response({"data": receipt}, mode)["data"] == receipt


def test_large_diagnostic_keeps_object_ids_and_error_locations():
    from frontend.response_mode import project_response

    data = {"objects": [{"shape_id": str(i), "text": "x" * 500, "bounds": {"x": i, "y": 1}}
                        for i in range(500)], "total_matches": 500, "returned": 500,
            "diffs": [{"path": "shape/8", "field": "width", "before": 5, "after": 6}],
            "findings": [{"level": "info", "code": "dpi", "location": {"page": 2, "shape_id": "8"}}],
            "phase_timings_ms": {"validation": 2.8, "readback": 10}}
    result = project_response({"data": data}, "diagnostic")["data"]
    assert 0 < len(result["objects"]) < 500
    assert result["objects"][0]["shape_id"] == "0"
    for key in ("diffs", "findings", "phase_timings_ms"):
        assert result[key] == data[key]
    assert len(encode(result)) <= 16384


def test_json_framing_rejects_non_json_and_recovers():
    valid = rpc("ping", number='海"\\')
    invalid = [b"{", b"[] trailing", b"\xff", b'{"id":NaN}', b"{}", b""]
    lines = [b"\t " + valid.rstrip() + b" \r\n", *(part + b"\n" for part in invalid), valid]
    pong, *errors, last = exchange(b"".join(lines), banned=HEAVY | OFFLINE_BANNED)
    assert pong == last == {"jsonrpc": "2.0", "id": '海"\\', "result": {}}
    assert len(errors) == 5  # {} has no id and is discarded
    assert all(item["error"]["code"] == -32700 for item in errors)
