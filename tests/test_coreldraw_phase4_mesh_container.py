from pathlib import Path
import struct
import zipfile

import pytest

from core.cdr_mesh_edit import rewrite_single_mesh_cdr


MESH = Path(__file__).parent / "fixtures" / "mesh"


@pytest.mark.parametrize("member", ["content/root.dat", "content/data/page1.dat", "unrelated.bin"])
def test_unsupported_compression_method_identifies_member(member, tmp_path):
    src = tmp_path / "bad.cdr"
    src.write_bytes((MESH / "isolated-native-mesh.cdr").read_bytes())
    with zipfile.ZipFile(src, "a") as archive:
        archive.writestr("unrelated.bin", b"payload")
    raw = bytearray(src.read_bytes())
    with zipfile.ZipFile(src) as archive:
        local = archive.getinfo(member).header_offset
        central = archive.start_dir
        for info in archive.infolist():
            if info.filename == member:
                break
            central += 46 + sum(struct.unpack_from("<3H", raw, central + 28))
    for index in (local + 8, central + 10):
        struct.pack_into("<H", raw, index, 99)
    src.write_bytes(raw)
    with pytest.raises(ValueError, match="compression method 99") as error:
        rewrite_single_mesh_cdr(src, tmp_path / "dest.cdr", (MESH / "node-alpha.bin").read_bytes())
    assert member in str(error.value)
    assert list(tmp_path.iterdir()) == [src]
