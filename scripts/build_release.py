# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Build an allowlisted source preview; local-fork changes are in CHANGELOG.md."""
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import os
import re
import tomllib
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIRS = ("server/core", "server/tools", "server/config", "server/frontend",
               "server/agent", "server/manual_steps", "tests")
ROOT_FILES = ("LICENSE", "NOTICE", "CHANGELOG.md", "pyproject.toml", "requirements.txt")
PUBLIC_FILES = ('.gitignore', 'README.zh-CN.md', 'CONTRIBUTING.md', 'SECURITY.md',
                'Run.cmd', 'Install.cmd', 'Start.cmd', 'Stop.cmd', 'Doctor.cmd',
                'Config.cmd', 'Workspace.cmd', 'Demo.cmd', '.python-version',
                '.github/workflows/ci.yml', '.github/ISSUE_TEMPLATE/bug_report.md',
                '.github/pull_request_template.md', 'examples/section-preview.svg', 'examples/README.md')
SERVER_FILES = ("server/server.py", "server/__init__.py", "server/app.py",
                "server/server_https.py", "server/test_e2e.py")
CATALOG = "server/generated/catalog.json"
DOCS_BUNDLE = "server/generated/docs_bundle.zlib"
MAX_DOCS_BYTES = 8 * 1024 * 1024
THIRD_PARTY_LICENSES = ("licenses/striprtf-LICENSE.txt",
                        "server/core/vendor/mplstereonet-LICENSE.txt",
                        "server/core/geology/pyrolite-LICENSE.txt")
# Synthetic native test samples only. Never include arbitrary CDRs from output/.
REVIEWED_FIXTURES = (
    'tests/fixtures/mesh/baseline.bin', 'tests/fixtures/mesh/baseline.cdr',
    'tests/fixtures/mesh/boundary-isolated-after.cdr',
    'tests/fixtures/mesh/boundary-isolated-before.cdr',
    'tests/fixtures/mesh/indexed-closed-curve.bin',
    'tests/fixtures/mesh/isolated-native-mesh.cdr',
    'tests/fixtures/mesh/node-alpha.bin', 'tests/fixtures/mesh/node-color.bin',
    'tests/fixtures/mesh/node-moved.bin',
    'tests/fixtures/typography/native-v21-bullet.rtf',
    'tests/fixtures/typography/native-v21-drop-cap.rtf',
)
SCRIPTS = ("build_release.py", "build_catalog.py", "configure_project.py", "acceptance_native.py",
           "acceptance_matrix.py", "draw_section_demo.py", "run_shared.py",
           "configure_hosts.py", "service_state.py", "manage.py")
SCRIPTS += ('build_ui.mjs', 'verify_release_runtime.py')
DOCS = ("ECOSYSTEM_REVIEW.md", "RELEASE_VALIDATION.md", "INTEGRATION.md", 'WORKSPACE.md',
        'TROUBLESHOOTING.md', 'PUBLISHING.md', 'GEOLOGY.md')
INTEGRATIONS = ("codex.toml", "dsh.patch.yml")
UI_FILES = ('studio.html', 'studio.css', 'studio.js', 'replay.html', 'replay.js',
            'package.json', 'package-lock.json', 'THIRD-PARTY.txt',
            'src/studio.js', 'src/replay.js', 'src/vivus-source.js')
SKIP_DIRS = {"__pycache__", "logs", ".pytest_cache", ".ruff_cache"}
SECRET = re.compile(r"(?:sk-[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9]{30,})")


def _inflate_docs(data):
    # zlib.decompress's bufsize is only an initial allocation, not a size limit.
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(data, MAX_DOCS_BYTES + 1)
    except zlib.error as exc:
        raise ValueError(f"Invalid zlib stream in {DOCS_BUNDLE}") from exc
    if len(raw) > MAX_DOCS_BYTES or stream.unconsumed_tail:
        raise ValueError(f"Expanded {DOCS_BUNDLE} exceeds 8 MiB")
    if not stream.eof or stream.unused_data:
        raise ValueError(f"Truncated or trailing data in {DOCS_BUNDLE}")
    return raw


def _scan_text(name, content, root):
    markers = {str(Path(root).resolve()), str(Path.home()), str(Path.home().name)}
    lowered = content.replace("\\\\", "/").replace("\\", "/").casefold()
    for marker in markers:
        normalized = marker.replace("\\", "/").casefold()
        if len(normalized) > 3 and normalized in lowered:
            raise ValueError(f"Private local path or account marker in {name}")
    if SECRET.search(content):
        raise ValueError(f"Potential credential in {name}")


