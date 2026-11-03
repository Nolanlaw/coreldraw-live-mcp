"""Distribution boundaries and relocated configuration behavior."""
import importlib.util
import json
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = load_script("build_release")
configure = load_script("configure_project")


def fixture_tree(root):
    for name in release.ROOT_FILES + release.SERVER_FILES + release.PUBLIC_FILES + release.THIRD_PARTY_LICENSES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('[project]\nversion="0.0.0"\n' if name == "pyproject.toml" else "public source\n", encoding="utf-8")
    for directory in release.SOURCE_DIRS:
        (root / directory).mkdir(parents=True, exist_ok=True)
        (root / directory / "public.py").write_text("pass\n", encoding="utf-8")
    for name in release.SCRIPTS:
        (root / "scripts").mkdir(exist_ok=True)
        (root / "scripts" / name).write_text("pass\n", encoding="utf-8")
    for name in release.DOCS + ("RELEASE_README.md",):
        (root / "docs").mkdir(exist_ok=True)
        (root / "docs" / name).write_text("Public preview\n", encoding="utf-8")
    for name in release.INTEGRATIONS:
        (root / 'integrations').mkdir(exist_ok=True)
        (root / 'integrations' / name).write_text('public integration\n',encoding='utf-8')
    (root / "requirements-local.lock").write_text("example==1.0\n", encoding="utf-8")
    for name in release.UI_FILES:
        path = root / 'server' / 'ui' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('public browser asset\n', encoding='utf-8')
    (root / 'server' / 'ui' / 'licenses').mkdir()
    (root / 'server' / 'ui' / 'licenses' / 'example-LICENSE').write_text('MIT\n', encoding='utf-8')
    for name in release.REVIEWED_FIXTURES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == '.cdr':
            with zipfile.ZipFile(path, 'w') as sample:
                sample.writestr('META-INF/metadata.xml',
                    '<dc:creator><rdf:Seq><rdf:li>Sample Creator</rdf:li></rdf:Seq></dc:creator>'
                    '<crl:LastAuthor>Sample Creator</crl:LastAuthor>')
                sample.writestr('content/data.dat', b'\x00synthetic native data')
        else:
            path.write_bytes(b'\x00synthetic fixture')


def test_release_allowlist_excludes_private_work_and_verifies_restored_bytes(tmp_path):
    root = tmp_path / "source"
    fixture_tree(root)
    for name in ("evidence/private.json", "work/private.txt", ".codex/config.toml", "output/client.cdr", ".env"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("private", encoding="utf-8")
    archive = release.build_release(root, tmp_path / "dist")
    manifest = release.verify_archive(archive)
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(tmp_path / "restored")
        assert not any("private" in name or "/output/" in name or "/.codex/" in name for name in bundle.namelist())
        prefix = Path(bundle.namelist()[0]).parts[0]
        assert prefix + '/server/ui/replay.js' in bundle.namelist()
        assert prefix + '/server/ui/licenses/example-LICENSE' in bundle.namelist()
        for license_path in release.THIRD_PARTY_LICENSES:
            assert prefix + '/' + license_path in bundle.namelist()
        assert prefix + '/Install.cmd' in bundle.namelist()
        assert prefix + '/.github/workflows/ci.yml' in bundle.namelist()
        assert archive.with_suffix(archive.suffix + '.sha256').is_file()
    for item in manifest["files"]:
        assert (tmp_path / "restored" / prefix / item["path"]).read_bytes() == release.collect_files(root)[item["path"]]


def test_release_never_overwrites_an_existing_delivery(tmp_path):
    root = tmp_path / "source"
    fixture_tree(root)
    archive = release.build_release(root, tmp_path / "dist")
    original = archive.read_bytes()
    with pytest.raises(FileExistsError):
        release.build_release(root, tmp_path / "dist")
    assert archive.read_bytes() == original


def test_release_keeps_only_reviewed_binary_fixtures_and_strips_author(tmp_path):
    root = tmp_path / 'source'
    fixture_tree(root)
    (root / 'tests/fixtures/mesh/unreviewed.cdr').write_bytes(b'private')
    files = release.collect_files(root)
    assert 'tests/fixtures/mesh/unreviewed.cdr' not in files
    assert set(release.REVIEWED_FIXTURES) <= files.keys()
    with zipfile.ZipFile(__import__('io').BytesIO(files['tests/fixtures/mesh/baseline.cdr'])) as cdr:
        assert b'Sample Creator' not in cdr.read('META-INF/metadata.xml')
        assert cdr.read('content/data.dat') == b'\x00synthetic native data'


def test_release_preserves_an_existing_checksum_and_removes_only_its_new_archive(tmp_path):
    root = tmp_path / 'source'
    fixture_tree(root)
    output = tmp_path / 'dist'
    output.mkdir()
    archive = output / 'coreldraw-live-mcp-0.0.0-windows.zip'
    checksum = archive.with_suffix('.zip.sha256')
    checksum.write_bytes(b'previous verified receipt\n')
    with pytest.raises(FileExistsError):
        release.build_release(root, output)
    assert checksum.read_bytes() == b'previous verified receipt\n'
    assert not archive.exists()


def test_windows_entries_are_ascii_with_crlf_for_paths_with_unicode():
    for name in release.PUBLIC_FILES:
        if name.endswith('.cmd'):
            content = (ROOT / name).read_bytes()
            content.decode('ascii')
            assert b'\r\n' in content and b'\n' not in content.replace(b'\r\n', b'')


def test_private_workspace_path_is_rejected_before_archive_creation(tmp_path):
    root = tmp_path / "source"
    fixture_tree(root)
    (root / "server" / "server.py").write_text(str(root.resolve()), encoding="utf-8")
    with pytest.raises(ValueError, match="Private local path"):
        release.build_release(root, tmp_path / "dist")
    assert not (tmp_path / "dist").exists()


def test_relocated_config_handles_unicode_quotes_and_keeps_existing_config(tmp_path):
    root = tmp_path / "图稿 O'Brien"
    root.mkdir()
    content = configure.render_config(root, Path(sys.executable))
    data = tomllib.loads(content)["mcp_servers"]["coreldraw_local"]
    assert Path(data["cwd"]) == root.resolve()
    assert Path(data["args"][2]) == root / "server" / "server.py"
    path = configure.write_project_config(root, content)
    with pytest.raises(FileExistsError):
        configure.write_project_config(root, "changed")
    assert path.read_text(encoding="utf-8") == content
