"""Final transaction readback must independently prove retained rich text."""
from copy import deepcopy
import pytest
from core.verification import check_patch


def test_native_control_paint_receipt_cannot_authorize_wrong_final_ink():
    def run(text,start=0,color='CMYK black'):
        return {'Start':start,'Length':len(text),'Text':text,'Font':'Arial','Alignment':1,
                'native_styles':{'character':{'fill':{'primaryColor':color}}}}
    def shape(sid,text,runs,chain):
        return {'shape_id':sid,'name':'frame-'+sid,'type':'text','native_type':6,
                'parent_path':[],'text':text,'text_runs':runs,
                'text_flow':{'chain_shape_ids':chain}}
    canvas={'width':100,'height':100}
    before={'canvas':canvas,'layers':[],'shapes':[
        shape('1','A\rB',[run('A\rB')],['1','2']),
        shape('2','A\rB',[run('A\rB')],['1','2'])]}
    after={'canvas':canvas,'layers':[],'shapes':[
        shape('3','A',[run('A')],['3']),
        shape('2','\rB',[run('\r'),run('B',1)],['2'])]}
    after['shapes'][0]['name']='frame-1'
    operation={'op':'text.unlink_frame','target':'1'}
    receipt={'shape_id':'3','replaced_source_id':'1','created_ids':['3'],'deleted_ids':['1'],
             'flow_participant_ids':['3','2'],'remaining_chain_shape_ids':['2'],
             'detached_interval_utf16':{'start':0,'count':1},'native_control_paints_verified':[0]}
    check_patch(before,after,[operation],[receipt])
    corrupted=deepcopy(after)
    corrupted['shapes'][1]['text_runs'][0]['native_styles']['character']['fill']['primaryColor']='RGB black'
    with pytest.raises(RuntimeError,match='final remaining style differs'):
        check_patch(before,corrupted,[operation],[receipt])
