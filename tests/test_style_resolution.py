"""Resolve explicit native style inheritance without losing per-object overrides."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.style_resolution import resolve_style_properties,style_definitions


def test_named_categories_override_parent_categories_and_keep_local_leaf_overrides():
    definitions={'red':{'type':'1','primaryColor':'red','overprint':'0'},
        'blue':{'type':'1','primaryColor':'blue'},
        'legend':{'fill':{'inherits':'red'},'outline':{'width':'2000'}}}
    before=deepcopy(definitions)
    value=resolve_style_properties({'inherits':'legend','fill':{'primaryColor':'green'}},definitions)
    assert value=={'fill':{'type':'1','primaryColor':'green','overprint':'0'},'outline':{'width':'2000'}}
    value=resolve_style_properties({'inherits':'legend','fill':{'inherits':'blue'}},definitions)
    assert value=={'fill':{'type':'1','primaryColor':'blue'},'outline':{'width':'2000'}}
    assert definitions==before


def test_rejects_unknown_ambiguous_or_cyclic_definitions():
    with pytest.raises(RuntimeError,match='missing'):
        resolve_style_properties({'inherits':'unknown'},{})
    with pytest.raises(RuntimeError,match='cycle'):
        resolve_style_properties({'inherits':'A'},{'A':{'inherits':'B'},'B':{'inherits':'A'}})
    with pytest.raises(RuntimeError,match='ambiguous'):
        style_definitions({'styles':[{'name':'A','properties':{}}],
            'style_sets':[{'name':'A','properties':{}}],'object_defaults':[]})


def _assert_explicit_values_match_native(expected,actual):
    if isinstance(expected,dict):
        assert isinstance(actual,dict)
        for key,value in expected.items():
            assert key in actual,key
            _assert_explicit_values_match_native(value,actual[key])
    elif isinstance(expected,list):
        assert len(expected)==len(actual)
        for left,right in zip(expected,actual):_assert_explicit_values_match_native(left,right)
    else:assert expected==actual


def test_all_thirteen_actual_native_style_cases_match_explicit_inheritance_resolution():
    path=Path(__file__).parent/'fixtures/styles/native-v21-style-resolution.json'
    fixture=json.loads(path.read_text(encoding='utf8'))
    checked=0
    for case in fixture['cases']:
        definitions=style_definitions({'styles':case['definitions']})
        for shape in case['shapes']:
            resolved=resolve_style_properties(shape['properties'],definitions)
            _assert_explicit_values_match_native(resolved,shape['effective'])
            checked+=1
    assert len(fixture['cases'])==13 and checked==39
