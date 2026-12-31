"""Offline Track 2 regressions. All native inputs are recorded data or test doubles."""
import struct
import sys
import zipfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import test_operations as native
from core import (advanced_fills, appearance, cdr_mesh, cdr_mesh_edit, dimensions, effects,
                  geometry, mesh_nodes, node_topology, operations, sessions, special_fills, symbols)
from core.verification import check_patch


def path(*points, closed=False):
    return {"closed": closed, "nodes": list(points),
            "node_info": [{"index": i + 1, "type": 0} for i in range(len(points))],
            "segments": [{"type": 0} for _ in range(len(points) - 1 + closed)]}


def cubic(a, b):
    return {"type": 1, "StartingControlPoint": a, "EndingControlPoint": b}


@pytest.mark.parametrize("kind,handle", [
    ("smooth", (1, 1)), ("symmetric", (1, 1)), ("smooth", (2, 0)),
    ("symmetric", (1, 0)), ("symmetric", (-1, 0))])
def test_continuity_requires_geometric_proof(kind, handle):
    p = path((0, 0), (1, 0), (3, 0))
    p["segments"] = [cubic((0, 0), (0, 0)), cubic((2, 0), (3, 0))]
    q = deepcopy(p)
    q["node_info"][1]["type"] = geometry.NODE_TYPES[kind]
    op = dict(op="curve.node_set_type", subpath_index=1, node_index=2, node_type=kind)
    geometry.verify_node_edit([p], [q], op)
    q["segments"][0]["EndingControlPoint"] = handle
    with pytest.raises(RuntimeError):
        geometry.verify_node_edit([p], [q], op)


def test_join_checks_order_endpoints_and_multiplicity():
    a, b = path((0, 0), (1, 0)), path((2, 0), (3, 0))
    op = dict(op="curve.nodes_join", subpath_index=1, target_subpath_index=2)
    with pytest.raises((RuntimeError, ValueError)):
        node_topology.verify_node_topology([a, b], [path((60, 0), (70, 0))], op)
    op.update(node_index=2, target_node_index=1)
    for xs in [(0, 1, 2, 3), (0, 1.5, 3), (3, 2, 1, 0)]:
        node_topology.verify_node_topology([a, b], [path(*[(x, 0) for x in xs])], op)
    for xs in [(0, 1, 3, 2), (0, 1, 1, 2, 3), (0, 3), (0, 9, 3)]:
        with pytest.raises(RuntimeError):
            node_topology.verify_node_topology([a, b], [path(*[(x, 0) for x in xs])], op)


def test_closed_reverse_binds_handles_to_directed_edges():
    p = path((0, 0), (1, 0), (1, 1), (0, 1), closed=True)
    p["segments"][0] = cubic((0, -1), (1, -1))
    q = path((1, 1), (1, 0), (0, 0), (0, 1), closed=True)
    q["segments"][1] = cubic((1, -1), (0, -1))
    op = {"op": "curve.subpath_reverse"}
    node_topology.verify_node_topology([p], [q], op)
    node_topology.verify_node_topology([q], [p], op)
    q["nodes"] = list(reversed(p["nodes"]))
    with pytest.raises(RuntimeError):
        node_topology.verify_node_topology([p], [q], op)


@pytest.mark.parametrize("offset", [0, 1])
def test_segment_offset_is_interior(offset):
    with pytest.raises(ValueError):
        node_topology.SegmentAddNode(target="s", segment_index=1, offset=offset)


def test_line_split_cannot_turn_into_cubic():
    q = path((0, 0), (1, 0), (2, 0))
    q["segments"][0] = cubic((0, 1), (1, 1))
    with pytest.raises(RuntimeError):
        node_topology.verify_node_topology([path((0, 0), (2, 0))], [q],
                                           dict(op="curve.segment_add_node", segment_index=1))


def test_offline_boolean_topology_and_equal_bounds_damage():
    outer = [(0, 0), (5, 0), (5, 5), (0, 5)]
    inner = [(1, 1), (2, 1), (2, 2), (1, 2)]
    proof = geometry.verify_boolean_geometry([inner], [outer], [outer, inner[::-1]], "subtract")
    assert (proof["area"], proof["holes"], proof["components"], proof["orientation"]) == (24, 1, 1, [1, -1])
    with pytest.raises(RuntimeError):
        geometry.verify_boolean_geometry([inner], [outer], [outer, [(x+1, y) for x, y in inner]], "subtract")
    other = [(x+10, y) for x, y in inner]
    assert geometry.verify_boolean_geometry([inner], [other], [inner, other], "union")["components"] == 2


MESH = Path(__file__).parent / "fixtures/mesh"


@pytest.mark.parametrize("binary", sorted(MESH.glob("*.bin")), ids=lambda f: f.stem)
def test_golden_mesh_is_byte_exact(binary):
    raw = binary.read_bytes()
    assert cdr_mesh_edit.encode_mesh_section(cdr_mesh.decode_mesh_section(raw)) == raw


def mesh_fixture(name="baseline"):
    return cdr_mesh.decode_mesh_section((MESH / (name + ".bin")).read_bytes())


