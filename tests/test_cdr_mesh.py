from pathlib import Path
import struct
from zipfile import ZipFile

import pytest

from core.cdr_mesh import decode_mesh_section, read_mesh_sections


FIXTURES = Path(__file__).parent / "fixtures/mesh"


def test_native_cdr_indirection_finds_mesh_among_ordinary_shapes():
    with ZipFile(FIXTURES / "baseline.cdr") as archive:
        meshes = read_mesh_sections(archive)
    assert len(meshes) == 1
    assert len(meshes[0]["nodes"]) == 20
    assert meshes[0]["resource"]["sha256"] == "647cbd65e60d34ccd8a8c8f199ca4e5f577622e2e2b6baed86f8e93c072bc083"


def test_native_grid_reads_all_nodes_control_points_and_affine_frame():
    mesh = decode_mesh_section((FIXTURES / "baseline.bin").read_bytes())
    assert mesh["grid"] == {"columns": 3, "rows": 4, "node_columns": 4, "node_rows": 5}
    assert len(mesh["nodes"]) == 20
    assert mesh["nodes"][0]["position_native"] == [0, 0]
    assert mesh["nodes"][19]["position_native"] == [600000, 400000]
    assert mesh["nodes"][16]["color"]["rgb"] == [40, 110, 190]
    assert all(n["color"]["transparency"] == 0 for n in mesh["nodes"])
    assert [len(s["points_native"]) for s in mesh["splines"]["rows"]] == [10] * 5
    assert [len(s["points_native"]) for s in mesh["splines"]["columns"]] == [13] * 4
    assert mesh["matrix"] == [1, 0, -500100, 0, 1, -300287]


def test_palette_color_keeps_geometry_and_retains_native_selection_flags():
    base = decode_mesh_section((FIXTURES / "baseline.bin").read_bytes())
    changed = decode_mesh_section((FIXTURES / "node-color.bin").read_bytes())
    flags_changed = []
    for axis in ("rows", "columns"):
        for curve_index, (old, new) in enumerate(zip(base["splines"][axis], changed["splines"][axis])):
            assert {k: v for k, v in old.items() if k != "point_flags"} == {
                k: v for k, v in new.items() if k != "point_flags"}
            flags_changed.extend((axis, curve_index, point, a, b)
                for point, (a, b) in enumerate(zip(old["point_flags"], new["point_flags"])) if a != b)
    # The actual palette action selected the corner and its handles. Preserve
    # these native bytes; do not confuse selection with moved geometry.
    assert flags_changed == [
        ("rows", 4, 0, 4, 5), ("rows", 4, 1, 192, 197), ("rows", 4, 2, 192, 197),
        ("columns", 0, 10, 192, 197), ("columns", 0, 11, 192, 197), ("columns", 0, 12, 132, 133)]
    assert [n["position_native"] for n in changed["nodes"]] == [n["position_native"] for n in base["nodes"]]
    assert changed["nodes"][16]["color"]["kind"] == "cmyk"
    assert changed["nodes"][16]["color"]["cmyk_u8"] == [0, 255, 255, 0]
    assert changed["nodes"][16]["color"]["palette_guid_bytes"] == "cb19cdcc75465e4a8bdad0bbbaab8af0"
    for index in range(20):
        if index != 16:
            assert changed["nodes"][index] == base["nodes"][index]


def test_native_alpha_is_read_from_variable_length_rgba_record():
    before = decode_mesh_section((FIXTURES / "node-color.bin").read_bytes())
    after = decode_mesh_section((FIXTURES / "node-alpha.bin").read_bytes())
    color = after["nodes"][16]["color"]
    assert color["kind"] == "rgba"
    # This is Corel's actual CMYK-to-RGBA conversion when adding transparency.
    assert color["rgb"] == [230, 33, 41]
    assert color["alpha_u8"] == 166
    assert color["transparency"] == 89 / 255
    assert color["opacity"] == 166 / 255
    assert len(bytes.fromhex(color["raw_hex"])) == 304
    assert after["matrix"] == before["matrix"]
    for index in range(20):
        if index != 16:
            assert after["nodes"][index] == before["nodes"][index]


def test_dragged_anchor_and_its_four_handles_are_independently_read():
    before = decode_mesh_section((FIXTURES / "node-alpha.bin").read_bytes())
    after = decode_mesh_section((FIXTURES / "node-moved.bin").read_bytes())
    assert before["nodes"][13]["position_native"] == [200000, 300000]
    assert after["nodes"][13]["position_native"] == [248851, 259770]
    assert after["splines"]["rows"][3]["points_native"][2:5] == [
        [182184, 259770], [248851, 259770], [315518, 259770]]
    assert after["splines"]["columns"][1]["points_native"][8:11] == [
        [248851, 226437], [248851, 259770], [248851, 293103]]
    for index in range(20):
        assert after["nodes"][index]["color"] == before["nodes"][index]["color"]
        if index != 13:
            assert after["nodes"][index]["position_native"] == before["nodes"][index]["position_native"]


def test_inconsistent_native_row_and_column_anchor_is_rejected():
    data = bytearray((FIXTURES / "baseline.bin").read_bytes())
    struct.pack_into("<i", data, 24, 1)
    with pytest.raises(ValueError, match="anchors disagree"):
        decode_mesh_section(data)


@pytest.mark.parametrize("offset,value,message", [
    (4, 151, "header"),
    (8, 100000, "dimensions"),
    (16, 151, "topology"),
    (2806, 400000, "color record length"),
])
def test_unsupported_or_corrupt_native_layout_is_not_silently_accepted(offset, value, message):
    data = bytearray((FIXTURES / "baseline.bin").read_bytes())
    struct.pack_into("<I", data, offset, value)
    with pytest.raises(ValueError, match=message):
        decode_mesh_section(data)


def test_unknown_node_color_metadata_is_retained_in_raw_record_and_digest():
    original = (FIXTURES / "baseline.bin").read_bytes()
    changed = bytearray(original)
    changed[2852] ^= 1
    before, after = decode_mesh_section(original), decode_mesh_section(changed)
    assert before["nodes"][0]["color"]["rgb"] == after["nodes"][0]["color"]["rgb"]
    assert before["nodes"][0]["color"]["raw_hex"] != after["nodes"][0]["color"]["raw_hex"]
    assert before["resource"]["sha256"] != after["resource"]["sha256"]
