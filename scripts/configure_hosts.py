"""Add only this loopback MCP endpoint to native Codex and DSH configs.

Preview by default; --apply writes with a compare-before-replace check and
preserves the original files for rollback. Existing models/providers stay put.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BEGIN = '# BEGIN coreldraw-local managed endpoint'
END = '# END coreldraw-local managed endpoint'
ENDPOINT = 'coreldraw_local'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _write_sync(fd, data):
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def atomic_replace(path, before, after):
    """Back up the exact old bytes, then replace only an unchanged config."""
    if path.read_bytes() != before:
        raise RuntimeError(f"Config changed concurrently: {path}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    fd, name = tempfile.mkstemp(prefix=f"{path.name}.{stamp}-", suffix=".bak", dir=path.parent)
    backup = Path(name)
    _write_sync(fd, before)
    if backup.read_bytes() != before:
        raise RuntimeError(f"Backup readback mismatch: {backup}")
    fd, name = tempfile.mkstemp(prefix=".corel-config-", dir=path.parent)
    try:
        _write_sync(fd, after)
        if path.read_bytes() != before:
            raise RuntimeError(f"Config changed during preparation: {path}")
        os.replace(name, path)
        if path.read_bytes() != after:
            raise RuntimeError(f"Config readback mismatch. Original saved at {backup}")
    finally:
        Path(name).unlink(missing_ok=True)
    return backup


def _merge_toml(before, fragment, *, project):
    text = before.decode("utf-8-sig")
    expected = tomllib.loads(text)
    endpoint = tomllib.loads(fragment)["mcp_servers"][ENDPOINT]
    if endpoint.get("url") != "http://127.0.0.1:18765/mcp":
        raise RuntimeError("Unexpected shared service endpoint")
    servers = expected.setdefault("mcp_servers", {})
    if servers.get(ENDPOINT) == endpoint:
        return before
    if ENDPOINT in servers:
        if not project:
            raise RuntimeError("MCP name already owned by another definition")
        # Replace only the project's old stdio section and its child tables.
        # Reject unfamiliar layouts if the parsed result would change other keys.
        kept = []
        skip = False
        for line in text.splitlines(keepends=True):
            if line.lstrip().startswith("["):
                skip = bool(re.match(r"^\s*\[mcp_servers\.coreldraw_local(?:\.|\])", line))
            if not skip:
                kept.append(line)
        text = "".join(kept)
    servers[ENDPOINT] = endpoint
    merged = text + "\n\n" + BEGIN + "\n" + fragment.rstrip() + "\n" + END + "\n"
    if tomllib.loads(merged) != expected:
        raise RuntimeError("Refusing unrelated TOML changes")
    return (b"\xef\xbb\xbf" if before.startswith(b"\xef\xbb\xbf") else b"") + merged.encode("utf-8")


def _prepare(name, path, fragment):
    before = None if name == "project" and not path.exists() else path.read_bytes()
    source = before if before is not None else b""
    block = fragment.read_text(encoding="utf-8")
    if name != "dsh":
        after = _merge_toml(source, block, project=name == "project")
    else:
        text = source.decode("utf-8-sig")
        if BEGIN in text:
            if block.strip() not in text or END not in text:
                raise RuntimeError("Existing managed endpoint differs")
            after = source
        elif "id: mcp-coreldraw-local" in text:
            raise RuntimeError("DSH plugin ID already exists")
        else:
            after = source + f"\n\n{BEGIN}\n{block.rstrip()}\n{END}\n".encode("utf-8")
    return name, path, before, after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    codex = ROOT / "integrations/codex.toml"
    changes = [
        _prepare("codex", Path.home() / ".codex/config.toml", codex),
        _prepare("dsh", Path.home() / ".dsh/profiles/desktop/cordis.patch.yml", ROOT / "integrations/dsh.patch.yml"),
        _prepare("project", ROOT / ".codex/config.toml", codex),
    ]
    receipt = []
    for name, path, before, after in changes:
        if before == after:
            receipt.append({"host": name, "already_configured": True, "sha256": sha(before)})
            continue
        item = {"host": name, "path": str(path), "before": sha(before) if before is not None else None,
                "after": sha(after), "only_endpoint_added": True}
        if args.apply:
            if before is None:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write(after)
            else:
                item["rollback_original"] = str(atomic_replace(path, before, after))
        receipt.append(item)
    if args.apply:
        evidence = ROOT / "evidence/integration/host-configuration.json"
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"applied": args.apply, "changes": receipt}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
