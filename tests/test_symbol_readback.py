from types import SimpleNamespace as NS

import pytest

from core.symbol_readback import add_definition_geometry, canonical_definition_shapes


def fixture_document(monkeypatch, *, fail_read=False):
    from core import operations
    events = []
    definitions = [NS(name=name, EnterEditMode=lambda n=name: events.append(('enter', n)),
                      LeaveEditMode=lambda n=name: events.append(('leave', n)))
                   for name in ('used', 'unused')]
    master = NS(LeftX=10, TopY=20)
    app = NS(ActiveLayer=NS(Shapes=[master]))
    previous = NS(Activate=lambda: events.append('restore-active'))
    app.ActiveDocument = previous
    page = NS(Activate=lambda: events.append('scratch-page'), LeftX=0, TopY=30, SizeHeight=30)
    scratch = NS(Unit=0, Application=app, ActivePage=page,
                 Pages=lambda index: page,
                 SymbolLibrary=NS(Symbols=NS(Item=lambda name: next(d for d in definitions if d.name == name))),
                 Dirty=True, Close=lambda: events.append('close-scratch'))
    doc = NS(Unit=3, Application=app, ActivePage=NS(Index=2),
             Duplicate=lambda: events.append('duplicate') or scratch)
    original_shape = {'shape_id': '97', 'parent_path': [], 'name': '97',
                      'text': '中文 α', 'native_styles': {'fill': {'primaryColor': 'RGB255,USER,12,34,56'}},
                      'curve': [{'nodes': [[0, 1], [3, 4]], 'closed': False}]}
    def inspect(document, **kwargs):
        assert document is scratch
        assert kwargs['_shapes'] == app.ActiveLayer.Shapes
        assert kwargs['_geometry'].public_point(10, 20) == (0, 0)
        assert scratch.Unit == doc.Unit
        events.append('read-master')
        if fail_read:
            raise RuntimeError('native geometry read failed')
        return {'truncated': False, 'shapes': [original_shape]}
    monkeypatch.setattr(operations, 'inspect_document_raw', inspect)
    return doc, scratch, events, original_shape


def test_all_masters_read_in_duplicate_and_previous_active_document_restored(monkeypatch):
    doc, scratch, events, original = fixture_document(monkeypatch)
    result = add_definition_geometry(doc, [{'name': 'used'}, {'name': 'unused'}])
    assert [d['definition_shapes'][0]['text'] for d in result] == ['中文 α', '中文 α']
    assert all(d['definition_geometry'] == 'symbol_local_top_left_mm_v1' for d in result)
    assert result[0]['definition_shapes'][0]['shape_id'] == 'definition:object:0'
    assert result[0]['definition_shapes'][0]['name'] == '97'
    assert result[0]['definition_shapes'][0]['curve'] == original['curve']
    assert result[0]['definition_shapes'][0]['native_styles'] == original['native_styles']
    assert events == ['duplicate', 'scratch-page', ('enter', 'used'), 'read-master',
                      ('leave', 'used'), ('enter', 'unused'), 'read-master',
                      ('leave', 'unused'), 'close-scratch', 'restore-active']
    assert scratch.Dirty is False
    assert original['shape_id'] == '97'


def test_known_document_style_names_reach_unused_symbol_master_readback(monkeypatch):
    from core import operations
    doc,scratch,events,original=fixture_document(monkeypatch)
    reader=operations.inspect_document_raw;seen=[]
    def styled(document,**kwargs):
        seen.append(kwargs.get('_style_names'))
        state=reader(document,**kwargs)
        state['shapes']=[{**original,'style_links':[{'path':[],'name':'Legend set'}]}]
        return state
    monkeypatch.setattr(operations,'inspect_document_raw',styled)
    result=add_definition_geometry(doc,[{'name':'unused'}],style_names={'Legend set','Strata fill'})
    assert seen==[{'Legend set','Strata fill'}]
    assert result[0]['definition_shapes'][0]['style_links']==[{'path':[],'name':'Legend set'}]
    assert 'style_links' not in original and events[-2:]==['close-scratch','restore-active']


def test_native_read_failure_propagates_after_owned_copy_closed(monkeypatch):
    doc, scratch, events, _ = fixture_document(monkeypatch, fail_read=True)
    with pytest.raises(RuntimeError, match='native geometry read failed'):
        add_definition_geometry(doc, [{'name': 'unused'}])
    assert events[-3:] == [('leave', 'unused'), 'close-scratch', 'restore-active']
    assert scratch.Dirty is False


def test_duplicate_alias_is_rejected_without_closing_source(monkeypatch):
    doc, _, events, _ = fixture_document(monkeypatch)
    doc.Duplicate = lambda: doc
    with pytest.raises(RuntimeError, match='independent document'):
        add_definition_geometry(doc, [{'name': 'used'}])
    assert events == []


def test_empty_library_needs_no_document_duplicate():
    assert add_definition_geometry(object(), []) == []


def test_definition_id_rebinding_retains_all_content_and_relationships():
    shapes = [
        {'shape_id': '51', 'parent_path': [], 'symbol': {'definition_name': '52'},
         'bounds': {'x': 1.25, 'y': 2.5, 'width': 30, 'height': 10}},
        {'shape_id': '52', 'parent_path': ['51'], 'clone': {'parent_id': '51', 'child_ids': ['53']},
         'effects': [{'controller_shape_ids': ['51'], 'text_path_controls': [{'path_shape_id': '53'}]}]},
        {'shape_id': '53', 'parent_path': ['51'], 'text_flow': {'previous_shape_id': '52',
         'chain_shape_ids': ['52', '53'], 'frame_text': '51'}}]
    rebound = canonical_definition_shapes(shapes)
    assert rebound[0]['shape_id'] == 'definition:object:0'
    assert rebound[0]['symbol']['definition_name'] == '52'
    assert rebound[0]['bounds'] == shapes[0]['bounds']
    assert rebound[1]['parent_path'] == ['definition:object:0']
    assert rebound[1]['clone'] == {'parent_id': 'definition:object:0', 'child_ids': ['definition:object:2']}
    assert rebound[1]['effects'][0]['text_path_controls'][0]['path_shape_id'] == 'definition:object:2'
    assert rebound[2]['text_flow']['chain_shape_ids'] == ['definition:object:1', 'definition:object:2']
    assert rebound[2]['text_flow']['frame_text'] == '51'
    assert shapes[0]['shape_id'] == '51'