def _invalid_constant(token):
    raise ValueError(f"Non-JSON number {token}")


def validate_bytes(name, data, root):
    generated = name in (CATALOG, DOCS_BUNDLE)
    if name == DOCS_BUNDLE:
        data = _inflate_docs(data)
    try:
        content = data.decode("utf-8" if generated else "utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Only reviewed UTF-8 source is included: {name}") from exc
    _scan_text(name, content, root)
    if generated:
        try:
            parsed = json.loads(content, parse_constant=_invalid_constant)
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"Invalid JSON in {name}") from exc
        if name == DOCS_BUNDLE:
            if not isinstance(parsed, dict) or not all(
                isinstance(parsed.get(key), dict) for key in ("tools", "operations")
            ):
                raise ValueError(f"Expected tools and operations objects in {name}")
        elif not isinstance(parsed, dict) or not isinstance(parsed.get("tools"), list):
            raise ValueError(f"Expected tools array in {name}")
        # JSON escapes must not hide private markers from the release scan.
        _scan_text(name, json.dumps(parsed, ensure_ascii=False), root)


def validate_fixture_bytes(name, data, root):
    markers = {str(Path(root).resolve()), str(Path.home()), str(Path.home().name)}
    for marker in markers:
        if len(marker) > 3:
            for encoding in ('utf-8', 'utf-16le'):
                if marker.encode(encoding).lower() in data.lower():
                    raise ValueError(f"Private local marker in test fixture: {name}")
    if re.search(rb'(?:sk-[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9]{30,})', data):
        raise ValueError(f"Potential credential in test fixture: {name}")


def release_fixture(name, data, root):
    if not name.endswith('.cdr'):
        validate_fixture_bytes(name, data, root)
        return data
    # Corel includes the host author's name in otherwise synthetic CDR fixtures.
    # Preserve every native member while removing those two metadata fields.
    target = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(target, 'w') as output:
        if source.testzip() is not None or source.comment:
            raise ValueError(f"Invalid or commented fixture archive: {name}")
        metadata = source.read('META-INF/metadata.xml')
        creator = re.search(rb'<dc:creator>.*?</dc:creator>', metadata, re.S)
        last = re.search(rb'<crl:LastAuthor>(.*?)</crl:LastAuthor>', metadata, re.S)
        if creator is None or last is None:
            raise ValueError(f"Missing fixture identity metadata: {name}")
        authors = re.findall(rb'<rdf:li>([^<]+)</rdf:li>', creator.group()) + [last.group(1)]
        if len(source.namelist()) != len(set(source.namelist())):
            raise ValueError(f"Duplicate fixture archive member: {name}")
        for member in source.infolist():
            payload = source.read(member)
            if member.filename == 'META-INF/metadata.xml':
                payload = re.sub(rb'(<dc:creator>).*?(</dc:creator>)',
                                 rb'\1<rdf:Seq />\2', payload, count=1, flags=re.S)
                payload = re.sub(rb'(<crl:LastAuthor>).*?(</crl:LastAuthor>)',
                                 rb'\1\2', payload, count=1, flags=re.S)
            for author in authors:
                if len(author) >= 4 and author in payload:
                    raise ValueError(f"Fixture author remains in {name}: {member.filename}")
            validate_fixture_bytes(f'{name}:{member.filename}', payload, root)
            output.writestr(copy.copy(member), payload)
    return target.getvalue()


