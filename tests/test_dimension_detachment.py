"""Native dimension separation retains every actual curve and editable glyph."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from core.contracts import validate_batch
from core.dimensions import guard_dimension_freeze, verify_dimension_detach
from core.verification import check_patch


FIXTURE = json.loads((Path(__file__).parent / 'fixtures/dimensions/native-detach.json').read_text(encoding='utf8'))


def test_detach_contract_is_an_explicit_target_only_operation():
    operation = {'op': 'dimension.detach', 'target': 'horizontal'}
    assert validate_batch(validate_batch([operation])) == validate_batch([operation])
    with pytest.raises(ValueError):
        validate_batch([{**operation, 'dynamic_text': False}])


@pytest.mark.parametrize('case', FIXTURE['cases'], ids=lambda c: c['name'])
def test_native_detach_preserves_complete_non_target_state_and_actual_geometry(case):
    check_patch(case['before'], case['after'], [case['operation']], [case['receipt']])
    previous = {s['shape_id']: s for s in case['before']['shapes']}
    current = {s['shape_id']: s for s in case['after']['shapes']}
    permissions = verify_dimension_detach(previous, current, case['receipt'])
    root = case['receipt']['shape_id']
    assert current[root]['native_type'] == 7 and 'dimension' not in current[root]
    assert previous[root]['dimension']['label_id'] not in permissions
    assert all(current[sid]['native_type'] == 3 for sid in permissions if sid != root)


@pytest.mark.parametrize('drift', ['root_bounds', 'root_name', 'root_type', 'root_style','root_character',
    'curve', 'label_text', 'label_font', 'missing_child', 'new_child', 'unrelated_text',
    'wrong_label_receipt', 'wrong_curve_receipt'])
def test_detach_rejects_unrequested_geometry_glyph_identity_or_scope_changes(drift):
    case = deepcopy(FIXTURE['cases'][0])
    receipt = case['receipt']; proof = receipt['dimension_detach']
    current = {s['shape_id']: s for s in case['after']['shapes']}
    root = current[receipt['shape_id']]
    label = current[proof['label_id']]
    child_id = next(iter(proof['curve_signatures_before']))
    if drift == 'root_bounds': root['bounds']['x'] += 1
    elif drift == 'root_name': root['name'] = 'other'
    elif drift == 'root_type': root['native_type'] = 14
    elif drift == 'root_style': root['native_styles']['dimension']['precision'] = '7'
    elif drift == 'root_character': root['native_styles']['character']['latin']['font'] = 'wrong'
    elif drift == 'curve': current[child_id]['curve']['sha256'] = 'f' * 64
    elif drift == 'label_text': label['text'] = '999 mm'
    elif drift == 'label_font': label['text_runs'][0]['Font'] = 'wrong'
    elif drift == 'missing_child': case['after']['shapes'].remove(current[child_id])
    elif drift == 'new_child': case['after']['shapes'].append({**current[child_id], 'shape_id': '999'})
    elif drift == 'unrelated_text': next(s for s in current.values() if s['name'] == 'protected-text')['text'] = 'changed'
    elif drift == 'wrong_label_receipt': proof['label_id'] = child_id
    elif drift == 'wrong_curve_receipt': proof['curve_signatures_before'].pop(child_id)
    with pytest.raises(RuntimeError):
        check_patch(case['before'], case['after'], [case['operation']], [receipt])


def test_v21_unsafe_linear_freeze_fails_before_native_write(monkeypatch):
    from core.constants import SOURCE
    monkeypatch.setitem(SOURCE, 'major', 21)
    for operation in ({'op': 'dimension.create_linear', 'dynamic_text': False},
                      {'op': 'dimension.set_options', 'dynamic_text': False}):
        with pytest.raises(ValueError, match='HOST_DIMENSION_FREEZE_UNSAFE'):
            guard_dimension_freeze(operation, 0)
    guard_dimension_freeze({'op': 'dimension.set_options', 'dynamic_text': True}, 0)
    guard_dimension_freeze({'op': 'dimension.detach'}, 0)
    monkeypatch.setitem(SOURCE, 'major', 26)
    guard_dimension_freeze({'op': 'dimension.set_options', 'dynamic_text': False}, 0)
