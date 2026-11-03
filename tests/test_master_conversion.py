"""Layer ownership validates the whole source before a native Master setter."""
from types import SimpleNamespace as NS
from copy import deepcopy
import pytest
from core import master_conversion as conversion


def empty_document(monkeypatch):
    source=NS(Name='Source',Master=False,IsSpecialLayer=False,Editable=True,Shapes=[])
    retained=NS(Name='Retained',Master=False,IsSpecialLayer=False,Editable=True,Shapes=[])
    page=NS(Index=1,Layers=[source,retained],AllLayers=[source,retained])
    doc=NS(ActivePage=page,Pages=[page])
    state={'pages':[{'shapes':[],'master_shape_ids':[]}]}
    monkeypatch.setattr(conversion,'read_layer_content',lambda *args:{'complete_shapes':[],'compact_shapes':[]})
    return doc,source,page,state


def operation():return conversion.LayerMaster(op='layer.set_master',layer='Source',master=True).model_dump()


def test_empty_ordinary_layer_preflight_is_read_only_and_native_write_requires_matching_plan(monkeypatch):
    doc,source,page,before=empty_document(monkeypatch);original=deepcopy(before)
    op=operation();plan=conversion.prepare_master_conversion(doc,before,op)
    assert not source.Master and before==original and plan['source_ids']==[]
    with pytest.raises(ValueError,match='matching complete'):
        conversion.apply_master_conversion(doc,{**op,'master':False},plan)
    assert not source.Master
    result=conversion.apply_master_conversion(doc,op,plan)
    assert source.Master and result['converted_shape_ids']==[] and result['bound_page_index']==1


@pytest.mark.parametrize('case',['system','locked','last_local','other_page_name_collision'])
def test_invalid_ownership_change_fails_before_native_write(monkeypatch,case):
    doc,source,page,before=empty_document(monkeypatch)
    if case=='system':source.IsSpecialLayer=True
    elif case=='locked':source.Editable=False
    elif case=='last_local':page.Layers=[source]
    else:doc.Pages.append(NS(Index=2,AllLayers=[NS(Name='Source',Master=False)]))
    with pytest.raises(ValueError):conversion.prepare_master_conversion(doc,before,operation())
    assert not source.Master


def test_conversion_contract_rejects_extra_properties_and_unnamed_source():
    for data in [{'op':'layer.set_master','layer':'','master':True},
                 {'op':'layer.set_master','layer':'Source','master':True,'scope':'application'}]:
        with pytest.raises(ValueError):conversion.LayerMaster.model_validate(data)


def native_conversion():
    import json
    from pathlib import Path
    return json.loads((Path(__file__).parent/'fixtures/layout/native-master-conversion-source.json').read_text(encoding='utf8'))['case']


def test_actual_native_promotion_checks_complete_rect_ellipse_and_text_on_both_pages():
    from core.master_conversion_verification import verify_master_conversion
    case=native_conversion();original=deepcopy(case)
    result=verify_master_conversion(None,case['before'],case['after'],case['operation'],case['plan'])
    assert result['native_complete_geometry_verified'] and result['pages_verified']==2 and case==original


@pytest.mark.parametrize('change',['ellipse_center','other_paint','source_geometry','other_layer_flag'])
def test_native_promotion_cannot_conceal_an_unrequested_cross_page_change(change):
    from core.master_conversion_verification import verify_master_conversion
    case=native_conversion();after=deepcopy(case['after'])
    if change=='ellipse_center':
        next(s for s in after['pages'][1]['shapes'] if s['name']=='conversion ellipse')['native_shape']['center_mm']['x']+=1
    elif change=='other_paint':
        next(s for s in after['pages'][0]['shapes'] if s['name']=='shared-banner')['fill']['color']['RGBRed']+=1
    elif change=='source_geometry':
        next(s for s in after['pages'][0]['shapes'] if s['name']=='conversion ellipse')['bounds']['width']+=1
    else:after['pages'][1]['all_layers'][0]['visible']=not after['pages'][1]['all_layers'][0]['visible']
    with pytest.raises(RuntimeError,match='MASTER_CONVERSION'):
        verify_master_conversion(None,case['before'],after,case['operation'],case['plan'])
