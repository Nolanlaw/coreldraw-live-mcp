"""Master membership and native color modes remain part of document evidence."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from core.layout_readback import native_page_layout
from core.verification import differences, reopened_content, check_patch
from tools.data_merge_live import _content


def test_master_readback_reuses_the_complete_first_page_and_keeps_unrepresented_definitions(monkeypatch):
    from core.coordinates import PageGeometry
    from core.layout_readback import master_snapshot
    doc=SimpleNamespace(_oleobj_=object(),Pages=lambda index:SimpleNamespace(Index=index))
    geometry=object()
    monkeypatch.setattr(PageGeometry,'read',lambda document,page:geometry)
    first={'canvas':{'width':110},'shapes':[{'shape_id':'10','page':1,'name':'projected'}],'truncated':False}
    native={'layers':[{'name':'Shared'}],'shapes':[{'shape_id':'10','page':0,'name':'native'},
        {'shape_id':'11','page':0,'name':'unrepresented'}],'truncated':False}
    calls=[]
    def inspect(document,index,**kwargs):
        calls.append(index);assert index==-1 and kwargs['_geometry'] is geometry
        return native
    original=deepcopy(first)
    result=master_snapshot(doc,inspect,first_page=first)
    assert calls==[-1]
    assert result['shapes']==[{'shape_id':'10','page':0,'name':'projected'},
        {'shape_id':'11','page':0,'name':'unrepresented'}]
    result['shapes'][0]['name']='changed result'
    assert first==original
    first['truncated']=True
    with pytest.raises(RuntimeError,match='scope'):master_snapshot(doc,inspect,first_page=first)


def shape(sid, page=1):
    return {'shape_id': sid, 'name': 'shared header', 'native_type': 1,
            'parent_path': [], 'page': page, 'bounds': {'x': 5, 'y': 5, 'width': 20, 'height': 6}}


def state(sid='40'):
    canvas = {'native_units_to_mm': 1, 'width': 100, 'height': 60}
    pages = [{'canvas': dict(canvas), 'layers': [], 'shapes': [shape(sid, page=i)]}
             for i in (1, 2)]
    return {'pages': pages, 'unit': 3, 'origin': [0, 0], 'readback_contract_version': 2,
            'master_page': {'canvas': dict(canvas), 'layers': [], 'shapes': [shape(sid, 0)]}}


def test_master_reopen_rebinds_shared_native_id_and_rejects_independent_copies():
    before = state('40')
    after = state('99')
    assert not differences(reopened_content(before), reopened_content(after))
    after['pages'][1]['shapes'][0]['shape_id'] = '100'
    assert differences(reopened_content(before), reopened_content(after))


def test_reopen_preserves_master_geometry_and_page_specific_visibility():
    before = state()
    before['pages'][0]['master_layers'] = [{'name': 'header', 'visible': False}]
    after = deepcopy(before)
    after['master_page']['shapes'][0]['bounds']['x'] = 7
    assert differences(reopened_content(before), reopened_content(after))
    after = deepcopy(before)
    after['pages'][0]['master_layers'][0]['visible'] = True
    assert differences(reopened_content(before), reopened_content(after))


def test_native_background_reads_its_actual_color_mode_without_rgb_conversion():
    class Color:
        def ToString(self):
            return 'CMYK,USER,0,10,20,0,100,opaque-palette-id'
        @property
        def RGBRed(self):
            raise AssertionError('Incompatible RGB getter was used')
    layer = SimpleNamespace(Name='标准图层', Visible=True, Editable=False, Printable=True,
                            Master=True, IsSpecialLayer=False)
    page = SimpleNamespace(Index=2, Background=1, Color=Color(), PrintExportBackground=True,
                           AllLayers=[layer])
    value = native_page_layout(SimpleNamespace(_oleobj_=object()), page)
    assert value['background']['color'].startswith('CMYK,')
    assert value['master_layers'] == [{'name':'标准图层','visible':True,'editable':False,
        'printable':True,'master':True,'special':False}]


def test_v2_merge_hash_protects_master_state_and_legacy_checkpoint_keeps_its_original_contract():
    new = state()
    new['pages'][0].update(background={'mode': 0}, master_layers=[])
    legacy = {k: v for k, v in new.items() if k not in {'master_page', 'readback_contract_version'}}
    legacy['pages'] = [{k: v for k, v in page.items() if k not in {'background', 'master_layers'}}
                       for page in new['pages']]
    original = deepcopy(new)
    assert _content(new, 1) == _content(legacy)
    current = _content(new)
    new['master_page']['shapes'][0]['bounds']['x'] = 9
    assert _content(new) != current
    assert _content(new, 1) == _content(legacy)
    assert original['master_page']['shapes'][0]['bounds']['x'] == 5
    with pytest.raises(RuntimeError, match='CONTRACT_MISMATCH'):
        _content(legacy, 2)
    with pytest.raises(ValueError, match='version'):
        _content(new, 5)


@pytest.mark.parametrize('field,value', [('background', {'mode': 1, 'color': 'changed'}),
                                        ('master_layers', [{'name':'changed'}])])
def test_ordinary_edit_cannot_silently_change_background_or_master_layer_flags(field, value):
    before = {'canvas': {}, 'layers': [], 'shapes': []}
    after = deepcopy(before)
    after[field] = value
    with pytest.raises(RuntimeError, match='PRESERVATION_FAILED'):
        check_patch(before, after, [], [])
