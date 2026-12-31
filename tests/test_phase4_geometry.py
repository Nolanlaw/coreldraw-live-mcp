"""Offline compatibility of geometry dispatch, native readback and proof modules."""
import ast
from copy import deepcopy
from graphlib import TopologicalSorter
from importlib import import_module
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from core import (
    appearance, artistic_media, clone_verification, dimensions, effects, node_topology, special_fills,
    style_library_verification, style_object_verification, style_values, symbol_readback, symbols,
)


# Public entry points and private extension points must retain the implementation identity.
FAMILIES = {
    "node_topology": {
        "topology_models": "NodeDelete NodeBreak NodesJoin NodeChamfer NodeFillet SegmentAddNode "
                           "SubPathReverse SubPathSetClosed resolve_node resolve_segment resolve_subpath",
        "topology_guards": "preflight_node_topology",
        "topology_geometry": "node_topology_state _de_casteljau _verify_join _cyclic_equal",
        "topology_verify": "verify_node_topology",
        "topology_apply": "apply_node_topology add_node_on_segment delete_node join_endpoints reverse_subpath",
    },
    "dimensions": {
        "dimension_models": "CreateAngularDimension CreateLinearDimension DetachDimension requested_style",
        "dimension_readback": "preflight_dimension read_dimension guard_dimension_freeze",
        "dimension_apply": "apply_dimension _apply_dimension",
        "dimension_proofs": "verify_dimension_detach verify_dimension_graph verify_dimension_number "
                            "verify_dimension_requested label_format_signature",
    },
    "symbols": {
        "symbol_models": "SymbolDefine SymbolCreateInstance SymbolDetach DefineSymbol CreateSymbolInstance DetachSymbol",
        "symbol_library": "read_symbol_state read_symbol_library _find_definition",
        "symbol_define": "apply_define_symbol preflight_define_symbol",
        "symbol_instances": "apply_symbol preflight_symbol apply_create_symbol_instance apply_detach_symbol",
    },
    "effects": {
        "effect_readback": "read_effects EFFECT_EDITS SHADOW_PROPERTIES",
        "effect_edit": "edit_effect selected_effect separate_shadow",
        "effect_proofs": "verify_effect verify_effect_edit verify_contour verify_lens_paint verify_baked_shape",
    },
    "appearance": {
        "style_values": "resolved_native_style read_text_overflow TEXT_RUN_FIELDS TEXT_ROUTING_FIELDS",
        "style_native": "text_paint_span read_native_styles read_control_range_paints update_text_font_summary",
        "style_runs": "read_text_runs _paragraph_fallback_style",
        "style_paint": "apply_gradient read_gradient verify_gradient apply_outline apply_text_style color_matches",
    },
    "special_fills": {
        "fill_models": "HatchFill HatchLine TextureFill PostScriptFill quantize_texture_rgb",
        "fill_readback": "read_special_fill _parameter_index _read_hatch _read_texture _read_postscript",
        "fill_apply": "apply_special_fill preflight_special_fill",
        "fill_proofs": "verify_special_fill _verify_hatch _verify_texture _verify_postscript",
    },
}


@pytest.mark.parametrize("name", FAMILIES)
def test_facade_reexports_leaf_objects(name):
    facade = import_module(f"core.{name}")
    for part, symbols_in_part in FAMILIES[name].items():
        leaf = import_module(f"core.{part}")
        for symbol in symbols_in_part.split():
            assert getattr(facade, symbol) is getattr(leaf, symbol), (name, part, symbol)


@pytest.mark.parametrize("facade,attribute,consumers", [
    (node_topology, "_de_casteljau", "topology_geometry topology_nodes"),
    (node_topology, "_verify_join", "topology_geometry topology_paths"),
    (node_topology, "verify_node_topology", "topology_verify topology_apply"),
    (dimensions, "requested_style", "dimension_models dimension_apply dimension_readback dimension_proofs"),
    (symbols, "read_symbol_library", "symbol_library"),
    (symbols, "_find_definition", "symbol_library symbol_define symbol_instances"),
    (effects, "read_effects", "effect_readback effect_edit"),
    (appearance, "resolved_native_style", "style_values style_native style_runs"),
    (special_fills, "_parameter_index", "fill_readback fill_apply fill_proofs"),
])
def test_facade_patch_and_restore_reach_import_sites(monkeypatch, facade, attribute, consumers):
    original = getattr(facade, attribute)
    modules = [facade, *(import_module(f"core.{name}") for name in consumers.split())]
    replacement = Mock()
    with monkeypatch.context() as patch:
        patch.setattr(facade, attribute, replacement)
        for module in modules:
            assert getattr(module, attribute) is replacement
    for module in modules:
        assert getattr(module, attribute) is original


def test_monkeypatched_style_resolver_is_used_by_native_clone_readback(monkeypatch):
    style = NS(GetOverridePropertyNames=lambda: [], GetPropertyAsString=lambda key: "{}",
               GetProperty=lambda key: key)
    monkeypatch.setattr(appearance, "resolved_native_style", lambda key: {"effective": key})
    assert appearance.read_native_styles(NS(Style=style, Type=3), native_clone=True) == {
        "fill": {"effective": "fill"}, "outline": {"effective": "outline"},
    }
    assert style_values.read_text_overflow(NS(Text=NS(Type=1, Overflow=-1))) is True


