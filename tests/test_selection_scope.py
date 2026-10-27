from types import SimpleNamespace

from test_operations import Document, Collection
from core.operations import apply_operations_raw, inspect_document_raw
from tools import live


def fixture():
    doc = Document()
    apply_operations_raw(doc, [
        {'op': 'shape.create_rectangle', 'name': 'inside', 'bounds': {'x': 10, 'y': 20, 'width': 30, 'height': 40}},
        {'op': 'shape.create_rectangle', 'name': 'outside', 'bounds': {'x': 100, 'y': 120, 'width': 10, 'height': 10}}])
    return doc


def test_region_returns_intersecting_objects_before_applying_response_limit():
    doc = fixture()
    region = {'x': 35, 'y': 25, 'width': 10, 'height': 10}
    result = inspect_document_raw(doc, region_mm=region, max_shapes=1)
    assert [s['name'] for s in result['shapes']] == ['inside']
    assert not result['truncated']


def test_empty_native_selection_never_expands_to_all_objects(monkeypatch):
    doc = fixture()
    doc.SelectionRange = Collection([])
    manager = SimpleNamespace(execute=lambda sid, action, **kwargs: {'result': action(doc)})
    monkeypatch.setattr(live, 'session_manager', manager)
    empty = live.inspect_objects('bound', use_selection=True)
    assert empty.success and empty.data['result']['shapes'] == []
    doc.SelectionRange = Collection([doc.ActivePage.Shapes(2)])
    selected = live.inspect_objects('bound', use_selection=True)
    assert [s['name'] for s in selected.data['result']['shapes']] == ['outside']
    intersection = live.inspect_objects('bound', use_selection=True, region_mm={'x': 10, 'y': 20, 'width': 10, 'height': 10})
    assert intersection.success and intersection.data['result']['shapes'] == []
    invalid = live.inspect_objects('bound', region_mm={'x': 0, 'y': 0, 'width': -1, 'height': 1})
    assert not invalid.success
