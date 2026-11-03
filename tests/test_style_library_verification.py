"""Actual v21 resource transitions; no unrelated default, style, or color may change."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.style_library_verification import verify_style_library


def cases():
    return json.loads((Path(__file__).parent/'fixtures/styles/native-v21-library-transitions.json').read_text(encoding='utf8'))['cases']


@pytest.mark.parametrize('case',cases(),ids=lambda c:c['label'])
def test_actual_thirteen_typed_native_library_transitions_match_requested_intent(case):
    before=deepcopy(case)
    verify_style_library(case['before'],case['after'],case['operation'],source_properties=case['source_properties'])
    assert case==before


@pytest.mark.parametrize('field',['object_defaults','styles','color_styles'])
def test_unrequested_resource_changes_are_rejected_even_when_the_target_is_correct(field):
    case=cases()[0];changed=deepcopy(case['after'])
    if field=='object_defaults':changed[field][0]['name']+=' changed'
    elif field=='styles':changed[field][0]['properties']['type']='999'
    else:changed[field].append({'name':'extra','native':'RGB255,USER,1,2,3,100,af226ad2-dc62-4f61-b2f4-7bcf733aee41'})
    with pytest.raises(RuntimeError,match='STYLE_LIBRARY'):
        verify_style_library(case['before'],changed,case['operation'],source_properties=case['source_properties'])


def test_requested_rgb_and_source_appearance_are_checked_independently_of_native_success():
    case=cases()[2];changed=deepcopy(case['after'])
    changed['styles'][-1]['properties']['primaryColor']=changed['styles'][-1]['properties']['primaryColor'].replace(',22,125,95,',',23,125,95,')
    with pytest.raises(RuntimeError,match='STYLE_LIBRARY'):
        verify_style_library(case['before'],changed,case['operation'])
    case=cases()[0]
    with pytest.raises(RuntimeError,match='STYLE_LIBRARY'):
        verify_style_library(case['before'],case['after'],case['operation'],source_properties={'type':'0'})


def test_native_style_set_rename_reorders_names_but_preserves_every_definition_value():
    case=cases()[4];before=deepcopy(case['before'])
    first=deepcopy(before['style_sets'][0]);first['name']='alpha'
    second=deepcopy(first);second['name']='middle';second['properties']['outline']['width']='5500'
    before['style_sets']=[first,second]
    after=deepcopy(before);after['style_sets'][0]['name']='zeta';after['style_sets'].reverse()
    operation={'op':'style.rename','name':'alpha','new_name':'zeta'}
    verify_style_library(before,after,operation)
    after['style_sets'][0]['properties']['outline']['width']='5600'
    with pytest.raises(RuntimeError,match='STYLE_LIBRARY'):verify_style_library(before,after,operation)
