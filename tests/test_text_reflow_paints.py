"""Derived frame paint may follow allocation; actual story ink stays fully protected."""
from copy import deepcopy

import pytest

from core.verification import check_patch


def states():
    def paint(ink): return {'type':'1','primaryColor':ink}
    outline={'type':'0','width':'0'}
    runs=[{'Start':i,'Length':1,'Text':ch,'Font':'Arial',
           'native_styles':{'character':{'fill':paint(ink),'outline':outline}}}
          for i,(ch,ink) in enumerate((('A','CMYK'),('B','RGB')))]
    def shape(sid,visible,interval,ink):
        return {'shape_id':sid,'name':'frame-'+sid,'type':'text','native_type':6,'parent_path':[],
            'bounds':{'x':0,'y':0,'width':40,'height':40},'text':'AB','text_runs':deepcopy(runs),
            'fill':{'ink':ink},'outline':{'type':0},'native_styles':{'fill':paint(ink),'outline':outline},
            'text_flow':{'chain_shape_ids':['1','2'],'frame_text':visible,'frame_interval_utf16':interval}}
    before={'canvas':{'width':100,'height':100},'layers':[],'shapes':[
        shape('1','AB',{'start':0,'count':2},'CMYK'),shape('2','',None,'CMYK')]}
    after=deepcopy(before)
    after['shapes'][0]['bounds']['height']=20
    after['shapes'][0]['text_flow'].update(frame_text='A',frame_interval_utf16={'start':0,'count':1})
    after['shapes'][1]['text_flow'].update(frame_text='B',frame_interval_utf16={'start':1,'count':1})
    after['shapes'][1]['fill']={'ink':'RGB'}
    after['shapes'][1]['native_styles']['fill']=paint('RGB')
    return before,after


def verify(before,after):
    return check_patch(before,after,[{'op':'shape.resize','target':'1','width':40,'height':20}],[{'shape_id':'1'}])


def test_reflow_can_reveal_existing_rgb_glyph_without_recoloring_shared_story():
    before,after=states()
    assert verify(before,after)['protected_objects_unchanged']


def test_reflow_cannot_recolor_an_actual_story_glyph():
    before,after=states()
    after['shapes'][1]['text_runs'][1]['native_styles']['character']['fill']['primaryColor']='CMYK'
    with pytest.raises(RuntimeError,match='actual character formats'):
        verify(before,after)


def test_reflow_cannot_claim_a_frame_paint_unrelated_to_its_actual_glyph_or_wrong_interval():
    before,after=states()
    after['shapes'][1]['native_styles']['fill']['primaryColor']='CMYK'
    with pytest.raises(RuntimeError,match='actual allocated glyph'):
        verify(before,after)
    before,after=states()
    after['shapes'][1]['text_flow']['frame_interval_utf16']['start']=0
    with pytest.raises(RuntimeError,match='story interval'):
        verify(before,after)
