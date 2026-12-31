"""Bound proof / native identity regressions using the offline transaction bridge."""
import pytest

import test_coreldraw_phase1_tx_protocol as tx
from test_coreldraw_phase1_tx_protocol import bridge
from core import operations as ops
from core.batch_compiler import compile_batch
from core.object_query import ObjectQuery


def prepared(doc, items):
    batch = compile_batch(items)
    index = ops.ShapeIndex(doc.ActivePage)
    ops.prepare_operations(doc, batch.operations, index=index, compiled=batch)
    return index, batch


@pytest.mark.parametrize("change", ["id", "rename", "replace", "lock", "layer", "page"])
@pytest.mark.parametrize("after_first", [False, True])
def test_stale_proof_stops_before_next_setter(bridge, change, after_first):
    doc = bridge.doc
    page = doc.ActivePage
    box = page.Shapes(1)
    moves = []
    box.SetPosition = lambda x, y: moves.append((x, y))
    op = dict(op="shape.move", target="box", x=20, y=30) if change == "rename" else tx.MOVE
    idx, batch = prepared(doc, [op, dict(op, x=31)])

    def invalidate():
        if change == "id":
            box.StaticID = 99
        elif change == "rename":
            box.Name = "renamed"
        elif change == "lock":
            box.Locked = True
        elif change == "layer":
            box.Layer.Editable = False
        elif change == "replace":
            other = tx.native.Shape(1, 1, 1, 2, 30, 40)
            other.Name = "box"
            other.SetPosition = box.SetPosition
            page.Shapes.values[0] = other
        else:
            # Same ordinal and contents. Even the shape handle is the same.
            other = tx.native.Page(1)
            other.Shapes.values.append(box)
            doc.pages_list[0] = other

    def progress(row, total):
        if row["index"] == 0 and after_first:
            invalidate()

    if not after_first:
        invalidate()
    with pytest.raises((ValueError, RuntimeError), match="(?i)page|stale|locked|changed|identity"):
        ops.apply_operations_raw(doc, batch.operations, index=idx, compiled=batch,
                                 prepared=True, on_operation=progress)
    assert len(moves) == int(after_first)
    assert idx._prepared is None


def test_ui_switch_keeps_original_page(bridge):
    doc = bridge.doc
    doc.pages_list.append(tx.native.Page(2))
    result = ops.apply_operations_raw(doc, [tx.MOVE, dict(tx.MOVE, x=31)],
                                      lambda *_: setattr(doc, "ActivePage", doc.pages_list[1]))
    assert len(result) == 2
    assert doc.pages_list[0].Shapes(1).PositionX == 31
    assert doc.pages_list[1].Shapes.Count == 0


def test_duplicate_id_rejected_before_begin(bridge):
    page = bridge.doc.ActivePage
    second = tx.native.Shape(1, 1, 8, 9, 30, 40)
    second.Name = "other"
    moves = []
    second.SetPosition = page.Shapes(1).SetPosition = lambda *xy: moves.append(xy)
    page.Shapes.values.append(second)
    assert tx.live.query_objects(bridge.sid, ObjectQuery(name_equals="box")).success
    response = tx.submit(bridge)
    assert not response.success
    assert bridge.doc.begin_calls == 0 and not moves
    with pytest.raises(ValueError, match="Duplicate StaticID"):
        ops.prepare_operations(bridge.doc, [tx.MOVE])


def test_secondary_replacement_cannot_enter_a_boolean_setter(bridge):
    doc = bridge.doc
    second = tx.native.Shape(2, 1, 8, 9, 30, 40)
    doc.ActivePage.Shapes.values.append(second)
    idx, batch = prepared(doc, [dict(op="shape.boolean", source_id="1", target_id="2", mode="union")])
    setters = []
    doc.ActivePage.Shapes(1).Weld = lambda *args: setters.append(args)
    doc.ActivePage.Shapes.values[1] = tx.native.Shape(2, 1, 8, 9, 30, 40)
    with pytest.raises(RuntimeError):
        ops.apply_operations_raw(doc, batch.operations, index=idx, compiled=batch, prepared=True)
    assert setters == []


@pytest.mark.parametrize("field,value", [("StaticID", 99), ("Name", "renamed")])
def test_selector_changes_inside_begin_never_reach_setter(bridge, field, value):
    doc = bridge.doc
    box = doc.ActivePage.Shapes(1)
    begin = doc.BeginCommandGroup
    moves = []

    def change(*args):
        begin(*args)
        setattr(box, field, value)

    doc.BeginCommandGroup = change
    box.SetPosition = lambda *xy: moves.append(xy)
    item = tx.MOVE if field == "StaticID" else dict(op="shape.move", target="box", x=20, y=30)
    result = tx.submit(bridge, ops=[item])
    assert not result.success and doc.begin_calls == 1
    assert not moves and bridge.session.revision == 0
    assert bridge.journal.get("edit")["status"] != "committed"


