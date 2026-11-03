"""Regression checks against actual v21 table-format transitions."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.table_verification import table_patch_permissions,_replacement_runs,_native_inserted_font_resolution
from core.verification import check_patch
from core.text_flow import rich_text_difference

FIXTURE=json.loads((Path(__file__).parent/'fixtures/table/native-format-v21.json').read_text(encoding='utf8'))


def materialize(case):
    after=deepcopy(FIXTURE['before'])
    for change in case['changes']:
        obj=after
        for key in change['path'][:-1]:obj=obj[key]
        key=change['path'][-1]
        if change.get('remove'):del obj[key]
        else:obj[key]=deepcopy(change['value'])
    return after


@pytest.mark.parametrize('case',FIXTURE['cases'],ids=lambda case:case['tag'])
def test_v21_format_result_and_other_cell_protection(case):
    before={s['shape_id']:s for s in FIXTURE['before']}
    after={s['shape_id']:s for s in materialize(case)}
    permissions,created,deleted=table_patch_permissions(before,after,[case['operation']],case['result'])
    assert permissions and not created and not deleted
    # An unrelated text change must never be permitted by a formatting request.
    tampered=deepcopy(after)
    other=next(s for s in tampered.values() if s.get('text')=='D')
    other['text']='changed'
    with pytest.raises(RuntimeError,match='table'):
        table_patch_permissions(before,tampered,[case['operation']],case['result'])


@pytest.mark.parametrize('case',FIXTURE['cases'],ids=lambda case:case['tag'])
def test_real_format_transition_passes_complete_transaction_checker(case):
    before=deepcopy(FIXTURE['before']);after=materialize(case)
    page=lambda shapes:dict(shapes=shapes,canvas={},layers=[])
    check_patch(page(before),page(after),[case['operation']],case['result'])


def test_alignment_checker_rejects_unrequested_paragraph_style():
    case=next(item for item in FIXTURE['cases'] if item['operation']['op']=='table.set_cell_alignment')
    before=deepcopy(FIXTURE['before']);after=materialize(case)
    page=lambda shapes:dict(shapes=shapes,canvas={},layers=[])
    target=next(s for s in after if s.get('text')=='A')
    target['native_styles']['paragraph']['justify']='999'
    with pytest.raises(RuntimeError,match='table'):
        check_patch(page(before),page(after),[case['operation']],case['result'])


def test_native_cjk_caret_resolution_only_applies_to_new_text():
    fixture=json.loads((Path(__file__).parent/'fixtures/table/native-mixed-insertion-v21.json').read_text(encoding='utf8'))
    wanted,insertions=_replacement_runs(fixture['old'],fixture['new_text'],include_insertions=True)
    original=deepcopy(wanted);actual=deepcopy(fixture['actual'])
    adjusted=_native_inserted_font_resolution(wanted,actual,insertions)
    assert rich_text_difference(adjusted,actual) is None
    assert wanted==original
    changed=deepcopy(actual)
    changed[0]['native_styles']['character']['latin']['font']='宋体'
    assert rich_text_difference(_native_inserted_font_resolution(wanted,changed,insertions),changed) is not None
    changed=deepcopy(actual)
    changed[-1]['native_styles']['character']['latin']['font']='Unrelated Font'
    assert rich_text_difference(_native_inserted_font_resolution(wanted,changed,insertions),changed) is not None
    changed=deepcopy(actual)
    changed[-1]['native_styles']['character']['farEast']['font']='Unrelated Font'
    assert rich_text_difference(_native_inserted_font_resolution(wanted,changed,insertions),changed) is not None
