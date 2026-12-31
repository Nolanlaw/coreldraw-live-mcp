from pathlib import Path
import tracemalloc
import zipfile

import pytest

from core.cdr_mesh import decode_mesh_section, read_mesh_sections
from core.cdr_mesh_edit import rewrite_single_mesh_cdr


MESH = Path(__file__).parent / "fixtures" / "mesh"
TARGET = "content/data/page1.dat"
ROOT = "content/root.dat"
MIB = 1024**2


def _padded_archive(src, member, length):
    with zipfile.ZipFile(MESH / "isolated-native-mesh.cdr") as source, zipfile.ZipFile(
        src, "w", compression=zipfile.ZIP_DEFLATED
    ) as out:
        for name in source.namelist():
            with out.open(name, "w") as writer:
                writer.write(source.read(name))
                if name == member:
                    block = bytes(65536)
                    for _ in range(length * 16):
                        writer.write(block)
                    writer.write(b"tail marker")


@pytest.mark.parametrize("member,length", [(TARGET, 50), (ROOT, 50), (ROOT, 4)])
def test_large_member_memory_and_integrity(tmp_path, member, length):
    src, dst = tmp_path / "source.cdr", tmp_path / "dest.cdr"
    _padded_archive(src, member, length)
    payload = (MESH / "node-alpha.bin").read_bytes()
    tracemalloc.start()
    try:
        if member == ROOT:
            with pytest.raises(ValueError, match="RIFF container"):
                rewrite_single_mesh_cdr(src, dst, payload)
        else:
            result = rewrite_single_mesh_cdr(src, dst, payload)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 2 * MIB
    assert not list(tmp_path.glob(".mesh-*"))
    if member == ROOT:
        assert not dst.exists()
        return
    assert result["delta"] == 261
    with zipfile.ZipFile(src) as before, zipfile.ZipFile(dst) as after:
        assert after.getinfo(TARGET).file_size == before.getinfo(TARGET).file_size + 261
        assert read_mesh_sections(after) == [decode_mesh_section(payload)]
        with after.open(TARGET) as stream:
            stream.seek(-11, 2)
            assert stream.read() == b"tail marker"
