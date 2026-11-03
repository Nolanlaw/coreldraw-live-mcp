"""Comprehensive tests for native Mesh section encoding and isolated CDR container rewriting.

Designed to integrate seamlessly into tests/fixtures/mesh/ in the CorelDRAW project.
Covers:
- Exact byte-level round-trip encoding of all four golden native mesh binaries
- Retention of raw node color records (solid CMYK, RGBA variable length, palette GUIDs)
- Retention of selection flags, knots, trailers, and affine matrix frames
- Explicit rejection of inconsistent anchors, nonfinite floats, and invalid topologies
- True longer (+261 bytes) and shorter (-261 bytes) resource container rewriting
- Decoder verification of rewritten containers through read_mesh_sections
- Preservation of unrelated ZIP members, metadata, and non-target stream bytes
- Immutability of the source CDR file (unchanged SHA-256 and size)
- Explicit rejection of source overwrite identity (src == dst)
- Explicit rejection of non-isolated containers containing non-mesh shapes
- Explicit rejection of corrupt mesh payloads and non-ZIP archives
"""
import copy
import hashlib
import io
import math
from pathlib import Path
import struct
import zipfile

import pytest

from core.cdr_mesh_edit import _iter_riff_chunks

try:
    from core.cdr_mesh_edit import encode_mesh_section, rewrite_single_mesh_cdr
    from core.cdr_mesh import decode_mesh_section, read_mesh_sections
except ImportError:
    from cdr_mesh_edit import encode_mesh_section, rewrite_single_mesh_cdr
    from cdr_mesh import decode_mesh_section, read_mesh_sections


# Support both project installation under tests/ and local workspace inputs
FIXTURES = Path(__file__).parent / "fixtures/mesh"
if not (FIXTURES / "isolated-native-mesh.cdr").is_file():
    alt_inputs = Path(__file__).parent / "inputs"
    if (alt_inputs / "isolated-native-mesh.cdr").is_file():
        FIXTURES = alt_inputs
    else:
        alt_drafts = Path(__file__).parent / "work/coreldraw-full-tooling-goal/mesh-container-drafts/inputs"
        if (alt_drafts / "isolated-native-mesh.cdr").is_file():
            FIXTURES = alt_drafts


GOLDEN_BINARIES = [
    "baseline.bin",
    "node-color.bin",
    "node-alpha.bin",
    "node-moved.bin",
]


def _native_external_references(path):
    # libcdr CDRParser::_redirectX6Chunk confirms that all v16+ 16-byte
    # records use stream/length/offset, or 0xffffffff for inline content.
    with zipfile.ZipFile(path) as archive:
        root = archive.read("content/root.dat")
        files = archive.read("content/dataFileList.dat").decode("utf8").splitlines()
        streams = [archive.read("content/data/" + name) for name in files]
        refs = []
        for tag, payload, position in _iter_riff_chunks(root, 12, len(root)):
            if len(payload) != 16:
                continue
            stream, length, offset, reserved = struct.unpack("<4I", payload)
            if stream == 0xffffffff:
                continue
            assert stream < len(streams) and offset + length <= len(streams[stream])
            refs.append({"tag": tag, "stream": stream, "length": length, "offset": offset,
                         "position": position, "reserved": reserved,
                         "bytes": streams[stream][offset:offset + length]})
        return refs


def test_resize_preserves_every_native_external_resource_not_only_loda(tmp_path):
    source = FIXTURES / "isolated-native-mesh.cdr"
    destination = tmp_path / "expanded-native.cdr"
    receipt = rewrite_single_mesh_cdr(source, destination, (FIXTURES / "node-alpha.bin").read_bytes())
    before, after = _native_external_references(source), _native_external_references(destination)
    assert len(before) == len(after)
    moved_tags = set()
    for old, new in zip(before, after):
        assert (old["tag"], old["stream"], old["reserved"]) == (new["tag"], new["stream"], new["reserved"])
        target = (old["tag"] == b"loda" and old["stream"] == receipt["stream_index"]
                  and old["offset"] == receipt["record_offset"])
        if target:
            continue
        assert old["bytes"] == new["bytes"], f"External native {old['tag']!r} resource changed"
        assert old["length"] == new["length"]
        shifted = old["stream"] == receipt["stream_index"] and old["offset"] >= receipt["record_offset"] + receipt["old_record_size"]
        assert new["offset"] == old["offset"] + (receipt["delta"] if shifted else 0)
        if shifted:
            moved_tags.add(old["tag"])
    assert {b"ftil", b"trfd", b"loda"} <= moved_tags


