"""Moving an existing object is a verified compact transaction."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core.contracts import validate_batch
from core.verification import check_patch


def document():
    return {'canvas': {}, 'native_unit': 3, 'reference_point': 0,
            'layers': [{'name': 'source'}, {'name': 'destination'}],
            'shapes': [
                {'shape_id': '1', 'name': 'target', 'layer': 'source', 'parent_path': [], 'bounds': {'x': 0}},
                {'shape_id': '2', 'name': 'protected', 'layer': 'source', 'parent_path': [], 'bounds': {'x': 1}},
            ]}


def test_layer_move_is_typed_and_checks_native_destination():
    operations = validate_batch([{'op': 'shape.move_to_layer', 'shape_id': '1', 'layer': 'destination'}])
    before = document()
    after = copy.deepcopy(before)
    after['shapes'][0]['layer'] = 'destination'
    result = check_patch(before, after, operations, [{'shape_id': '1'}])
    assert result['protected_objects_unchanged']
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        check_patch(before, before, operations, [{'shape_id': '1'}])


def test_layer_move_rejects_protected_object_changes():
    before = document()
    after = copy.deepcopy(before)
    after['shapes'][0]['layer'] = 'destination'
    after['shapes'][1]['bounds']['x'] = 9
    with pytest.raises(RuntimeError, match='PRESERVATION_FAILED'):
        check_patch(before, after, [{'op': 'shape.move_to_layer', 'shape_id': '1', 'layer': 'destination'}], [{'shape_id': '1'}])


def test_moving_group_verifies_descendant_layer():
    before = document()
    before['shapes'].insert(1, {'shape_id': '3', 'name': 'child', 'layer': 'source', 'parent_path': ['1'], 'bounds': {'x': 0}})
    after = copy.deepcopy(before)
    after['shapes'][0]['layer'] = after['shapes'][1]['layer'] = 'destination'
    operation = {'op': 'shape.move_to_layer', 'shape_id': '1', 'layer': 'destination'}
    assert check_patch(before, after, [operation], [{'shape_id': '1'}])['protected_objects_unchanged']
    after['shapes'][1]['layer'] = 'source'
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        check_patch(before, after, [operation], [{'shape_id': '1'}])


def test_layer_move_keeps_relative_order_of_unmoved_objects():
    before = document()
    before['shapes'].append({'shape_id': '3', 'name': 'other', 'layer': 'source', 'parent_path': [], 'bounds': {'x': 2}})
    after = copy.deepcopy(before)
    after['shapes'][0]['layer'] = 'destination'
    after['shapes'][1], after['shapes'][2] = after['shapes'][2], after['shapes'][1]
    operation = {'op': 'shape.move_to_layer', 'shape_id': '1', 'layer': 'destination'}
    with pytest.raises(RuntimeError, match='PRESERVATION_FAILED'):
        check_patch(before, after, [operation], [{'shape_id': '1'}])
