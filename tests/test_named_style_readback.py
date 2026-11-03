"""Native style graph and rebinding of document-local user color identities."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from core.named_style_readback import (read_stylesheet,read_shape_style_links,
    style_references,canonical_color_references)
from core.verification import reopened_content,differences


def style(name='地层填充',category='fill',properties=None,base=None,defaults=False):
    return SimpleNamespace(Name=name,CategoryName=category,IsStyleSet=category=='style',
        IsObjectDefaults=defaults,BasedOn=SimpleNamespace(Name=base) if base else None,
        ToString=lambda:json.dumps(properties if properties is not None else {'type':'1','primaryColor':'RGB255,USER,45,90,160,100,00000000-0000-0000-0000-000000000000'}))


def test_complete_named_graph_keeps_defaults_inheritance_and_color_style_identity():
    fill=style();root=style('图例规范','style',{'fill':{'inherits':'地层填充'}})
    default=style('Default Graphic','style',{'outline':{'width':'2000'}},defaults=True)
    color=SimpleNamespace(IsColorStyle=True,ColorStyleName='共享地层色',
        ToString=lambda:'RGB255,USER,45,90,160,100,bb58643a-a95d-4570-8e98-364da24ec031')
    doc=SimpleNamespace(StyleSheet=SimpleNamespace(AllStyles=[fill],AllStyleSets=[root],
        ObjectDefaults=[default],AllColorStyles=[color]))
    graph=read_stylesheet(doc)
    assert graph['styles'][0]['properties']['primaryColor'].startswith('RGB255,USER,45,90,160,')
    assert graph['style_sets'][0]['properties']=={'fill':{'inherits':'地层填充'}}
    assert graph['object_defaults'][0]['object_defaults'] is True
    assert graph['color_styles'][0]=={'name':'共享地层色','native':color.ToString()}
    assert read_shape_style_links(SimpleNamespace(Style=root))==[
        {'path':['fill'],'name':'地层填充'}]


def test_reference_paths_keep_root_and_nested_links_and_ignore_ordinary_labels():
    assert style_references({'inherits':'图例规范','label':'地层填充','fill':{'inherits':'地层填充'},
        'character':{'latin':{'font':'Arial'}}})==[
        {'path':[],'name':'图例规范'},{'path':['fill'],'name':'地层填充'}]
    with pytest.raises(RuntimeError):style_references({'inherits':3})


def test_document_style_links_are_distinct_from_anonymous_clone_style_references():
    shape=SimpleNamespace(Style=style('','style',{'inherits':'anonymous-clone-parent',
        'fill':{'inherits':'地层填充'}}))
    assert read_shape_style_links(shape,allowed_names={'地层填充'})==[
        {'path':['fill'],'name':'地层填充'}]
    assert len(read_shape_style_links(shape))==2


def test_root_style_set_reads_every_effective_paint_leaf_even_when_children_are_empty(monkeypatch):
    from core.named_style_readback import read_style_set_paints
    fill={'type':'1','primaryColor':'linked color','secondaryColor':'latent color','overprint':'1'}
    outline={'width':'3500','leftArrow':'original arrow','overprint':'0','color':'original color'}
    native={'fill':fill,'outline':outline}
    shape=SimpleNamespace(_oleobj_=object(),Type=1,Style=SimpleNamespace(GetProperty=lambda name:native[name]))
    monkeypatch.setattr('core.appearance.resolved_native_style',lambda value:deepcopy(value))
    links=[{'path':[],'name':'Legend set'}]
    assert read_style_set_paints(shape,links)==native
    changed=deepcopy(native);changed['outline']['leftArrow']='wrong arrow'
    assert read_style_set_paints(shape,links)!=changed
    assert read_style_set_paints(shape,[{'path':['fill'],'name':'Fill category'}]) is None
    assert read_style_set_paints(shape,[]) is None


def test_missing_inherited_style_set_paint_is_an_error_not_a_loss_of_coverage():
    from core.named_style_readback import read_style_set_paints
    shape=SimpleNamespace(_oleobj_=object(),Type=1,Style=SimpleNamespace(GetProperty=lambda name:None))
    with pytest.raises(RuntimeError,match='missing inherited'):
        read_style_set_paints(shape,[{'path':[],'name':'Legend set'}])


def test_missing_or_malformed_native_graph_cannot_silently_reduce_readback_coverage():
    assert read_stylesheet(SimpleNamespace()) is None
    with pytest.raises(AttributeError):read_stylesheet(SimpleNamespace(_oleobj_=object()))
    invalid=style();invalid.ToString=lambda:'invalid native JSON'
    doc=SimpleNamespace(StyleSheet=SimpleNamespace(AllStyles=[invalid],AllStyleSets=[],ObjectDefaults=[],AllColorStyles=[]))
    with pytest.raises(ValueError):read_stylesheet(doc)
    invalid.ToString=lambda:'[]'
    with pytest.raises(RuntimeError):read_stylesheet(doc)


def test_actual_native_saved_file_color_ids_rebind_without_losing_channels_or_sharedness():
    fixture=json.loads((Path(__file__).parent/'fixtures/styles/native-v21-style-reopen.json').read_text(encoding='utf8'))
    before,after=fixture['before'],fixture['after']
    for value in (before,after):value['content']=reopened_content(value['content'])
    assert differences(before,after), 'The raw fixture must reproduce changing native color IDs'
    assert canonical_color_references(before)==canonical_color_references(after)
    changed=deepcopy(after)
    changed['shape_links'][0]['fill']['native']=changed['shape_links'][0]['fill']['native'].replace(',160,85,35,',',161,85,35,')
    assert canonical_color_references(before)!=canonical_color_references(changed)


def test_rebinding_preserves_independent_colors_names_and_all_noncolor_guids():
    first='bb58643a-a95d-4570-8e98-364da24ec031'
    second='3b6a1a23-462d-483c-a7f7-bf2b12425887'
    color=lambda ref:'RGB255,USER,160,85,35,100,'+ref+',共享地层色'
    shared={'fill':color(first),'outline':color(first),'user_note':first,'path':'E:/'+first+'.cdr'}
    same={**shared,'fill':color(second),'outline':color(second)}
    assert canonical_color_references(shared)==canonical_color_references(same)
    assert canonical_color_references(shared)['user_note']==first
    assert canonical_color_references(shared)['path']==shared['path']
    separate={**same,'outline':color('af226ad2-dc62-4f61-b2f4-7bcf733aee41')}
    assert canonical_color_references(shared)!=canonical_color_references(separate)
    renamed={**same,'fill':same['fill'].replace('共享地层色','另一个颜色')}
    assert canonical_color_references(shared)!=canonical_color_references(renamed)
    assert shared['fill']==color(first)


@pytest.mark.parametrize('value',[
    'RGB255,USER,1,2,3,100,not-a-uuid',
    'RGB255,USER,256,2,3,100,bb58643a-a95d-4570-8e98-364da24ec031',
    'SPOT,LIBRARY,160,85,35,100,bb58643a-a95d-4570-8e98-364da24ec031',
    'text RGB255,USER,160,85,35,100,bb58643a-a95d-4570-8e98-364da24ec031'])
def test_nonmatching_or_palette_colors_do_not_get_user_color_identity_rebinding(value):
    assert canonical_color_references({'value':value})=={'value':value}
