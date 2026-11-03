from copy import deepcopy
from types import SimpleNamespace
import pytest
from core.contracts import validate_batch
from core.pages import verify_page_change


def document():
    return {'unit':3,'origin':[0,0], 'pages':[
        {'name':str(n),'canvas':{'width':100,'height':80,'native_page_left':0.0,'native_page_top':80.0},
         'layers':[{'name':'Geology','visible':False,'editable':False,'printable':True}],
         'shapes':[{'shape_id':str(n),'page':n,'name':'same name','parent_path':[],
                    'text':'original '+str(n),'native_styles':{'character':{'font':'chosen font'}}}]}
        for n in (1,2,3)]}


def test_page_reorder_protects_every_glyph_and_layer():
    before=document();after=deepcopy(before)
    after['pages']=[after['pages'][2],after['pages'][0],after['pages'][1]]
    for n,page in enumerate(after['pages'],1):page['shapes'][0]['page']=n
    plan={'order':[3,1,2],'origin':[0,0],'bound_page_index':2}
    op={'op':'page.reorder','order':[3,1,2]}
    assert verify_page_change(before,after,op,plan)['all_surviving_pages_verified']
    for mutate in (lambda s:s['pages'][0]['shapes'][0].update(text='lost text'),
                   lambda s:s['pages'][1]['layers'][0].update(editable=True),
                   lambda s:s.update(unit=1)):
        bad=deepcopy(after);mutate(bad)
        with pytest.raises(RuntimeError,match='protected content'):
            verify_page_change(before,bad,op,plan)


@pytest.mark.parametrize('order',[[1,1],[2,1,4],[],[0,1]])
def test_reorder_requires_a_complete_permutation(order):
    with pytest.raises(ValueError):validate_batch([{'op':'page.reorder','order':order}])


def test_page_copy_does_not_accept_shared_local_identity_or_changed_style():
    before=document();after=deepcopy(before);copied=deepcopy(after['pages'][0])
    copied['name']='copy';copied['shapes'][0].update(shape_id='new',page=4)
    after['pages'].append(copied)
    plan={'order':[1,2,3,'copy'],'origin':[0,0],'bound_page_index':1,'source_name':'1'}
    op={'op':'page.duplicate','page_index':1,'name':'copy'}
    assert verify_page_change(before,after,op,plan)['editable_copy_verified']
    copied['shapes'][0]['native_styles']['character']['font']='unrequested font'
    with pytest.raises(RuntimeError,match='copied editable content'):
        verify_page_change(before,after,op,plan)
    copied['shapes'][0]=deepcopy(before['pages'][0]['shapes'][0]);copied['shapes'][0]['page']=4
    with pytest.raises(RuntimeError,match='reuse source identities'):
        verify_page_change(before,after,op,plan)


def test_page_positions_keep_native_precision_and_only_allow_translation_roundoff():
    before=document()
    for page in before['pages']:
        page['canvas']['native_page_top'] = 3.937007874015748
    after=deepcopy(before)
    plan={'order':[1,2,3], 'origin':[0.3333333333333,-0.25], 'bound_page_index':1}
    after['origin']=plan['origin']
    for page in after['pages']:
        page['canvas']['native_page_left'] -= plan['origin'][0]
        page['canvas']['native_page_top'] += 0.25 + 1e-12
    op={'op':'page.reorder','order':[1,2,3]}
    assert verify_page_change(before,after,op,plan)['all_surviving_pages_verified']
    after['pages'][1]['canvas']['native_page_top'] += 1e-5
    with pytest.raises(RuntimeError,match='protected content'):
        verify_page_change(before,after,op,plan)


@pytest.mark.parametrize('prefix',['页 ','Page '])
def test_native_default_names_renumber_but_custom_names_remain_protected(prefix):
    before=document()
    before['pages'][0]['name']=prefix+'1'
    before['pages'][1]['name']=prefix+'2'
    before['pages'][2]['name']='Custom geology'
    after=deepcopy(before);after['pages']=[after['pages'][2],after['pages'][0],after['pages'][1]]
    for ordinal,page in enumerate(after['pages'],1):
        page['shapes'][0]['page']=ordinal
        if page['name'].startswith(prefix):page['name']=prefix+str(ordinal)
    plan={'order':[3,1,2],'origin':[0,0],'bound_page_index':2}
    op={'op':'page.reorder','order':[3,1,2]}
    assert verify_page_change(before,after,op,plan)['all_surviving_pages_verified']
    wrong=deepcopy(after);wrong['pages'][0]['name']='Changed geology'
    with pytest.raises(RuntimeError,match='protected content'):verify_page_change(before,wrong,op,plan)
    wrong=deepcopy(after);wrong['pages'][2]['name']=prefix+'9'
    with pytest.raises(RuntimeError,match='protected content'):verify_page_change(before,wrong,op,plan)