@pytest.mark.parametrize("bad", [{"column": 1}, {"column": -1}, {"row": None}])
def test_mesh_node_map_must_be_bijective(bad):
    data = mesh_fixture()
    data["nodes"][0].update(bad)
    with pytest.raises(ValueError):
        cdr_mesh_edit.encode_mesh_section(data)


def test_mesh_cmyk_transparency_policy_and_fold_detection():
    data = mesh_fixture("node-color")
    edit = {"row": 4, "column": 0, "transparency": .35}
    color = data["nodes"][16]["color"]
    assert "CMYK" in mesh_nodes.guard_mesh_color_model(color, edit)
    for opts in ({"preserve_color_model": True}, {"color_model_policy": "preserve"}):
        with pytest.raises(ValueError, match="CMYK"):
            mesh_nodes.edit_mesh_nodes(data, [edit], **opts)
    mesh_nodes.verify_mesh_cell_orientation(data)
    fold = [{"row": 1, "column": 1, "x_local_mm": -2, "y_local_mm": 10}]
    with pytest.raises(ValueError, match="inverted"):
        mesh_nodes.edit_mesh_nodes(data, fold)
    changed = mesh_nodes.edit_mesh_nodes(data, fold, validate_orientation=False)
    with pytest.raises(ValueError, match="inverted"):
        mesh_nodes.verify_mesh_cell_orientation(changed)


BOX = [0, 20, 40, 0]
CHANGED_BOX = [-10, 25, 40, 0]