def test_replacement_page_with_equal_content_blocks_commit(bridge):
    doc = bridge.doc
    first = doc.ActivePage
    doc.AddPages()
    doc.ActivePage = first
    assert tx.live.query_objects(bridge.sid, ObjectQuery(name_equals="box")).success
    box = first.Shapes(1)
    position = box.SetPosition
    moves = []

    def replace_page(x, y):
        moves.append((x, y))
        position(x, y)
        replacement = tx.native.Page(1)
        copy = tx.native.Shape(1, box.Type, x, y, box.SizeWidth, box.SizeHeight)
        copy.Name = box.Name
        copy.SetPosition = replace_page
        replacement.Shapes.values.append(copy)
        doc.ActivePage = doc.pages_list[0] = replacement

    box.SetPosition = replace_page
    result = tx.submit(bridge, ops=[tx.MOVE, tx.MOVE])
    assert not result.success and len(moves) == 1
    assert bridge.session.revision == 0 and bridge.journal.get("edit")["status"] != "committed"


def test_refresh_after_delete_cannot_rebind_a_swapped_name(bridge):
    doc = bridge.doc
    page = doc.ActivePage
    box = page.Shapes(1)
    other = tx.native.Shape(2, 1, 5, 8, 30, 40)
    other.Name = "other"
    doomed = tx.native.Shape(3, 1, 6, 7, 30, 40)
    page.Shapes.values.extend([other, doomed])
    moves = []
    box.SetPosition = other.SetPosition = lambda *xy: moves.append(xy)

    def delete():
        page.Shapes.values.remove(doomed)
        box.Name, other.Name = other.Name, box.Name

    doomed.Delete = delete
    items = [dict(op="shape.delete", shape_id="3"), dict(op="shape.move", target="box", x=20, y=30)]
    idx, batch = prepared(doc, items)
    with pytest.raises(RuntimeError, match="(?i)stale|changed"):
        ops.apply_operations_raw(doc, batch.operations, index=idx, compiled=batch, prepared=True)
    assert moves == []


@pytest.mark.parametrize("virtual", [False, True])
def test_new_native_id_cannot_shadow_a_prepared_name(bridge, virtual):
    page = bridge.doc.ActivePage
    alias = "3" if virtual else "2"
    create = dict(op="shape.create_rectangle", name="other", bounds=tx.BOUNDS)
    items = [create, dict(op="shape.move", target=alias, x=20, y=30)]
    if virtual:
        items.insert(0, dict(create, name=alias))
    else:
        page.Shapes(1).Name = alias
    with pytest.raises(RuntimeError, match="(?i)stale|changed"):
        ops.apply_operations_raw(bridge.doc, items)
    assert all(shape.PositionX == tx.BOUNDS["x"] for shape in page.Shapes)


@pytest.mark.parametrize("change", ["insert", "change_id", "replace"])
def test_duplicate_introduced_before_preflight_invalidates_existing_index(bridge, change):
    page = bridge.doc.ActivePage
    other = tx.native.Shape(2, 1, 8, 9, 30, 40)
    page.Shapes.values.append(other)
    index = ops.ShapeIndex(page)
    duplicate = tx.native.Shape(1, 1, 8, 9, 30, 40)
    if change == "insert":
        page.Shapes.values.append(duplicate)
    elif change == "change_id":
        other.StaticID = 1
    else:
        page.Shapes.values[1] = duplicate
    with pytest.raises(ValueError, match="Duplicate StaticID"):
        ops.prepare_operations(bridge.doc, [tx.MOVE], index=index)
    assert bridge.doc.begin_calls == 0 and index._prepared is None


def test_shared_wrapper_and_approved_replacements_are_not_collisions(bridge):
    doc = bridge.doc
    box = doc.ActivePage.Shapes(1)
    doc.ActivePage.Shapes.values.append(box)
    index = ops.ShapeIndex(doc.ActivePage)
    index.replacements.update({"90": "91", "91": "1"})
    rows = ops.apply_operations_raw(doc, [dict(tx.MOVE, shape_id="90", target="box")], index=index)
    assert rows[0]["shape_id"] == "1" and box.PositionX == 20


def test_rediscovered_handle_does_not_authorize_an_id_change(bridge):
    doc = bridge.doc
    box = doc.ActivePage.Shapes(1)
    index, batch = prepared(doc, [tx.MOVE, dict(tx.MOVE, x=31)])
    moves = []
    box.SetPosition = lambda *xy: moves.append(box.StaticID)

    def rediscover(row, total):
        if row["index"] == 0:
            box.StaticID = 99
            index.add(box)

    with pytest.raises(RuntimeError, match="Stale"):
        ops.apply_operations_raw(doc, batch.operations, rediscover, index=index, compiled=batch, prepared=True)
    assert moves == [1]


@pytest.mark.parametrize("change", ["rename", "page", "lock", "id"])
def test_resize_rechecks_before_position_setter(bridge, change):
    doc = bridge.doc
    box = doc.ActivePage.Shapes(1)
    calls = []

    def resize(*args):
        calls.append("size")
        if change == "page":
            doc.pages_list[0] = tx.native.Page(1)
        elif change == "rename":
            box.Name = "changed"
        elif change == "lock":
            box.Locked = True
        else:
            box.StaticID = 99

    box.SetSize = resize
    box.SetPosition = lambda *xy: calls.append("position")
    with pytest.raises(RuntimeError, match="(?i)stale|locked|changed"):
        ops.apply_operations_raw(doc, [dict(op="shape.resize", target="box", width=4, height=5)])
    assert calls == ["size"]
