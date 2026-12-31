from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
import zipfile

import pytest

from core import cdr_mesh_edit as editor
from core.cdr_mesh import read_mesh_sections


MESH = Path(__file__).parent / "fixtures" / "mesh"


def test_two_writers_cannot_overwrite_the_winner(tmp_path, monkeypatch):
    destination = tmp_path / "shared.cdr"
    barrier = Barrier(2, timeout=10)
    publish = editor._publish_new

    def synchronized(staged, dst):
        barrier.wait()
        publish(staged, dst)

    def write(payload):
        try:
            return editor.rewrite_single_mesh_cdr(
                MESH / "isolated-native-mesh.cdr", destination, (MESH / payload).read_bytes()
            )["new_resource_sha256"]
        except FileExistsError:
            return None

    monkeypatch.setattr(editor, "_publish_new", synchronized)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(write, ["node-color.bin", "node-alpha.bin"]))
    assert results.count(None) == 1
    with zipfile.ZipFile(destination) as archive:
        actual, = read_mesh_sections(archive)
    assert actual["resource"]["sha256"] in results
    assert list(tmp_path.iterdir()) == [destination]


@pytest.mark.parametrize("competing", [True, False])
def test_legacy_publish_fault_is_observable_and_safe(tmp_path, monkeypatch, competing):
    original = editor.os.replace
    dst = tmp_path / "user.cdr"

    def injected(source, destination):
        if competing:
            destination.write_bytes(b"user")
            return original(source, destination)
        raise OSError("publish failure")

    monkeypatch.setattr(editor.os, "replace", injected)
    with pytest.raises(FileExistsError if competing else OSError, match="already exists|publish failure"):
        editor.rewrite_single_mesh_cdr(MESH / "isolated-native-mesh.cdr", dst, (MESH / "baseline.bin").read_bytes())
    assert not list(tmp_path.glob(".mesh-*"))
    if competing:
        assert dst.read_bytes() == b"user"
    else:
        assert not dst.exists()
