"""Dispatcher coverage, compatibility seams and one-use compiled plans."""
import ast
from pathlib import Path
from unittest.mock import Mock

import pytest

import test_coreldraw_phase1_tx_protocol as tx
from test_coreldraw_phase1_tx_protocol import bridge
from core import constants, contracts, operations
from core.batch_compiler import compile_batch


def test_one_handler_per_declared_tag():
    from core.ops import execute
    schema = contracts.BATCH.json_schema()
    tags = []
    for branch in schema["items"]["oneOf"]:
        tag = schema["$defs"][branch["$ref"].split("/")[-1]]["properties"]["op"]
        tags.extend(tag["enum"] if "enum" in tag else [tag["const"]])
    assert len(tags) == len(set(tags)) == 147
    assert list(execute.HANDLERS) == tags
    assert all(callable(handler) for handler in execute.HANDLERS.values())
    # A duplicate literal key disappears by the time the dict can be inspected.
    tree = ast.parse(Path(execute.__file__).read_text(encoding="utf-8"))
    registry = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == "HANDLERS" for t in node.targets))
    assert [ast.literal_eval(key) for key in registry.keys] == tags


def test_single_compilation_and_consumption(bridge, monkeypatch):
    validate = Mock(wraps=contracts.validate_batch)
    prepare = Mock(wraps=operations.prepare_operations)
    monkeypatch.setattr(contracts, "validate_batch", validate)
    monkeypatch.setattr(operations, "prepare_operations", prepare)
    doc = bridge.doc
    index = operations.ShapeIndex(doc.ActivePage)
    batch = compile_batch([dict(tx.MOVE, x=i) for i in range(250)])
    operations.prepare_operations(doc, batch.operations, index=index, compiled=batch)
    args = dict(index=index, compiled=batch, prepared=True)
    rows = operations.apply_operations_raw(doc, batch.operations, **args)
    assert [row["index"] for row in rows] == list(range(250))
    assert doc.ActivePage.Shapes(1).PositionX == 249
    with pytest.raises(ValueError, match="preflight"):
        operations.apply_operations_raw(doc, batch.operations, **args)
    validate.assert_called_once()
    prepare.assert_called_once()


def test_repeated_placements_share_native_preflight_but_issue_every_setter(bridge, monkeypatch):
    from core.ops import guards

    doc = bridge.doc
    box = doc.ActivePage.Shapes(1)
    clone_read = Mock(wraps=guards.read_clone_state)
    position = Mock(wraps=box.SetPosition)
    monkeypatch.setattr(guards, "read_clone_state", clone_read)
    monkeypatch.setattr(box, "SetPosition", position)
    batch = compile_batch([dict(tx.MOVE, x=i) for i in range(250)])
    index = operations.ShapeIndex(doc.ActivePage)
    operations.prepare_operations(doc, batch.operations, index=index, compiled=batch)
    clone_read.assert_called_once_with(box)
    operations.apply_operations_raw(doc, batch.operations, index=index, compiled=batch, prepared=True)
    assert [call.args[0] for call in position.call_args_list] == list(range(250))


def test_facade_patch_reaches_child_bindings(monkeypatch):
    from tools import export, export_io, shapes, shape_transform, smart_layout, layout_context
    for facade, module, name in [
        (export, export_io, "get_connection"), (shapes, shape_transform, "_find_shape"),
        (smart_layout, layout_context, "get_connection"),
    ]:
        original = getattr(facade, name)
        with monkeypatch.context() as patch:
            sentinel = object()
            patch.setattr(facade, name, sentinel)
            assert getattr(module, name) is sentinel
        assert getattr(module, name) is original


@pytest.mark.parametrize("name,owners", [
    ("ShapeIndex", "index context prepare execute create edit raster effects structure"),
    ("_curve_readback_reference", "curve_native curves"),
    ("_native_curve", "curves create raster"),
    ("_set_text_font", "create edit"),
    ("inspect_document_raw", "snapshot context raster"),
    ("prepare_operations", "prepare execute"),
    ("read_dimension", "snapshot_fields"),
    ("read_native_styles", "snapshot_fields context edit"),
    ("read_transparency_resources", "snapshot_fields"),
    ("verify_dimension_number", "snapshot_fields"),
])
def test_operation_patch_and_restore_reach_every_owner(monkeypatch, name, owners):
    from core import ops

    modules = [getattr(ops, owner) for owner in owners.split()]
    original = getattr(operations, name)
    assert all(getattr(module, name) is original for module in modules)
    with monkeypatch.context() as patch:
        marker = object()
        patch.setattr(operations, name, marker)
        assert all(getattr(module, name) is marker for module in modules)
    assert all(getattr(module, name) is original for module in modules)


def test_source_is_the_shared_installed_constants_record(monkeypatch):
    from core.ops import guards, prepare

    assert operations.SOURCE is constants.SOURCE is guards.SOURCE is prepare.SOURCE
    monkeypatch.setitem(operations.SOURCE, "major", 123)
    assert guards.SOURCE["major"] == prepare.SOURCE["major"] == 123