def test_rewrite_does_not_overwrite_an_existing_destination(tmp_path):
    destination = tmp_path / "keep.cdr"
    destination.write_bytes(b"preserve an existing user delivery")
    with pytest.raises(FileExistsError):
        rewrite_single_mesh_cdr(FIXTURES / "isolated-native-mesh.cdr", destination,
                                (FIXTURES / "node-alpha.bin").read_bytes())
    assert destination.read_bytes() == b"preserve an existing user delivery"


def test_rewrite_rejects_duplicate_archive_members(tmp_path):
    source = tmp_path / "duplicate.cdr"
    with zipfile.ZipFile(FIXTURES / "isolated-native-mesh.cdr") as original, zipfile.ZipFile(source, "w") as copied:
        for member in original.infolist():
            copied.writestr(copy.copy(member), original.read(member.filename))
        with pytest.warns(UserWarning, match="Duplicate"):
            copied.writestr("content/root.dat", original.read("content/root.dat"))
    with pytest.raises(ValueError, match="Duplicate"):
        rewrite_single_mesh_cdr(source, tmp_path / "unwritten.cdr", (FIXTURES / "node-alpha.bin").read_bytes())


def test_boundary_cache_update_matches_independently_saved_native_ui_gold(tmp_path):
    source = FIXTURES / "boundary-isolated-before.cdr"
    actual_native = FIXTURES / "boundary-isolated-after.cdr"
    with zipfile.ZipFile(actual_native) as archive:
        mesh, = read_mesh_sections(archive)
    destination = tmp_path / "rewritten-native-boundary.cdr"
    result = rewrite_single_mesh_cdr(source, destination, encode_mesh_section(mesh), geometry_bounds={
        "before": [-500100, 99713, 99900, -300287],
        "after": [-512556, 99713, 99900, -350110]})
    expected = [(r["tag"], r["bytes"]) for r in _native_external_references(actual_native) if r["tag"] in (b"bbox", b"obbx")]
    observed = [(r["tag"], r["bytes"]) for r in _native_external_references(destination) if r["tag"] in (b"bbox", b"obbx")]
    assert observed == expected
    assert result["geometry_bounds_update"]["bbox_references"] >= 1
    assert result["geometry_bounds_update"]["obbx_references"] >= 1
    with zipfile.ZipFile(destination) as archive:
        rewritten, = read_mesh_sections(archive)
    assert rewritten == mesh


def test_boundary_update_rejects_a_frame_unrelated_to_the_native_source(tmp_path):
    with pytest.raises(ValueError, match="bounds"):
        rewrite_single_mesh_cdr(FIXTURES / "boundary-isolated-before.cdr", tmp_path / "not-written.cdr",
            (FIXTURES / "baseline.bin").read_bytes(), geometry_bounds={"before": [0, 1, 1, 0], "after": [-1, 1, 1, -1]})
    assert not (tmp_path / "not-written.cdr").exists()


@pytest.mark.parametrize("bin_name", GOLDEN_BINARIES)
def test_exact_byte_roundtrip_golden_binaries(bin_name):
    """Every golden native binary must re-encode to exact identical bytes and decode identically."""
    raw = (FIXTURES / bin_name).read_bytes()
    decoded = decode_mesh_section(raw)
    re_encoded = encode_mesh_section(decoded)
    assert re_encoded == raw, f"Re-encoded bytes mismatch for {bin_name}"
    re_decoded = decode_mesh_section(re_encoded)
    assert re_decoded == decoded, f"Re-decoded structure mismatch for {bin_name}"


def test_encode_mesh_preserves_selection_flags_and_knots():
    """Selection flags on knots and control points must be preserved identically."""
    raw = (FIXTURES / "node-color.bin").read_bytes()
    decoded = decode_mesh_section(raw)

    # In node-color.bin, corner node 16 selection altered specific spline point flags
    corner_flags = decoded["splines"]["rows"][4]["point_flags"]
    assert corner_flags[0] == 5
    assert corner_flags[1] == 197
    assert corner_flags[2] == 197

    encoded = encode_mesh_section(decoded)
    re_decoded = decode_mesh_section(encoded)

    assert re_decoded["splines"]["rows"][4]["point_flags"] == corner_flags
    for r in range(len(decoded["splines"]["rows"])):
        assert re_decoded["splines"]["rows"][r]["knots"] == decoded["splines"]["rows"][r]["knots"]
        assert re_decoded["splines"]["rows"][r]["point_flags"] == decoded["splines"]["rows"][r]["point_flags"]
        assert re_decoded["splines"]["rows"][r]["trailer"] == decoded["splines"]["rows"][r]["trailer"]


