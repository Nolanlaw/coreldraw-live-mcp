from copy import deepcopy

import pytest

from core.symbol_verification import symbol_patch_permissions, verify_symbol_library


def shape(sid, *, parent=(), native_type=1, name='box', definition=None):
    result = {'shape_id': sid, 'parent_path': list(parent), 'native_type': native_type,
              'name': name, 'layer': 'art', 'page': 1,
              'bounds': {'x': 10, 'y': 20, 'width': 30, 'height': 15}}
    if definition is not None:
        result['symbol'] = {'definition_name': definition}
    return result


def library(ids=(), *, name='marker'):
    return {'name': name, 'description': '', 'linked': False, 'has_links': False,
            'instance_count': len(ids), 'instances': list(ids), 'instance_ids': list(ids),
            'definition_shapes': [{'text': '完整内容', 'curve': [[1, 2], [3, 4]]}]}


def document(shapes, definitions):
    return {'pages': [{'shapes': shapes}], 'symbol_library': definitions}


def test_unused_master_geometry_cannot_change_when_instance_is_added():
    before = document([], [library(), library(name='unused')])
    after = document([shape('10', native_type=23, definition='marker')],
                     [library(['10']), library(name='unused')])
    verify_symbol_library(before, after, [], [])
    corrupted = deepcopy(after)
    corrupted['symbol_library'][1]['definition_shapes'][0]['curve'][0][0] = 99
    with pytest.raises(RuntimeError, match='existing master'):
        verify_symbol_library(before, corrupted, [], [])


def test_library_membership_must_match_actual_page_instances():
    before = document([], [library()])
    after = document([], [library(['ghost'])])
    with pytest.raises(RuntimeError, match='membership changed outside'):
        verify_symbol_library(before, after, [], [])


def test_new_definition_must_retain_source_and_description():
    master = library(['10'])
    before = document([], [])
    after = document([shape('10', native_type=23, definition='marker')], [master])
    op = {'op': 'symbol.define', 'definition_name': 'marker', 'description': ''}
    receipt = {'shape_id': '10', 'definition_name': 'marker', 'symbol_before': {'local_shapes': master['definition_shapes']},
               'symbol_after': {'local_shapes': master['definition_shapes']}}
    verify_symbol_library(before, after, [op], [receipt])
    corrupt = deepcopy(after)
    corrupt['symbol_library'][0]['description'] = 'unexpected edit'
    with pytest.raises(RuntimeError, match='description differs'):
        verify_symbol_library(before, corrupt, [op], [receipt])


def test_detach_only_allows_removing_instance_wrapper_and_reparenting_contents():
    old = {'10': shape('10', native_type=23, definition='marker'), '11': shape('11', parent=['10'])}
    new = {'11': shape('11')}
    before_proof = deepcopy(old['11']); before_proof.update(layer=None, parent_path=[])
    after_proof = deepcopy(new['11']); after_proof['layer'] = None
    local = [{'shape_id': 'definition:object:0', 'text': '保留所有文字'}]
    row = {'shape_id': '10', 'detached_ids': ['11'],
           'symbol_before': {'page_shapes': [before_proof], 'local_shapes': local},
           'symbol_after': {'page_shapes': [after_proof], 'local_shapes': local}}
    permissions, created, deleted = symbol_patch_permissions(old, new, [{'op': 'symbol.detach'}], [row])
    assert permissions == {'11': {'parent_path'}} and created == set() and deleted == {'10'}
    corrupt = deepcopy(new); corrupt['11']['name'] = 'silently changed'
    with pytest.raises(RuntimeError, match='native content proof differs'):
        symbol_patch_permissions(old, corrupt, [{'op': 'symbol.detach'}], [row])


def test_wrong_definition_or_missing_generated_part_is_not_an_accepted_instance():
    current = {'10': shape('10', native_type=23, definition='other'), '11': shape('11', parent=['10'])}
    proof = deepcopy(current['11']); proof.update(layer=None, parent_path=[])
    row = {'shape_id': '10', 'definition_name': 'marker', 'symbol_after': {'page_shapes': [proof], 'local_shapes': []}}
    op = {'op': 'symbol.create_instance', 'definition_name': 'marker', 'x_mm': 10, 'y_mm': 20}
    with pytest.raises(RuntimeError, match='another definition'):
        symbol_patch_permissions({}, current, [op], [row])
    current['10']['symbol']['definition_name'] = 'marker'
    current['12'] = shape('12', parent=['10'])
    with pytest.raises(RuntimeError, match='native content proof differs'):
        symbol_patch_permissions({}, current, [op], [row])


def test_instance_reference_alias_uses_native_canonical_definition_name():
    current = {'10': shape('10', native_type=23, definition='marker'), '11': shape('11', parent=['10'])}
    proof = deepcopy(current['11']); proof.update(layer=None, parent_path=[])
    row = {'shape_id': '10', 'definition_name': 'marker',
           'symbol_after': {'page_shapes': [proof], 'local_shapes': []}}
    op = {'op': 'symbol.create_instance', 'definition_name': ' MARKER ', 'x_mm': 10, 'y_mm': 20}
    permissions, created, deleted = symbol_patch_permissions({}, current, [op], [row])
    assert permissions == {} and created == {'10', '11'} and deleted == set()