def test_symbol_content_hook_resolves_actual_root_in_edited_page(monkeypatch):
    root = NS(StaticID=12)
    doc = NS(ActivePage=NS(Shapes=[NS(StaticID=3), root]))
    proof = {"page_shapes": [{"shape_id": "12"}]}
    read = Mock(return_value=proof)
    monkeypatch.setattr(symbol_readback, "read_symbol_content", read)
    receipt = {"content_root_ids": ["12"]}
    symbol_readback.complete_content_proofs(doc, [{"op": "symbol.define"}], [receipt], style_names={"ink"})
    read.assert_called_once_with(doc, [root], page_proof=True, style_names={"ink"})
    assert receipt["symbol_after"] is proof


def test_style_rename_captures_only_references_and_preserves_unrelated_paint(monkeypatch):
    styles = style_object_verification
    definition = {"name": "ink", "based_on": None, "category": "fill", "properties": {"type": "1"}}
    sheet = {"styles": [definition], "style_sets": [], "object_defaults": [], "color_styles": []}
    shapes = [{"shape_id": str(i), "native_type": 3, "fill": {"type": 1}, "style_links": [{"name": name}]}
              for i, name in enumerate(("other", "ink"))]
    before = {"style_sheet": sheet, "pages": [{"shapes": shapes}]}
    op = {"op": "style.rename", "name": "ink", "new_name": "outline ink"}
    doc = object()
    capture = Mock(return_value={"1": {"effective": {"fill": {"type": "1"}}}})
    monkeypatch.setattr(styles, "prepare_named_style", Mock())
    monkeypatch.setattr(styles, "capture_style_objects", capture)
    plan = styles.prepare_style_change(doc, before, op)
    capture.assert_called_once_with(doc, {"1"})
    assert plan["affected_ids"] == ["1"] and plan["objects"] == capture.return_value
    after = deepcopy(sheet)
    after["styles"][0]["name"] = op["new_name"]
    verify = style_library_verification.verify_style_library
    assert verify(sheet, after, op)["style_library_verified"]
    after["styles"][0]["properties"]["type"] = "0"
    with pytest.raises(RuntimeError, match="STYLE_LIBRARY_FAILED"):
        verify(sheet, after, op)


def test_calligraphic_group_and_control_must_agree_on_parameters():
    fixture = Path(__file__).parent / "fixtures/artistic-media/native-calligraphic.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    receipt = data["receipt"]
    shapes = {row["shape_id"]: row for row in data["after"]["shapes"]}
    op = artistic_media.CreateCalligraphicStroke(
        paths=data["paths"], name="stroke-1", width_mm=8, angle_degrees=45, rgb=[40, 110, 190],
    ).model_dump()
    artistic_media.verify_calligraphic(shapes, op, receipt)
    shapes[receipt["control_id"]]["artistic_media"]["parameters"]["width_mm"] += 1
    with pytest.raises(RuntimeError, match="group/control parameters disagree"):
        artistic_media.verify_calligraphic(shapes, op, receipt)


def test_clone_fill_permission_binds_the_child_to_its_master():
    shapes = {
        "master": {"clone": {"child_ids": ["child"]}, "fill": "blue"},
        "child": {"clone": {"parent_id": "master", "links": {"FillLinked": True}}, "fill": "blue"},
    }
    final = deepcopy(shapes)
    final["master"]["fill"] = final["child"]["fill"] = "red"
    proof = {"child_id": "child", "parent_id": "master", "at_source": {"fill": "red"}, "source_native_styles": {}}
    ops = [{"op": "fill.set_rgb"}]
    receipts = [{"shape_id": "master", "clone_proofs": [proof]}]
    verify = clone_verification.clone_patch_permissions
    assert verify(shapes, final, ops, receipts) == {"child": {"fill", "fill_details"}}
    final["child"]["fill"] = proof["at_source"]["fill"] = "green"
    with pytest.raises(RuntimeError, match="linked fill differs from master"):
        verify(shapes, final, ops, receipts)


def _imports(name):
    path = Path(__file__).resolve().parents[1] / "server/core" / f"{name}.py"
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, None
        elif isinstance(node, ast.ImportFrom):
            module = ("core." if node.level else "") + (node.module or "")
            for alias in node.names:
                if module in ("core", "core."):
                    yield f"core.{alias.name}", None
                else:
                    yield module, alias.name


def test_geometry_imports_are_acyclic_including_local_imports():
    names = set(FAMILIES).union(*FAMILIES.values(), {
        "topology_nodes", "topology_paths", "symbol_readback", "symbol_verification",
        "artistic_media", "clone_verification", "style_library_verification", "style_object_verification",
    })
    graph = {}
    for name in names:
        dependencies = {module for module, _ in _imports(name)}
        assert not any(module.startswith("tools.") for module in dependencies), name
        graph[name] = {module.removeprefix("core.") for module in dependencies} & names
    assert set(TopologicalSorter(graph).static_order()) == names


@pytest.mark.parametrize("part,old,new,attribute,uses", [
    ("style_native", "core.text_flow", "core.flow_interval", "detached_interval_utf16", 1),
    ("dimension_apply", "tools.text", "core.text_edits", "_set_text_font", 1),
    ("dimension_apply", "tools.text", "core.text_edits", "_set_text_size", 1),
    ("dimension_proofs", "core.verification", "core.verify.delta", "differences", 2),
    ("effect_edit", "core.operations", "core.ops.index", "_color", 1),
    ("symbol_readback", "core.operations", "core.ops.snapshot", "inspect_document_raw", 1),
    ("symbol_readback", "core.operations", "core.ops.index", "ShapeIndex", 1),
    ("symbol_verification", "core.verification", "core.verify.delta", "differences", 1),
])
def test_dependency_redirects(part, old, new, attribute, uses):
    imports = list(_imports(part))
    assert imports.count((new, attribute)) == uses
    assert all(origin != old for origin, _ in imports)
