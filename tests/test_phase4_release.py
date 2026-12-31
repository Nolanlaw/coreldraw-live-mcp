"""Exercise a real source ZIP after relocation, including the offline verifier."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile
import zlib

import pytest

from test_release import fixture_tree, release

ROOT = Path(__file__).resolve().parents[1]
PYTHON = [sys.executable, "-s", "-B", "-X", "utf8"]
TEXT_URI = "coreldraw://docs/operations/text.create_artistic"
GENERATED = {"server/generated/catalog.json", "server/generated/docs_bundle.zlib"}


def run_offline(root, args, data=b""):
    env = dict(os.environ, COREL_FAST_STDIO="1", COREL_TOOL_PROFILE="compact",
               COREL_ATTACH_POLICY="existing_only", COREL_LAZY_CONNECT="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONPATH", None)
    process = subprocess.run([*PYTHON, *args], input=data, cwd=root, env=env, capture_output=True, timeout=45)
    assert process.returncode == 0 and process.stderr == b"", process.stderr.decode(errors="replace")
    return process.stdout


def check_stdio(root):
    requests = [
        (1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "relocation", "version": "1"}}),
        (None, "notifications/initialized", {}),
        (2, "tools/list", {}),
        (3, "resources/list", {}),
        (4, "resources/read", {"uri": TEXT_URI}),
        (5, "tools/call", {"name": "corel_capabilities", "arguments": {"include_operation_schema": True}}),
    ]
    lines = []
    for rid, method, params in requests:
        request = dict(jsonrpc="2.0", method=method, params=params)
        if rid is not None:
            request["id"] = rid
        lines.append(json.dumps(request).encode() + b"\n")
    raw = run_offline(root, ["server/server.py", "--transport", "stdio"], b"".join(lines))
    rows = [json.loads(line) for line in raw.splitlines()]
    assert [r["id"] for r in rows] == [1, 2, 3, 4, 5]
    assert all(r["jsonrpc"] == "2.0" and "error" not in r for r in rows)
    hello, catalog, resources, docs, call = [r["result"] for r in rows]
    assert hello["serverInfo"]["name"] == "coreldraw-live" and hello["protocolVersion"] == "2025-06-18"
    assert catalog == json.loads((ROOT / "server/generated/catalog.json").read_bytes())
    assert len(resources["resources"]) == len(catalog["tools"]) == 34
    schema = next(t["inputSchema"] for t in catalog["tools"] if t["name"] == "apply_operations")
    assert "request_id" in schema["required"]
    ops = schema["properties"]["operations"]["items"]["properties"]["op"]["enum"]
    assert len(ops) == len(set(ops)) == 147
    resource, = docs["contents"]
    assert resource["uri"] == TEXT_URI
    assert "fallback_font_family" in json.loads(resource["text"])["properties"]
    assert not call["isError"] and call["structuredContent"]["success"]
    capabilities = call["structuredContent"]["data"]
    assert capabilities["operation_count"] == 147 and capabilities["tool_count"] == 34
    assert set(ops) == set(capabilities["operations_schema"]["items"]["discriminator"]["mapping"])


def test_relocated_zip(tmp_path):
    archive = release.build_release(ROOT, tmp_path / "dist")
    manifest = release.verify_archive(archive)
    items = {item["path"]: item for item in manifest["files"]}
    required = GENERATED | {"scripts/build_catalog.py", "scripts/verify_release_runtime.py", "server/app.py",
                            "server/server_https.py", "server/test_e2e.py"}
    for folder in ("frontend", "agent", "manual_steps", "tools", "core"):
        required.update(p.relative_to(ROOT).as_posix() for p in (ROOT / "server" / folder).rglob("*.py")
                        if "__pycache__" not in p.parts)
    assert required <= items.keys()
    destination = tmp_path / "图稿 O'Brien"
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(destination)
        root = destination / bundle.namelist()[0].partition("/")[0]
    for name in GENERATED:
        data = (root / name).read_bytes()
        assert data == (ROOT / name).read_bytes()
        assert items[name]["sha256"] == hashlib.sha256(data).hexdigest()
        assert items[name]["bytes"] == len(data)
    assert not (root / ".venv").exists()
    check_stdio(root)
    evidence = tmp_path / "evidence"
    report = json.loads(run_offline(root, ["-I", "-S", "scripts/verify_release_runtime.py", "--discovery-only",
                                           "--project", str(root), "--evidence", str(evidence)]))
    assert report == json.loads((evidence / "release-discovery.json").read_bytes())
    assert report["status"] == "passed" and report["isolated_environment_verified"]
    assert report["discovery_only"] and report["offline_capabilities"] and report["stderr_bytes"] == 0
    assert report["tool_count"] == report["resource_count"] == 34 and report["operation_count"] == 147
    assert report["operation_resource"] == TEXT_URI and Path(report["project"]) == root
    assert not (root / "output").exists() and not (root / ".venv").exists()


@pytest.mark.parametrize("trigger", ["frontend", "generated"])
def test_partial_runtime_rejected(tmp_path, trigger):
    fixture_tree(tmp_path)
    generated = tmp_path / "server/generated"
    if trigger == "frontend":
        (tmp_path / "server/frontend/catalog.py").write_bytes(b"pass\n")
    else:
        generated.mkdir()
    with pytest.raises(FileNotFoundError, match="catalog.json"):
        release.collect_files(tmp_path)
    generated.mkdir(exist_ok=True)
    (generated / "catalog.json").write_bytes(b'{"tools":[]}')
    with pytest.raises(FileNotFoundError, match="docs_bundle.zlib"):
        release.collect_files(tmp_path)
    bundle = zlib.compress(b'{"tools":{},"operations":{}}')
    (generated / "docs_bundle.zlib").write_bytes(bundle)
    assert release.collect_files(tmp_path)["server/generated/docs_bundle.zlib"] == bundle


@pytest.mark.parametrize("fault", ["invalid", "oversize", "truncated", "trailing", "utf8", "json",
                                   "missing", "wrong_type", "path", "secret", "escaped_secret"])
def test_reject_invalid_bundle_before_build(tmp_path, fault):
    good = zlib.compress(b'{"tools":{},"operations":{}}')
    if fault == "oversize":
        data = zlib.compress(b'{"tools":{},"operations":{}}' + b" " * (8 * 1024 * 1024))
    else:
        secret = "sk-" + "a" * 28
        values = {"invalid": b"no", "truncated": good[:-1], "trailing": good + b"more",
                  "utf8": zlib.compress(b"\xff"), "json": zlib.compress(b"{"),
                  "missing": zlib.compress(b'{"tools":{}}'),
                  "wrong_type": zlib.compress(b'{"tools":[],"operations":{}}')}
        for key, text in (("secret", secret), ("escaped_secret", secret), ("path", str(tmp_path))):
            raw = json.dumps(dict(tools={"example": text}, operations={})).encode()
            values[key] = zlib.compress(raw.replace(b"sk-", b"\\u0073k-") if key == "escaped_secret" else raw)
        data = values[fault]
    with pytest.raises(ValueError):
        release.validate_bytes("server/generated/docs_bundle.zlib", data, tmp_path)


@pytest.mark.parametrize("bad", [b"not JSON", b"\xff", b'{"tools":[NaN]}', b'{"operations":{}}'])
def test_invalid_catalog_rejected(tmp_path, bad):
    with pytest.raises(ValueError):
        release.validate_bytes("server/generated/catalog.json", bad, tmp_path)