def test_encode_mesh_preserves_variable_length_rgba_color_records():
    """304-byte variable-length RGBA color records must be preserved with exact alpha and opacity."""
    raw = (FIXTURES / "node-alpha.bin").read_bytes()
    decoded = decode_mesh_section(raw)

    node16 = decoded["nodes"][16]
    assert node16["color"]["kind"] == "rgba"
    assert node16["color"]["alpha_u8"] == 166
    assert len(bytes.fromhex(node16["color"]["raw_hex"])) == 304

    encoded = encode_mesh_section(decoded)
    re_decoded = decode_mesh_section(encoded)

    re_node16 = re_decoded["nodes"][16]
    assert re_node16["color"]["kind"] == "rgba"
    assert re_node16["color"]["alpha_u8"] == 166
    assert re_node16["color"]["rgb"] == [230, 33, 41]
    assert re_node16["color"]["raw_hex"] == node16["color"]["raw_hex"]


def test_encode_mesh_preserves_geometry_and_affine_matrix():
    """Moved control points and affine frame metadata must be preserved identically."""
    raw = (FIXTURES / "node-moved.bin").read_bytes()
    decoded = decode_mesh_section(raw)

    assert decoded["nodes"][13]["position_native"] == [248851, 259770]
    assert decoded["matrix"] == [1, 0, -500100, 0, 1, -300287]
    assert decoded["matrix_metadata"] == [150, 4, 5]

    encoded = encode_mesh_section(decoded)
    re_decoded = decode_mesh_section(encoded)

    assert re_decoded["nodes"][13]["position_native"] == [248851, 259770]
    assert re_decoded["matrix"] == [1, 0, -500100, 0, 1, -300287]
    assert re_decoded["matrix_metadata"] == [150, 4, 5]


def test_encode_mesh_rejection_inconsistent_anchors():
    """Inconsistent row and column anchor points must be rejected with ValueError."""
    decoded = decode_mesh_section((FIXTURES / "baseline.bin").read_bytes())
    decoded["splines"]["rows"][0]["points_native"][0] = [999999, 888888]
    with pytest.raises(ValueError, match="anchors disagree"):
        encode_mesh_section(decoded)


def test_encode_mesh_rejection_nonfinite_knots():
    """NaN or Inf knots must be rejected with ValueError."""
    decoded = decode_mesh_section((FIXTURES / "baseline.bin").read_bytes())
    decoded["splines"]["rows"][0]["knots"][0] = float("nan")
    with pytest.raises(ValueError, match="Nonfinite native Mesh knot"):
        encode_mesh_section(decoded)


def test_encode_mesh_rejection_nonfinite_matrix():
    """NaN or Inf in matrix frame must be rejected with ValueError."""
    decoded = decode_mesh_section((FIXTURES / "baseline.bin").read_bytes())
    decoded["matrix"][0] = float("inf")
    with pytest.raises(ValueError, match="Nonfinite native Mesh affine frame"):
        encode_mesh_section(decoded)


def test_encode_mesh_rejection_invalid_color_record():
    """Color records with unsupported lengths must be rejected with ValueError."""
    decoded = decode_mesh_section((FIXTURES / "baseline.bin").read_bytes())
    decoded["nodes"][0]["color"]["raw_hex"] = "00" * 20
    with pytest.raises(ValueError, match="Unsupported native Mesh node color record length"):
        encode_mesh_section(decoded)


def test_encode_mesh_rejection_invalid_grid_or_type():
    """Non-dict inputs or invalid grid dimensions must be rejected."""
    with pytest.raises(TypeError, match="mesh must be a dict"):
        encode_mesh_section([1, 2, 3])

    decoded = decode_mesh_section((FIXTURES / "baseline.bin").read_bytes())
    decoded["grid"]["node_rows"] = 1
    with pytest.raises(ValueError, match="Unsupported native Mesh grid dimensions"):
        encode_mesh_section(decoded)


# ---------------------------------------------------------------------------
# Container Rewriting Tests
# ---------------------------------------------------------------------------

