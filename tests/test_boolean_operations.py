"""Boolean results are additional native shapes; inputs remain protected."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core.contracts import validate_batch
from core.verification import check_patch


def test_boolean_contract_requires_two_distinct_inputs():
    operation = {'op': 'shape.boolean', 'source_id': '1', 'target_id': '2', 'mode': 'intersect'}
    assert validate_batch([operation])[0]['mode'] == 'intersect'
    with pytest.raises(ValueError):
        validate_batch([{**operation, 'target_id': '1'}])


def test_boolean_preserves_inputs_and_accounts_for_output():
    before = {'canvas': {}, 'native_unit': 3, 'reference_point': 0, 'layers': [{'name': 'art'}],
              'shapes': [{'shape_id': '1', 'name': 'a', 'layer': 'art', 'parent_path': [], 'bounds': {'x': 0}},
                         {'shape_id': '2', 'name': 'b', 'layer': 'art', 'parent_path': [], 'bounds': {'x': 5}}]}
    after = copy.deepcopy(before)
    after['shapes'].append({'shape_id': '3', 'name': 'result', 'layer': 'art', 'parent_path': [], 'bounds': {'x': 2}})
    op = {'op': 'shape.boolean', 'source_id': '1', 'target_id': '2', 'mode': 'intersect'}
    assert check_patch(before, after, [op], [{'shape_id': '3'}])['created'] == ['3']
    after['shapes'][0]['bounds']['x'] = 999
    with pytest.raises(RuntimeError, match='PRESERVATION_FAILED'):
        check_patch(before, after, [op], [{'shape_id': '3'}])


def test_legacy_boolean_calls_shape_api_and_returns_created_id(monkeypatch):
    from types import SimpleNamespace
    from tools import shapes
    calls = []
    result_shape = SimpleNamespace(StaticID=3)
    source = SimpleNamespace(Weld=lambda target, leave_source, leave_target:
                             calls.append((target, leave_source, leave_target)) or result_shape)
    target = SimpleNamespace(StaticID=2)
    conn = SimpleNamespace(status=SimpleNamespace(connected=True),
                           safe_call=lambda fn: {'success': True, 'result': fn()})
    monkeypatch.setattr(shapes, 'get_connection', lambda: conn)
    monkeypatch.setattr(shapes, '_find_shape', lambda sid: {'1': source, '2': target}.get(sid))
    result = shapes.boolean_operation('1,2', 'union')
    assert result.success and result.data['shape_id'] == '3'
    assert calls == [(target, True, True)]