def synthetic_cdr(filename, fault=None):
    def chunk(tag, data):
        return tag + struct.pack("<I", len(data)) + data + bytes(len(data) % 2)

    def ref(tag, n, start):
        stream = int(fault in ("alias", "duplicate") and tag == b"tail")
        return chunk(tag, struct.pack("<4I", stream, n, start, 42))

    mesh = (MESH / "baseline.bin").read_bytes()
    end = len(mesh) + 32
    record = struct.pack("<8I", end, 1, 20, 24 if fault == "tables" else 28, 32, 32, end, 100) + mesh
    cache = struct.pack("<12i", *(BOX * 3))
    stream = cache * 2 + record + b"abc12345"
    sibling = chunk(b"LIST", b"obj " + ref(b"bbox", 16, 0) + ref(b"obbx", 32, 16))
    obj = chunk(b"LIST", b"obj " + ref(b"bbox", 16, 48) + ref(b"obbx", 32, 64)
                + chunk(b"LIST", b"lgob" + ref(b"loda", len(record), 96)))
    tail = ref(b"ftil", 3, 96 + end) + ref(b"tail", 5, 96 + end + (2 if fault == "overlap" else 3))
    version = chunk(b"vrsn", struct.pack("<4I", 0xffffffff, 2, 2101 if fault == "vrsn" else 2100, 0))
    root = chunk(b"RIFF", (b"CDR?" if fault == "version" else b"CDRM") + version + sibling + obj + tail)
    with zipfile.ZipFile(filename, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("content/root.dat", root)
        names = {"alias": b"x.dat\nX.dat", "duplicate": b"x.dat\nx.dat"}.get(fault, b"x.dat")
        z.writestr("content/dataFileList.dat", names)
        if fault == "alias":
            z.writestr("content/data/X.dat", stream)
        z.writestr("content/data/x.dat", stream)
        z.writestr("unrelated", bytes(range(256)))
    return stream, end


def test_synthetic_mesh_relocation_and_sibling_bounds(tmp_path):
    src, mid, dst = [tmp_path / name for name in ("src", "mid", "dst")]
    original, size = synthetic_cdr(src)
    for target, source, payload, delta in [(mid, src, "node-alpha", 261), (dst, mid, "baseline", -261)]:
        bounds = {"before": BOX, "after": CHANGED_BOX} if delta > 0 else None
        proof = cdr_mesh_edit.rewrite_single_mesh_cdr(source, target, (MESH / (payload + ".bin")).read_bytes(),
                                                    geometry_bounds=bounds)
        assert proof["delta"] == delta and proof["shifted_reference_count"] == 2
        with zipfile.ZipFile(target) as z, zipfile.ZipFile(src) as old:
            data = z.read("content/data/x.dat")
            assert data[:48] == original[:48]
            assert struct.unpack_from("<4i", data, 48) == tuple(CHANGED_BOX)
            assert data[96 + proof["new_record_size"]:] == original[96 + size:]
            root = z.read("content/root.dat")
            for tag, distance in ((b"ftil", 0), (b"tail", 3)):
                assert struct.unpack_from("<I", root, root.index(tag) + 16)[0] == 96 + proof["new_record_size"] + distance
            assert z.read("unrelated") == old.read("unrelated")
            assert z.getinfo("unrelated").CRC == old.getinfo("unrelated").CRC
            assert cdr_mesh.read_mesh_sections(z) == [mesh_fixture(payload)]


@pytest.mark.parametrize("fault", ["alias", "duplicate", "version", "vrsn", "overlap", "tables"])
def test_malformed_container_never_published(tmp_path, fault):
    src, dst = tmp_path / "src", tmp_path / "dst"
    synthetic_cdr(src, fault)
    before = src.read_bytes()
    with pytest.raises(ValueError):
        cdr_mesh_edit.rewrite_single_mesh_cdr(src, dst, (MESH / "node-alpha.bin").read_bytes())
    assert src.read_bytes() == before and list(tmp_path.iterdir()) == [src]


def test_atomic_publish_failure_cleans_staging(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    synthetic_cdr(src)

    def fail(staged, target):
        assert staged.parent == target.parent and not target.exists()
        with zipfile.ZipFile(staged) as z:
            assert cdr_mesh.read_mesh_sections(z) == [mesh_fixture("node-alpha")]
        raise OSError("injected failure")

    monkeypatch.setattr(cdr_mesh_edit.os, "replace", fail)
    with pytest.raises(OSError, match="injected"):
        cdr_mesh_edit.rewrite_single_mesh_cdr(src, dst, (MESH / "node-alpha.bin").read_bytes())
    assert list(tmp_path.iterdir()) == [src]


BOX_MM = {"x": 0, "y": 0, "width": 10, "height": 20}


def shape(sid="1", **state):
    return {"shape_id": sid, "name": "s" + sid, "parent_path": [], "bounds": dict(BOX_MM), **state}


def page(*objects):
    return {"shapes": list(objects), "layers": [], "canvas": {"width": 100, "height": 100}}


def verify(before, after, *ops):
    return check_patch(page(before), page(after), [{"target": "1", **op} for op in ops],
                       [{"index": i, "op": op["op"], "shape_id": "1"} for i, op in enumerate(ops)])


@pytest.mark.parametrize("rows", [[], None, {}, "wrong", [{"shape_id": "1"}] * 2])
def test_receipt_count_checked_before_snapshots(rows):
    with pytest.raises(RuntimeError, match="^READBACK_FAILED: receipt count does not match operation count$"):
        check_patch({}, {}, [{"op": "fill.remove"}], rows)


@pytest.mark.parametrize("row", [None, {}, {"shape_id": ""}, {"shape_id": "1", "index": 1},
                                  {"shape_id": "1", "op": "shape.move"}])
def test_receipt_validation_and_minimal_compatibility(row):
    state = page(shape())
    op = {"op": "fill.remove", "target": "1"}
    check_patch(state, state, [op], ({"shape_id": "1"},))
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        check_patch(state, state, [op], [row])


@pytest.mark.parametrize("scope", [{}, (), [None], [{}], [{"object_id": "1"}],
    [{"object_id": " ", "properties": []}], [{"object_id": "1", "properties": "bounds"}],
    [{"object_id": "1", "properties": [None]}], [{"object_id": "1", "properties": {" "}}]])
def test_scope_validation(scope):
    with pytest.raises(ValueError):
        check_patch(page(), page(), [], [], scope)


@pytest.mark.parametrize("create", [True, False])
def test_scope_includes_object_lifetimes(create):
    before, after = (page(), page(shape())) if create else (page(shape()), page())
    op = {"op": "shape.create_rectangle", "bounds": BOX_MM} if create else {"op": "shape.delete", "target": "1"}
    for denied in ([], [{"object_id": "1", "properties": ["bounds"]}]):
        with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
            check_patch(before, after, [op], [{"shape_id": "1"}], denied)
    scope = [{"object_id": "1", "properties": {"create" if create else "delete"}}]
    check_patch(before, after, [op], [{"shape_id": "1"}], scope)


def test_receipt_cannot_certify_deleting_wrong_object():
    before, after = page(shape(), shape("2")), page(shape())
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        check_patch(before, after, [{"op": "shape.delete", "target": "s1"}],
                    [{"shape_id": "2", "deleted_ids": ["2"]}])
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        check_patch(before, after, [{"op": "bitmap.convert_mode", "target": "1", "mode": "rgb"}],
                    [{"shape_id": "1", "deleted_ids": ["2"], "bitmap_after": {}}])


@pytest.mark.parametrize("relation", ["nested", "ancestor", "connector"])
def test_explicit_scope_filters_derived_changes_last(relation):
    before = page(shape(), shape("2"))
    if relation == "connector":
        before["shapes"][1]["connection"] = {"source_id": "1", "target_id": "3"}
    else:
        before["shapes"][1 if relation == "nested" else 0]["parent_path"] = ["1" if relation == "nested" else "2"]
    after = deepcopy(before)
    for item in after["shapes"]:
        item["bounds"]["x"] = 3
    ops, rows = [dict(op="shape.move", target="1", x=3, y=0)], [dict(shape_id="1")]
    scope = [{"object_id": key, "properties": ["bounds"]} for key in ("1", "2")]
    check_patch(before, after, ops, rows, scope)
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        check_patch(before, after, ops, rows, scope[:1])


def test_rotation_is_absolute_and_modular():
    turn = dict(op="shape.rotate", angle_degrees=90)
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        verify(shape(rotation_degrees=0), shape(rotation_degrees=0), turn)
    verify(shape(rotation_degrees=30), shape(rotation_degrees=90), turn)
    verify(shape(rotation_degrees=350), shape(rotation_degrees=90), turn, turn)
    for target, actual in [(360, 359.999), (0, 359.999), (-90, 270)]:
        verify(shape(rotation_degrees=30), shape(rotation_degrees=actual), dict(turn, angle_degrees=target))


def test_consecutive_rotations_transform_the_curve_by_the_actual_deltas():
    turns = [dict(op="shape.rotate", angle_degrees=angle) for angle in (30, 90)]
    before = shape(rotation_degrees=0, curve=[path((0, 0), (10, 20))])
    after = shape(rotation_degrees=90, curve=[path((-5, 15), (15, 5))])
    verify(before, after, *turns)
    for angle in (120, 30):
        with pytest.raises(RuntimeError, match="READBACK_FAILED: requested rotation"):
            verify(before, dict(after, rotation_degrees=angle), *turns)
    with pytest.raises(RuntimeError, match="READBACK_FAILED: final curve"):
        verify(before, dict(after, curve=before["curve"]), *turns)


def test_apply_rotation_and_check_patch_agree_on_absolute_targets_and_detect_no_op():
    doc = native.Document()
    obj = native.Shape(1, 1, 0, 0, 10, 20)
    doc.ActivePage.Shapes.values.append(obj)
    turns = [dict(op="shape.rotate", shape_id="1", angle_degrees=angle) for angle in (30, 90)]
    before = sessions.semantic_document(doc)["pages"][0]
    obj.Rotate = lambda delta: None
    rows = operations.apply_operations_raw(doc, turns[1:])
    with pytest.raises(RuntimeError, match="READBACK_FAILED: requested rotation"):
        check_patch(before, sessions.semantic_document(doc)["pages"][0], turns[1:], rows)

    deltas = []

    def rotate(delta):
        deltas.append(delta)
        obj.RotationAngle += delta

    obj.Rotate = rotate
    rows = operations.apply_operations_raw(doc, turns)
    assert deltas == [30, 60] and obj.RotationAngle == 90
    check_patch(before, sessions.semantic_document(doc)["pages"][0], turns, rows)


def test_last_geometry_per_axis_and_repeated_equal_operations():
    move = dict(op="shape.move", x=1, y=3)
    ops = [move, dict(op="shape.set_bounds", bounds={**BOX_MM, "x": 5}), move,
           dict(op="shape.resize", width=4, height=5), dict(op="shape.resize", width=6, height=7),
           dict(op="shape.align", horizontal="right"), dict(op="shape.align", horizontal="center")]
    after = shape(bounds=dict(x=47, y=3, width=6, height=7))
    verify(shape(), after, *ops)
    for key in BOX_MM:
        wrong = deepcopy(after)
        wrong["bounds"][key] += 1
        with pytest.raises(RuntimeError, match="geometry"):
            verify(shape(), wrong, *ops)
    verify(shape(), shape(bounds={**BOX_MM, "x": 1, "y": 3}), {**move, "x": 5}, move)


def test_alignment_uses_reference_at_operation_time():
    before = page(shape(), shape("2", bounds={**BOX_MM, "x": 20}))
    after = deepcopy(before)
    after["shapes"][0]["bounds"]["x"] = 20
    after["shapes"][1]["bounds"]["x"] = 30
    check_patch(before, after, [dict(op="shape.align", reference="shape", reference_id="s2", horizontal="left"),
                               dict(op="shape.move", x=30, y=0)], [{"shape_id": "1"}, {"shape_id": "2"}])


def test_flip_verifies_actual_reflected_geometry_and_parity():
    before = shape(curve=[path((0, 0), (2, 20), (10, 0))])
    op = dict(op="shape.flip", axis="horizontal")
    verify(before, shape(curve=[path((10, 0), (8, 20), (0, 0))]), op)
    verify(before, before, op, op)
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        verify(before, before, op)


def test_set_paths_verifies_closure_nodes_and_controls():
    request = {"start": [0, 0], "closed": True,
               "segments": [dict(kind="cubic", end=[5, 6], c1=[0, 2], c2=[4, 6])]}
    op = dict(op="curve.set_paths", paths=[request])
    before = shape(curve=[])
    p = path((0, 0), (5, 6), closed=True)
    p["segments"][0] = cubic((0, 2), (4, 6))
    verify(before, shape(curve=[p]), op)
    for bad in [[], [p, p], [{**p, "closed": False}], [{**p, "nodes": [(1, 0), (5, 6)]}],
                [{**p, "segments": [cubic((0, 2), (3, 6)), {"type": 0}]}]]:
        with pytest.raises(RuntimeError, match="READBACK_FAILED"):
            verify(before, shape(curve=bad), op)


def rgb(*channels):
    return dict(Type=5, RGBRed=channels[0], RGBGreen=channels[1], RGBBlue=channels[2])


def test_final_paint_model_channels_and_removal():
    before = shape(fill={"type": 1, "color": rgb(1, 2, 3)})
    red = dict(op="fill.set_rgb", value=[255, 0, 0])
    black = dict(op="fill.set_cmyk", value=[0, 0, 0, 100])
    remove = dict(op="fill.remove")
    for op in (red, black, remove):
        with pytest.raises(RuntimeError, match="READBACK_FAILED"):
            verify(before, before, op)
    verify(before, shape(fill={"type": 0}), red, black, remove)
    verify(before, shape(fill={"type": 1, "color": rgb(255, 0, 0)}), remove, red)
    color = dict(Type=2, CMYKCyan=0, CMYKMagenta=0, CMYKYellow=0, CMYKBlack=100)
    verify(before, shape(fill={"type": 1, "color": color}), red, black)
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        verify(before, shape(fill={"type": 1, "color": {**color, "Type": 5}}), black)


def test_text_outline_and_transparency_keep_only_last_write():
    before = shape(text="x", outline={"type": 0}, transparency={"type": 0})
    after = shape(text="z", outline={"type": 1, "width_mm": 2, "color": rgb(4, 5, 6)},
                  transparency={"type": 1, "percent": 55, "blend_mode": "multiply"})
    ops = [dict(op="text.set_content", value=value) for value in ("y", "z")]
    ops += [dict(op="outline.set", width_mm=i, rgb=[4, 5, 6]) for i in (1, 2)]
    ops += [dict(op="transparency.remove"), dict(op="transparency.set_uniform", percent=55, blend_mode="multiply")]
    verify(before, after, *ops)
    for key in ("text", "outline", "transparency"):
        with pytest.raises(RuntimeError, match="READBACK_FAILED"):
            verify(before, {**after, key: before[key]}, *ops)
    verify(before, {**after, "transparency": {"type": 0}}, *ops, dict(op="transparency.remove"))


@pytest.mark.parametrize("key", ["dpi_x", "dpi_y", "source_frame", "crop_curve"])
def test_mode_only_bitmap_receipt_cannot_hide_stationary_fields(key):
    before = shape(bitmap={key: 20})
    op = dict(op="bitmap.convert_mode", target="1", mode="rgb")
    row = dict(shape_id="1", bitmap_after={key: 10})
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        check_patch(page(before), page(before), [op], [row])
    check_patch(page(before), page(before), [op, dict(op="shape.move", x=0, y=0)], [row, {"shape_id": "1"}])


def flow_shape(sid, chain, story, visible, start):
    index = chain.index(sid)
    runs = [{"Start": 0, "Length": len(story.encode("utf-16-le")) // 2, "Text": story}] if story else []
    return shape(sid, text=story, text_runs=runs, text_flow={
        "chain_shape_ids": chain, "frame_index": index+1, "is_first": index == 0,
        "is_last": index == len(chain)-1, "previous_shape_id": chain[index-1] if index else None,
        "next_shape_id": chain[index+1] if index+1 < len(chain) else None,
        "frame_text": visible, "frame_interval_utf16": {
            "start": start, "count": len(visible.encode("utf-16-le")) // 2}})


@pytest.mark.parametrize("key,value", [
    ("is_first", True), ("is_last", False), ("previous_shape_id", None), ("next_shape_id", "1"),
    ("chain_shape_ids", ["2", "1"]), ("frame_interval_utf16", {"start": 2, "count": 2}),
    ("frame_text", "Z"), ("frame_index", 1)])
def test_linked_chain_readback_includes_order_and_utf16_allocation(key, value):
    story = "A\U0001f680B"
    before = page(flow_shape("1", ["1"], story, story, 0), flow_shape("2", ["2"], "", "", 0))
    after = page(flow_shape("1", ["1", "2"], story, story[:2], 0),
                 flow_shape("2", ["1", "2"], story, "B", 3))
    op = dict(op="text.link_frames", target="1", target_shape_id="2")
    row = dict(shape_id="1", target_shape_id="2", flow_participant_ids=["1", "2"])
    check_patch(before, after, [op], [row])
    after["shapes"][1]["text_flow"][key] = value
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        check_patch(before, after, [op], [row])


def test_unlink_rechecks_retained_and_detached_chains():
    before = page(flow_shape("1", ["1", "2"], "AB", "A", 0), flow_shape("2", ["1", "2"], "AB", "B", 1))
    after = page(flow_shape("3", ["3"], "A", "A", 0), flow_shape("2", ["2"], "B", "B", 0))
    after["shapes"][0]["name"] = "s1"
    op = dict(op="text.unlink_frame", target="1")
    row = dict(shape_id="3", replaced_source_id="1", deleted_ids=["1"], created_ids=["3"],
               flow_participant_ids=["3", "2"], remaining_chain_shape_ids=["2"],
               detached_interval_utf16={"start": 0, "count": 1})
    check_patch(before, after, [op], [row])
    after["shapes"][0]["text_flow"]["next_shape_id"] = "2"
    with pytest.raises(RuntimeError, match="adjacency"):
        check_patch(before, after, [op], [row])


def gradient():
    stops = [{"position": pos, "rgb": [r, 0, 0]} for pos, r in ((0, 0), (40, 80), (100, 255))]
    return dict(op="fill.set_gradient", stops=stops, kind="linear", angle_degrees=30, center_x=0, center_y=0)


@pytest.mark.parametrize("bad", ["model", "position", "channel", "midpoint", "angle_degrees", "type"])
def test_gradient_checks_every_stop_and_final_snapshot(bad):
    op = gradient()
    native = [NS(Position=s["position"], Color=NS(**rgb(*s["rgb"])), MidPoint=50) for s in op["stops"]]
    fountain = NS(Type=1, Angle=30, Colors=NS(Count=3, Item=lambda i: native[i-1], Add=lambda *a: None))
    obj = NS(Fill=NS(ApplyFountainFill=lambda *a: fountain))
    app = NS(CreateRGBColor=lambda *v: NS(**rgb(*v)))
    appearance.apply_gradient(obj, op, app)
    fill = {"type": 2}
    before = shape(fill={"type": 0})
    actual = appearance.read_gradient(fountain)
    after = shape(fill=fill, fill_details={"gradient": actual})
    verify(before, after, {"op": "fill.remove"}, op)
    if bad == "model":
        native[1].Color.Type = 2
        native[1].Color.CMYKCyan = native[1].Color.CMYKMagenta = 0
        native[1].Color.CMYKYellow = native[1].Color.CMYKBlack = 0
    elif bad == "position":
        native[1].Position = 41
    elif bad == "channel":
        native[1].Color.RGBRed += 1
    elif bad == "midpoint":
        native[1].MidPoint = 49
    elif bad == "angle_degrees":
        fountain.Angle = 31
    else:
        fountain.Type = 2
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        appearance.apply_gradient(obj, op, app)
    after["fill_details"]["gradient"] = appearance.read_gradient(fountain)
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        verify(before, after, op)


def test_copy_fill_preflight_checks_source_effects():
    target = NS(Locked=False, Type=1, Layer=NS(Editable=True), Effects=NS(Count=0), StaticID=1)
    source = NS(Type=1, Effects=NS(Count=1), StaticID=2)
    with pytest.raises(ValueError, match="effects"):
        advanced_fills.preflight_fill(target, {"op": "fill.copy"}, None, source)


def test_effect_blend_order_is_directional():
    op = dict(op="effect.create_blend", steps=3)
    blend = dict(start_shape_id="1", end_shape_id="2", Steps=3)
    actual = [{"native_type": 0, "blend": blend}]
    effects.verify_effect(actual, op, participants=["1", "2"])
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        effects.verify_effect(actual, op, participants=["2", "1"])


def test_lens_custom_map_is_directional():
    op = dict(op="effect.create_lens", mode="custom_color_map", color_rgb=[1, 2, 3], second_color_rgb=[4, 5, 6])
    lens = dict(Type=10, Frozen=False, FromColor=rgb(1, 2, 3), ToColor=rgb(4, 5, 6))
    actual = [{"native_type": 9, "lens": lens}]
    effects.verify_effect(actual, op)
    lens["FromColor"], lens["ToColor"] = lens["ToColor"], lens["FromColor"]
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        effects.verify_effect(actual, op)


@pytest.mark.parametrize("key", ["BaseColor", "ShadingColor"])
def test_extrude_reads_native_colors(key):
    op = dict(op="effect.create_extrude", kind="small_back", depth=20, shading="color",
              vanishing_point_x=1, vanishing_point_y=2, color_rgb=[1, 2, 3], shading_color_rgb=[4, 5, 6])
    colors = dict(BaseColor=rgb(1, 2, 3), ShadingColor=rgb(4, 5, 6))
    actual = [{"native_type": 1, "extrude": dict(Type=0, Depth=20, Shading=2, colors=colors,
                                                vanishing_point={"position_mm": [1, 2]})}]
    effects.verify_effect(actual, op)
    colors[key]["RGBRed"] += 1
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        effects.verify_effect(actual, op)


@pytest.mark.parametrize("field", ["Next", "Previous", "FramesInLink"])
def test_v21_linked_text_rejected_for_symbol_definition(field):
    text = NS(Frame=NS(Next=None, Previous=None), FramesInLink=1, Type=1)
    src = NS(StaticID=1, Type=6, Text=text)
    symbols.preflight_define_symbol(src, {"definition_name": "mark"})
    if field == "FramesInLink":
        text.FramesInLink = 2
    else:
        setattr(text.Frame, field, NS())
    with pytest.raises(ValueError, match="linked text frames"):
        symbols.preflight_define_symbol(src, {"definition_name": "mark"})


@pytest.mark.parametrize("bad", ["10.00 km", "10.00 m", "10.0 mm", "10.000 mm", "10.00 mm!", "10.00", "10.00 mm 5"])
def test_dimension_label_requires_full_value_and_units(bad):
    state = {"kind": "linear", "measured": {"length_mm": 10},
             "style": dict(dynamicText="1", textStyle="0", units="3", showUnits="1", precision="2", prefix="", suffix="")}
    dimensions.verify_dimension_number(state, "10.00 mm", lambda n, unit: n)
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        dimensions.verify_dimension_number(state, bad, lambda n, unit: n)


def test_texture_disambiguates_type_and_index():
    values = [dict(name="ink", type=0, number=1), dict(name="ink", type=1, rgb=(0, 0, 0)),
              dict(name="ink", type=0, number=3)]
    actual = dict(library_name="native", texture_name="example", parameters=values, tile_width_mm=5,
                  tile_height_mm=5, transform_with_shape=True)
    op = dict(library_name="native", texture_name="example",
              parameters=[dict(name="ink", index=1, number=1), dict(name="ink", rgb=[0, 0, 0])])
    special_fills._verify_texture(actual, op)
    op["parameters"][0].pop("index")
    with pytest.raises(RuntimeError, match="ambiguous"):
        special_fills._verify_texture(actual, op)


def test_edit_receipt_cannot_introduce_a_new_object():
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        check_patch(page(), page(shape()), [dict(op="shape.move", x=0, y=0)], [dict(shape_id="1")])
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        check_patch(page(shape()), page(shape()), [dict(op="shape.create_rectangle", bounds=BOX_MM)],
                    [dict(shape_id="1")])


def test_detachment_cannot_choose_its_own_valid_but_wrong_allocation():
    before = page(flow_shape("1", ["1", "2"], "ABC", "A", 0), flow_shape("2", ["1", "2"], "ABC", "BC", 1))
    after = page(flow_shape("3", ["3"], "AB", "AB", 0), flow_shape("2", ["2"], "C", "C", 0))
    after["shapes"][0]["name"] = "s1"
    row = dict(shape_id="3", replaced_source_id="1", deleted_ids=["1"], created_ids=["3"],
               flow_participant_ids=["3", "2"], remaining_chain_shape_ids=["2"],
               detached_interval_utf16={"start": 0, "count": 2})
    with pytest.raises(RuntimeError, match="original frame allocation"):
        check_patch(before, after, [dict(op="text.unlink_frame", target="1")], [row])


def test_reflow_cannot_rewire_existing_frame_links():
    before = page(flow_shape("1", ["1", "2"], "AB", "A", 0), flow_shape("2", ["1", "2"], "AB", "B", 1))
    after = deepcopy(before)
    after["shapes"][0]["bounds"]["width"] = 20
    op = dict(op="shape.resize", target="1", width=20, height=20)
    check_patch(before, after, [op], [dict(shape_id="1")])
    after["shapes"][1]["text_flow"]["previous_shape_id"] = None
    with pytest.raises(RuntimeError, match="adjacency"):
        check_patch(before, after, [op], [dict(shape_id="1")])


def test_repeated_moves_preserve_cubic_control_ownership():
    first = path((0, 0), (10, 20))
    first["segments"][0] = cubic((1, 2), (8, 19))
    last = path((1, 3), (11, 23))
    last["segments"][0] = cubic((2, 5), (9, 22))
    before, after = shape(curve=[first]), shape(bounds={**BOX_MM, "x": 1, "y": 3}, curve=[last])
    moves = [dict(op="shape.move", x=x, y=3) for x in (5, 1)]
    verify(before, after, *moves)
    last["segments"][0] = first["segments"][0]
    with pytest.raises(RuntimeError, match="final curve"):
        verify(before, after, *moves)


def test_symmetric_flip_and_explicit_native_flags():
    op = dict(op="shape.flip", axis="horizontal")
    symmetric = shape(curve=[path((0, 0), (10, 0), (10, 20), (0, 20), closed=True)])
    verify(symmetric, symmetric, op)
    verify(shape(flipped_horizontal=False), shape(flipped_horizontal=True), op)
    with pytest.raises(RuntimeError, match="flip state"):
        verify(shape(flipped_horizontal=False), shape(flipped_horizontal=False), op)
    with pytest.raises(RuntimeError, match="recorded flip"):
        check_patch(page(shape()), page(shape()), [op], [dict(shape_id="1", flip_axis="vertical")])


def test_skew_must_change_the_geometry():
    op = dict(op="shape.skew", angle_x=45, angle_y=0)
    before = shape(curve=[path((0, 0), (10, 20))])
    verify(before, shape(bounds={**BOX_MM, "x": -10, "width": 30}, curve=[path((-10, 0), (20, 20))]), op)
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        verify(before, before, op)


def test_native_transparency_fractions_use_requested_percentage():
    op = dict(op="transparency.set_uniform", percent=40, blend_mode="multiply")
    before = shape(native_styles={})
    after = shape(native_styles={"transparency": {"startTransparency": "0.4", "mode": "9"}})
    verify(before, after, op)
    after["native_styles"]["transparency"]["mode"] = "0"
    with pytest.raises(RuntimeError, match="blend"):
        verify(before, after, op)


@pytest.mark.parametrize("label,unit", [("mm", 3), ("cm", 15), ("m", 17), ("km", 19),
                                         ("in", 1), ("ft", 10), ("pt", 6)])
def test_decimal_units_prefix_and_suffix_are_bound(label, unit):
    state = dict(kind="linear", measured=dict(length_mm=10),
                 style=dict(dynamicText=1, textStyle=0, units=unit, showUnits=1, precision=2, prefix="L=", suffix="!"))
    dimensions.verify_dimension_number(state, f"L=10,00 {label}!", lambda n, u: n)
    with pytest.raises(RuntimeError, match="units"):
        dimensions.verify_dimension_number(state, "L=10,00 mi!", lambda n, u: n)


def test_angular_dimension_label_requires_degree_symbol():
    state = dict(kind="angular", measured=dict(degrees=90),
                 style=dict(dynamicText=1, angularUnits=1, showUnits=1, precision=0))
    dimensions.verify_dimension_number(state, "90°", None)
    with pytest.raises(RuntimeError, match="units"):
        dimensions.verify_dimension_number(state, "90 rad", None)


def test_staging_verification_rejects_corrupt_member(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    synthetic_cdr(src)
    original = src.read_bytes()
    write = zipfile.ZipFile.writestr

    def corrupt(archive, info, data):
        return write(archive, info, b"damaged" if info.filename == "unrelated" else data)

    monkeypatch.setattr(zipfile.ZipFile, "writestr", corrupt)
    with pytest.raises(ValueError, match="Unrelated CDR member"):
        cdr_mesh_edit.rewrite_single_mesh_cdr(src, dst, (MESH / "node-alpha.bin").read_bytes())
    assert list(tmp_path.iterdir()) == [src] and src.read_bytes() == original


def test_opaque_curve_digest_cannot_certify_set_paths():
    op = dict(op="curve.set_paths", paths=[dict(start=[0, 0], segments=[dict(kind="line", end=[1, 1])])])
    old = shape(curve={"format": "corel_curve_elements_mm_v1", "elements": 2, "sha256": "a"*64})
    new = deepcopy(old)
    new["curve"]["sha256"] = "b"*64
    with pytest.raises(RuntimeError, match="detailed subpaths"):
        verify(old, new, op)


def test_set_paths_proves_compact_session_snapshots_with_native_subpaths(monkeypatch):
    doc = native.Document()
    obj = native.Shape(1, 3, 0, 0, 10, 20)
    doc.ActivePage.Shapes.values.append(obj)
    sub = NS(Closed=False, Nodes=NS(Count=2), Segments=NS(Count=1))

    def line(end_x):
        top = doc.ActivePage.SizeHeight
        records = [NS(PositionX=x, PositionY=y, ElementType=i, NodeType=0, Flags=132)
                   for i, (x, y) in enumerate([(0, top), (end_x, top - 20)])]
        return NS(Nodes=sub.Nodes, Segments=sub.Segments, SubPaths=NS(Count=1, Item=lambda i: sub),
                  GetCurveInfo=lambda: records, CopyAssign=lambda source: setattr(obj, "Curve", source))

    obj.Curve = line(5)
    monkeypatch.setattr(operations, "_native_curve", lambda doc, geo, paths: line(10))
    op = dict(op="curve.set_paths", shape_id="1", paths=[
        dict(start=[0, 0], segments=[dict(kind="line", end=[10, 20])])])
    before = sessions.semantic_document(doc)["pages"][0]
    rows = operations.apply_operations_raw(doc, [op])
    after = sessions.semantic_document(doc)["pages"][0]
    assert before["shapes"][0]["curve"]["sha256"] != after["shapes"][0]["curve"]["sha256"]
    assert rows[0]["curve_after"] == [path((0, 0), (10, 20))]
    check_patch(before, after, [op], rows)
    repeated = operations.apply_operations_raw(doc, [op])
    unchanged = sessions.semantic_document(doc)["pages"][0]
    assert unchanged == after
    check_patch(after, unchanged, [op], repeated)
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        check_patch(before, after, [op], [dict(shape_id="1")])
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        check_patch(before, before, [op], rows)
    obj.Curve = line(7)
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        check_patch(before, sessions.semantic_document(doc)["pages"][0], [op], rows)


def test_set_paths_uses_only_the_last_proof_and_never_overrides_detailed_geometry():
    op = dict(op="curve.set_paths", shape_id="1", paths=[
        dict(start=[0, 0], segments=[dict(kind="line", end=[10, 20])])])
    before, after = page(shape(curve={"sha256": "a"*64})), page(shape(curve={"sha256": "b"*64}))
    proof = dict(shape_id="1", curve_after=[path((0, 0), (10, 20))])
    wrong = dict(shape_id="1", curve_after=[path((0, 0), (5, 20))])
    check_patch(before, after, [op, op], [wrong, proof])
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        check_patch(before, before, [op], [proof])
    for last in (wrong, dict(shape_id="1")):
        with pytest.raises(RuntimeError, match="READBACK_FAILED"):
            check_patch(before, after, [op, op], [proof, last])
    with pytest.raises(RuntimeError, match="READBACK_FAILED"):
        check_patch(before, page(shape(curve=wrong["curve_after"])), [op], [proof])


def test_bitmap_movement_on_a_peer_does_not_authorize_receipt_drift():
    before = page(shape(bitmap={"dpi_y": 300}), shape("2"))
    ops = [dict(op="bitmap.convert_mode", target="1", mode="rgb"), dict(op="shape.move", target="2", x=0, y=0)]
    rows = [dict(shape_id="1", bitmap_after={"dpi_y": 100}), dict(shape_id="2")]
    with pytest.raises(RuntimeError, match="dpi_y"):
        check_patch(before, before, ops, rows)


def test_join_same_endpoint_rejected_even_if_two_edges_look_identical():
    p = path((0, 0), (1, 0), (0, 0))
    q = path((0, 0), (1, 0), closed=True)
    op = dict(op="curve.nodes_join", subpath_index=1, target_subpath_index=1, node_index=1, target_node_index=3)
    node_topology.verify_node_topology([p], [q], op)
    with pytest.raises(ValueError):
        node_topology.verify_node_topology([p], [q], {**op, "target_node_index": 1})