def test_rewrite_single_mesh_cdr_longer_resource_expansion(tmp_path):
    """Rewriting with a larger mesh payload (+261 bytes) expands the resource and shifts subsequent objects."""
    src = FIXTURES / "isolated-native-mesh.cdr"
    dst = tmp_path / "expanded_mesh.cdr"
    longer_payload = (FIXTURES / "node-alpha.bin").read_bytes()

    result = rewrite_single_mesh_cdr(src, dst, longer_payload)

    assert result["old_resource_bytes"] == 3758
    assert result["new_resource_bytes"] == 4019
    assert result["delta"] == 261
    assert result["old_record_size"] == 4580
    assert result["new_record_size"] == 4580 + 261
    assert result["shifted_loda_count"] == 2

    assert zipfile.is_zipfile(dst)

    with zipfile.ZipFile(dst, "r") as archive:
        meshes = read_mesh_sections(archive)
    assert len(meshes) == 1
    mesh = meshes[0]
    assert mesh["resource"]["bytes"] == 4019
    assert mesh["resource"]["sha256"] == hashlib.sha256(longer_payload).hexdigest()
    assert mesh["nodes"][16]["color"]["kind"] == "rgba"
    assert mesh["nodes"][16]["color"]["alpha_u8"] == 166


def test_rewrite_single_mesh_cdr_shorter_resource_contraction(tmp_path):
    """Rewriting with a smaller mesh payload (-261 bytes) contracts the resource correctly."""
    src = FIXTURES / "isolated-native-mesh.cdr"
    expanded_cdr = tmp_path / "expanded.cdr"
    alpha_payload = (FIXTURES / "node-alpha.bin").read_bytes()
    rewrite_single_mesh_cdr(src, expanded_cdr, alpha_payload)

    contracted_cdr = tmp_path / "contracted.cdr"
    color_payload = (FIXTURES / "node-color.bin").read_bytes()
    result = rewrite_single_mesh_cdr(expanded_cdr, contracted_cdr, color_payload)

    assert result["old_resource_bytes"] == 4019
    assert result["new_resource_bytes"] == 3758
    assert result["delta"] == -261
    assert result["shifted_loda_count"] == 2

    with zipfile.ZipFile(contracted_cdr, "r") as archive:
        meshes = read_mesh_sections(archive)
    assert len(meshes) == 1
    mesh = meshes[0]
    assert mesh["resource"]["bytes"] == 3758
    assert mesh["resource"]["sha256"] == hashlib.sha256(color_payload).hexdigest()
    assert mesh["nodes"][16]["color"]["kind"] == "cmyk"
    assert mesh["nodes"][16]["color"]["cmyk_u8"] == [0, 255, 255, 0]


def test_rewrite_single_mesh_cdr_preserves_unrelated_members_and_non_target_bytes(tmp_path):
    """Unrelated ZIP members, metadata, and non-target bytes in page1.dat must be preserved exactly."""
    src = FIXTURES / "isolated-native-mesh.cdr"
    dst = tmp_path / "preserved.cdr"
    payload = (FIXTURES / "node-alpha.bin").read_bytes()

    rewrite_single_mesh_cdr(src, dst, payload)

    with zipfile.ZipFile(src, "r") as src_zip, zipfile.ZipFile(dst, "r") as dst_zip:
        src_names = set(src_zip.namelist())
        dst_names = set(dst_zip.namelist())
        assert src_names == dst_names, "ZIP member set must be identical"

        for member_name in [
            "mimetype",
            "previews/thumbnail.png",
            "previews/page1.png",
            "color/color.xml",
            "color/docPalette.xml",
            "META-INF/container.xml",
            "META-INF/metadata.xml",
            "content/dataFileList.dat",
            "content/data/data1.dat",
            "content/data/masterPage.dat",
        ]:
            src_bytes = src_zip.read(member_name)
            dst_bytes = dst_zip.read(member_name)
            assert src_bytes == dst_bytes, f"Unrelated member {member_name} was modified"

        mimetype_info = dst_zip.getinfo("mimetype")
        assert mimetype_info.compress_type == 0, "mimetype must remain uncompressed (stored)"

        src_page = src_zip.read("content/data/page1.dat")
        dst_page = dst_zip.read("content/data/page1.dat")
        assert src_page[:598] == dst_page[:598], "Pre-mesh bytes in page1.dat were altered"

        src_obj8 = src_page[5322:5322 + 111]
        dst_obj8 = dst_page[5322 + 261:5322 + 261 + 111]
        assert src_obj8 == dst_obj8, "Subsequent object record payload altered"

        src_obj9 = src_page[5433:5433 + 60]
        dst_obj9 = dst_page[5433 + 261:5433 + 261 + 60]
        assert src_obj9 == dst_obj9, "Subsequent object record payload altered"


