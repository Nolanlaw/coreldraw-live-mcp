import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from frontend.stdio import _handle


@pytest.mark.parametrize("rid", [True, False, None, 1.2, [], {}])
def test_invalid_request_ids(rid):
    msg = json.dumps({"jsonrpc": "2.0", "method": "ping", "id": rid}).encode()
    reply = json.loads(_handle(msg))
    assert reply["id"] is None and reply["error"]["code"] == -32600
    assert _handle(b'{"jsonrpc":"2.0","method":"notifications/initialized"}') is None


def test_drain_oversize_then_ping():
    ping = b'{"jsonrpc":"2.0","method":"ping","id":"ok"}'
    frames = [ping.ljust(n) for n in (127, 128, 129, 300000)] + [ping]
    proc = subprocess.run([sys.executable, "-s", "-B", "-X", "utf8", "server/server.py", "--transport", "stdio"],
                          cwd=ROOT, input=b"\n".join(frames), capture_output=True, timeout=20,
                          env=dict(os.environ, COREL_STDIO_MAX_LINE_BYTES="128", COREL_FAST_STDIO="1",
                                   COREL_TOOL_PROFILE="compact"))
    assert proc.returncode == 0 and not proc.stderr
    replies = [json.loads(row) for row in proc.stdout.splitlines()]
    assert [r["id"] for r in replies] == ["ok", "ok", None, None, "ok"]
    assert all("error" in r for r in replies[2:4])


def test_discovery_import_budget():
    probe = """
import sys
sys.path.insert(0, "server")
from frontend import stdio, catalog
for method in ("initialize", "notifications/initialized", "tools/list", "resources/list",
               "resources/templates/list", "resources/read", "ping"):
    frame = dict(jsonrpc="2.0", method=method, params={"uri": catalog.OPS_URI+"text.create_artistic"})
    if not method.startswith("notifications/"):
        frame["id"] = 1
    raw = stdio._handle(catalog.encode(frame))
    assert raw is None or "result" in catalog.decode(raw)
banned = {"re", "frontend.offline_dispatch", "frontend.response_mode", "fastmcp", "mcp", "pydantic",
          "win32com", "pythoncom", "numpy", "PIL"}
assert not banned.intersection(sys.modules), banned.intersection(sys.modules)
"""
    proc = subprocess.run([sys.executable, "-s", "-B", "-X", "utf8", "-c", probe], cwd=ROOT,
                          capture_output=True, timeout=20)
    assert proc.returncode == 0 and not proc.stderr, proc.stderr