def collect_files(root):
    root = Path(root).resolve()
    mapping = {name: root / name for name in ROOT_FILES + SERVER_FILES + THIRD_PARTY_LICENSES}
    if (root / "server/frontend/catalog.py").exists() or (root / "server/generated").exists():
        for name in (CATALOG, DOCS_BUNDLE):
            if not (root / name).is_file():
                raise FileNotFoundError(root / name)
            mapping[name] = root / name
    mapping.update({name: root / name for name in PUBLIC_FILES})
    mapping.update({name: root / name for name in REVIEWED_FIXTURES})
    mapping["README.md"] = root / "docs" / "RELEASE_README.md"
    if not mapping["README.md"].is_file():
        mapping["README.md"] = root / "README.md"
    lock = root / "requirements-local.lock"
    mapping["requirements-tested.lock"] = lock if lock.is_file() else root / "requirements-tested.lock"
    for name in SCRIPTS:
        mapping[f"scripts/{name}"] = root / "scripts" / name
    for name in DOCS:
        mapping[f"docs/{name}"] = root / "docs" / name
    for name in INTEGRATIONS:
        mapping[f"integrations/{name}"] = root / "integrations" / name
    for directory in SOURCE_DIRS:
        base = root / directory
        if not base.is_dir():
            raise FileNotFoundError(base)
        for path in base.rglob("*"):
            relative = path.relative_to(root)
            if path.is_file() and path.suffix in {".py", ".json"} and not SKIP_DIRS.intersection(relative.parts):
                mapping[relative.as_posix()] = path
    for name in UI_FILES:
        mapping['server/ui/' + name] = root / 'server' / 'ui' / name
    for path in (root / 'server' / 'ui' / 'licenses').iterdir():
        if path.is_file() and re.search(r'license|copying|notice', path.name, re.I):
            mapping[path.relative_to(root).as_posix()] = path
    result = {}
    for name, path in sorted(mapping.items()):
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError(f"Release source escapes project: {name}")
        data = path.read_bytes()
        if name in REVIEWED_FIXTURES:
            data = release_fixture(name, data, root)
        else:
            validate_bytes(name, data, root)
        result[name] = data
    return result


def verify_archive(archive):
    with zipfile.ZipFile(archive) as bundle:
        if bundle.testzip() is not None:
            raise ValueError("ZIP CRC check failed")
        names = bundle.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate ZIP entry")
        roots = {name.split("/")[0] for name in names}
        if len(roots) != 1 or next(iter(roots)) in {"", ".", ".."} or ":" in next(iter(roots)):
            raise ValueError("Expected one release root")
        prefix = next(iter(roots)) + "/"
        manifest = json.loads(bundle.read(prefix + "RELEASE-MANIFEST.json"))
        expected = {prefix + item["path"] for item in manifest["files"]}
        if set(names) != expected | {prefix + "RELEASE-MANIFEST.json"}:
            raise ValueError("Archive contains unmanifested files")
        for item in manifest["files"]:
            relative = Path(item["path"])
            if relative.is_absolute() or ".." in relative.parts or "\\" in item["path"]:
                raise ValueError("Unsafe archive path")
            data = bundle.read(prefix + item["path"])
            if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise ValueError(f"Archive hash mismatch: {item['path']}")
        return manifest


def build_release(root, output_dir):
    root, output_dir = Path(root).resolve(), Path(output_dir).resolve()
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if not re.fullmatch(r"[0-9A-Za-z.+_-]+", version):
        raise ValueError("Unsafe release version")
    files = collect_files(root)
    release_name = f"coreldraw-live-mcp-{version}-windows"
    archive = output_dir / (release_name + ".zip")
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"version":version, "channel":"github-source-windows", "built_locally":True,
                "upstream":"CubicDev1/corel-mcp@235affbfc76c1fb24bae152f52628d888eb42845",
                "files":[{"path":name,"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()}
                         for name,data in files.items()]}
    entries = {**files, "RELEASE-MANIFEST.json":(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode("utf-8")}
    created = False
    try:
        # Exclusive creation preserves the sole verified package and other writers.
        with archive.open("xb") as stream:
            created = True
            with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_DEFLATED) as bundle:
                for name,data in entries.items():
                    info = zipfile.ZipInfo(release_name+"/"+name, date_time=(1980,1,1,0,0,0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o100644 << 16
                    bundle.writestr(info,data)
        verify_archive(archive)
        checksum = archive.with_suffix(archive.suffix + '.sha256')
        with checksum.open('x', encoding='ascii', newline='\n') as stream:
            stream.write(hashlib.sha256(archive.read_bytes()).hexdigest() + '  ' + archive.name + '\n')
    except Exception:
        if created:
            archive.unlink(missing_ok=True)
        raise
    return archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,default=ROOT/"dist")
    args = parser.parse_args()
    archive = build_release(ROOT,args.output_dir)
    print(json.dumps({"archive":str(archive),"bytes":archive.stat().st_size,
                      "sha256":hashlib.sha256(archive.read_bytes()).hexdigest(),
                      "files":len(verify_archive(archive)["files"])},ensure_ascii=False))


if __name__ == "__main__":
    main()