def test_rewrite_single_mesh_cdr_source_file_remains_unchanged(tmp_path):
    """The source CDR file must remain completely untouched (SHA-256 and size preserved)."""
    src = FIXTURES / "isolated-native-mesh.cdr"
    src_bytes_before = src.read_bytes()
    src_sha_before = hashlib.sha256(src_bytes_before).hexdigest()

    dst = tmp_path / "rewritten.cdr"
    payload = (FIXTURES / "node-alpha.bin").read_bytes()
    rewrite_single_mesh_cdr(src, dst, payload)

    src_bytes_after = src.read_bytes()
    src_sha_after = hashlib.sha256(src_bytes_after).hexdigest()

    assert src_sha_before == src_sha_after, "Source file SHA-256 changed after rewrite"
    assert len(src_bytes_before) == len(src_bytes_after), "Source file length changed after rewrite"


def test_rewrite_single_mesh_cdr_rejects_source_overwrite_identity():
    """Attempting to overwrite the source file (src == dst) must be rejected with ValueError."""
    src = FIXTURES / "isolated-native-mesh.cdr"
    payload = (FIXTURES / "baseline.bin").read_bytes()
    with pytest.raises(ValueError, match="source overwrite identity rejected"):
        rewrite_single_mesh_cdr(src, src, payload)


def test_rewrite_single_mesh_cdr_rejects_non_mesh_shapes(tmp_path):
    """Containers with other native shapes (such as kind 1 rectangles in baseline.cdr) must be rejected."""
    baseline_cdr = FIXTURES / "baseline.cdr"
    payload = (FIXTURES / "node-alpha.bin").read_bytes()
    dst = tmp_path / "should_fail.cdr"

    if baseline_cdr.is_file():
        with pytest.raises(ValueError, match="Source CDR contains non-mesh shapes"):
            rewrite_single_mesh_cdr(baseline_cdr, dst, payload)
    else:
        synthetic = tmp_path / "synthetic_with_rect.cdr"
        _create_synthetic_cdr_with_shape(FIXTURES / "isolated-native-mesh.cdr", synthetic, kind=1)
        with pytest.raises(ValueError, match="Source CDR contains non-mesh shapes"):
            rewrite_single_mesh_cdr(synthetic, dst, payload)


def test_rewrite_single_mesh_cdr_rejects_missing_or_invalid_inputs(tmp_path):
    """Missing source files, non-ZIP files, and corrupted mesh payloads must be rejected."""
    dst = tmp_path / "out.cdr"
    valid_payload = (FIXTURES / "baseline.bin").read_bytes()

    with pytest.raises(FileNotFoundError, match="Source CDR file not found"):
        rewrite_single_mesh_cdr(tmp_path / "nonexistent.cdr", dst, valid_payload)

    non_zip = tmp_path / "plain_text.txt"
    non_zip.write_text("Hello world")
    with pytest.raises(ValueError, match="not a valid ZIP archive"):
        rewrite_single_mesh_cdr(non_zip, dst, valid_payload)

    src = FIXTURES / "isolated-native-mesh.cdr"
    with pytest.raises(ValueError):
        rewrite_single_mesh_cdr(src, dst, b"corrupted_mesh_payload_bytes")


def _create_synthetic_cdr_with_shape(base_cdr_path, out_cdr_path, kind=1):
    """Helper to synthesize a test CDR containing an additional shape kind."""
    with zipfile.ZipFile(base_cdr_path, "r") as archive:
        root_data = bytearray(archive.read("content/root.dat"))
        page1_data = bytearray(archive.read("content/data/page1.dat"))

        offset = len(page1_data)
        record = struct.pack("<5I", 24, 0, 20, 20, kind) + b"\x00" * 4
        page1_data.extend(record)

        loda = b"loda" + struct.pack("<I", 16) + struct.pack("<4I", 2, 24, offset, 0)
        root_data.extend(loda)
        struct.pack_into("<I", root_data, 4, len(root_data) - 8)

        with zipfile.ZipFile(out_cdr_path, "w") as out:
            for item in archive.infolist():
                zinfo = copy.copy(item)
                if item.filename == "content/root.dat":
                    out.writestr(zinfo, bytes(root_data))
                elif item.filename == "content/data/page1.dat":
                    out.writestr(zinfo, bytes(page1_data))
                else:
                    out.writestr(zinfo, archive.read(item.filename))
