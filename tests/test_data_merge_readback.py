"""Old saved CSV checkpoints keep their original contract as style coverage grows."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from tools.data_merge_live import _content


def native_v2():
    return json.loads((Path(__file__).parent/'fixtures/layout/native-master-layout-v2.json').read_text(encoding='utf8'))['before']


def v3():
    state=native_v2();state['readback_contract_version']=3
    for page in state['pages']:page['all_layers']=[*page['layers'],*page['master_layers']]
    master=state['master_page']['shapes'][0]
    state['style_sheet']={'styles':[{'name':'Header fill','category':'fill','style_set':False,
        'object_defaults':False,'based_on':None,'properties':deepcopy(master['native_styles']['fill'])}],
        'style_sets':[],'object_defaults':[],'color_styles':[]}
    for page in [*state['pages'],state['master_page']]:
        for shape in page['shapes']:
            shape['style_links']=([{'path':['fill'],'name':'Header fill'}] if shape['shape_id']==master['shape_id'] else [])
    return state


@pytest.mark.parametrize('version',[1,2])
def test_legacy_checkpoint_hash_is_exactly_preserved_and_source_is_not_mutated(version):
    old=native_v2();new=v3();original=deepcopy(new)
    assert _content(new,version)==_content(old,version)
    assert new==original


def test_v3_covers_named_definitions_and_each_shared_object_association():
    state=v3();original=deepcopy(state)
    baseline=_content(state)
    changed=deepcopy(state)
    changed['style_sheet']['styles'][0]['properties']['overprint']='1'
    assert _content(changed)!=baseline
    changed=deepcopy(state);changed['pages'][0]['all_layers'].reverse()
    assert _content(changed)!=baseline
    changed=deepcopy(state)
    next(s for s in changed['pages'][1]['shapes'] if s['shape_id']==state['master_page']['shapes'][0]['shape_id'])['style_links']=[]
    assert _content(changed)!=baseline
    assert state==original


def test_v3_saved_color_uuid_rebinding_keeps_native_values_and_reference_sharing():
    state=v3();uid='bb58643a-a95d-4570-8e98-364da24ec031'
    color='RGB255,USER,37,100,140,100,'+uid+',Shared blue'
    state['style_sheet']['color_styles']=[{'name':'Shared blue','native':color.rsplit(',',1)[0]}]
    state['style_sheet']['styles'][0]['properties']['primaryColor']=color
    for page in [*state['pages'],state['master_page']]:
        for shape in page['shapes']:
            if shape['style_links']:shape['native_styles']['fill']['primaryColor']=color
    reopened=json.loads(json.dumps(state).replace(uid,'3b6a1a23-462d-483c-a7f7-bf2b12425887'))
    assert _content(state)==_content(reopened)
    reopened['master_page']['shapes'][0]['native_styles']['fill']['primaryColor']=color
    assert _content(state)!=_content(reopened)


@pytest.mark.parametrize('version',[True,'3',0,5])
def test_contract_versions_are_explicit_not_coerced(version):
    with pytest.raises(ValueError):_content(v3(),version)


def test_missing_new_coverage_and_unsupported_legacy_upgrade_are_rejected():
    state=v3();state.pop('style_sheet')
    with pytest.raises(RuntimeError,match='CONTRACT'):_content(state)
    with pytest.raises(RuntimeError,match='CONTRACT'):_content(native_v2(),3)


def test_legacy_style_set_storage_cannot_be_reconstructed_by_discarding_current_coverage():
    state=v3();state['pages'][0]['shapes'][0]['style_links']=[{'path':[],'name':'Legend set'}]
    for version in (1,2):
        with pytest.raises(RuntimeError,match='native legacy reader'):_content(state,version)


def test_v4_hash_and_v3_checkpoint_cannot_be_interchanged():
    old=v3();new=deepcopy(old);new['readback_contract_version']=4
    assert _content(old)!=_content(new)
    with pytest.raises(RuntimeError,match='CONTRACT'):_content(new,3)
    with pytest.raises(RuntimeError,match='CONTRACT'):_content(old,4)
    changed=deepcopy(new);changed['style_sheet']['styles'][0]['properties']['overprint']='1'
    assert _content(changed)!=_content(new)


@pytest.mark.parametrize('version,reader',[(1,2),(2,2),(3,3)])
def test_old_checkpoints_request_the_exact_legacy_native_reader(monkeypatch,version,reader):
    from types import SimpleNamespace as NS
    from core import sessions
    from tools import data_merge_live
    seen=[]
    monkeypatch.setattr(sessions,'semantic_document',lambda doc,*,reader_contract_version:seen.append(reader_contract_version) or {'legacy':reader_contract_version})
    def execute(sid,callback,**kwargs):
        assert kwargs['refresh_fingerprint'] and kwargs['timeout']==120
        return {'result':callback(None)}
    monkeypatch.setattr(data_merge_live.live,'session_manager',NS(execute=execute))
    assert data_merge_live._snapshot('s',120,version)=={'legacy':reader}
    assert seen==[reader]
