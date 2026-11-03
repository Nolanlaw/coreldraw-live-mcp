"""Regression for graph permissions, copy intent, and linked paint preservation."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from core.clone_verification import clone_patch_permissions
from core.clones import preflight_set_clone_links
from test_clones import MockShape,MockCloneLink

def graph():
    master={'shape_id':'1','name':'master','parent_path':[],'bounds':{'x':10,'y':20,'width':30,'height':40},
        'fill':{'type':1,'color':'blue'},'outline':{'type':0},
        'native_styles':{'fill':{'primaryColor':'blue'},'outline':{'width':'0'}},
        'clone':{'parent_id':None,'child_ids':['2'],'links':None}}
    child={**deepcopy(master),'shape_id':'2','name':'child','bounds':{**master['bounds'],'x':50},
        'clone':{'parent_id':'1','child_ids':[],'links':dict.fromkeys(['FillLinked','OutlineLinked','ShapeLinked','TransformLinked','BitmapColorMaskLinked'],True)}}
    return {'1':master,'2':child}

def proof(state):
    return {'parent_id':'1','child_id':'2','source':deepcopy(state['1']),
        'at_source':{**deepcopy(state['2']),'bounds':deepcopy(state['1']['bounds'])},
        'source_native_styles':deepcopy(state['1']['native_styles']),'dx_mm':40,'dy_mm':0}

def test_native_false_clone_setter_is_rejected_before_any_write():
    master=MockShape();child=MockShape(2,clone_link=MockCloneLink(master))
    with pytest.raises(ValueError,match='edit the clone property'):
        preflight_set_clone_links(child,{'fill_linked':False},SimpleNamespace())
    assert child.CloneLink.FillLinked is True

def test_unsafe_native_text_clone_restore_is_rejected_before_mutation():
    from core.clones import apply_restore_clone_links
    master=MockShape();child=MockShape(2,shape_type=6,clone_link=MockCloneLink(master,fill_linked=False))
    child._oleobj_=object()
    with pytest.raises(ValueError,match='text clone link restoration crashed'):
        apply_restore_clone_links(child)
    assert child.CloneLink.FillLinked is False

def test_text_clone_uses_character_paint_without_querying_inactive_control_paint():
    import json
    from core.appearance import read_native_styles
    paint={'fill':{'type':'1','primaryColor':'blue'},'outline':{'type':'0'}}
    class Root:
        def GetOverridePropertyNames(self):return ['character']
        def GetPropertyAsString(self,key):return json.dumps(paint if key=='character' else None)
        def GetProperty(self,key):raise AssertionError('inapplicable text control paint queried')
    actual=read_native_styles(SimpleNamespace(Type=6,Style=Root()),native_clone=True)
    assert actual['fill']==paint['fill'] and actual['outline']==paint['outline']

def test_master_fill_permission_requires_complete_matching_native_clone_paint():
    before=graph();after=deepcopy(before)
    for s in after.values():s['fill']['color']='orange';s['native_styles']['fill']['primaryColor']='orange'
    rows=[{'shape_id':'1','clone_proofs':[proof(after)]}];ops=[{'op':'fill.set_rgb','target':'1'}]
    assert clone_patch_permissions(before,after,ops,rows)['2']=={'fill','fill_details'}
    after['2']['native_styles']['fill']['hiddenProperty']='unrequested'
    with pytest.raises(RuntimeError,match='proof is stale|complete linked fill'):
        clone_patch_permissions(before,after,ops,rows)

def test_clone_local_paint_cannot_change_a_peer_link_or_parent():
    before=graph();after=deepcopy(before);after['2']['clone']['links']['FillLinked']=False
    ops=[{'op':'fill.set_rgb','target':'2'}];rows=[{'shape_id':'2','clone_proofs':[proof(after)]}]
    assert clone_patch_permissions(before,after,ops,rows)['2']=={'clone'}
    after['2']['clone']['links']['OutlineLinked']=False
    with pytest.raises(RuntimeError,match='unrequested relationship'):
        clone_patch_permissions(before,after,ops,rows)

def test_clone_creation_checks_full_content_and_requested_offset():
    after=graph();before={'1':deepcopy(after['1'])};before['1'].pop('clone')
    op={'op':'shape.create_clone','target':'1','name':'child','dx_mm':40,'dy_mm':0}
    row={'shape_id':'2','source_id':'1','source_native_styles_before':deepcopy(after['1']['native_styles']),
        'clone_proofs':[proof(after)]}
    assert clone_patch_permissions(before,after,[op],[row])=={'1':{'clone'}}
    after['2']['bounds']['x']+=1
    with pytest.raises(RuntimeError,match='offset differs'):
        clone_patch_permissions(before,after,[op],[row])

def test_clone_creation_checks_geometry_even_if_its_bounds_are_equal():
    after=graph();before={'1':deepcopy(after['1'])};before['1'].pop('clone')
    before['1']['curve']={'sha256':'intended-geometry'};after['1']['curve']=deepcopy(before['1']['curve'])
    after['2']['curve']={'sha256':'different-geometry'}
    op={'op':'shape.create_clone','target':'1','dx_mm':40,'dy_mm':0}
    row={'shape_id':'2','source_id':'1','source_native_styles_before':deepcopy(after['1']['native_styles']),
        'clone_proofs':[proof(after)]}
    with pytest.raises(RuntimeError,match='copied content differs'):
        clone_patch_permissions(before,after,[op],[row])
