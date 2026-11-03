"""Reject code payload, geometry and containment drift after native execution."""
from copy import deepcopy
import pytest
from core.codes import code_geometry
from core.verification import verify_created_code


def fixture():
    op={'op':'shape.create_code','kind':'code128','name':'label','data':'ABC','x':4,'y':7}
    geom=code_geometry(op);rects=geom['black_rectangles']
    current={'root':{'native_type':7,'parent_path':[],'layer':'codes',
                     'bounds':{'x':4,'y':7,'width':geom['width_mm'],'height':geom['height_mm']}}}
    parts=[]
    for i,count in enumerate([1,*[len(rects[o:o+90]) for o in range(0,len(rects),90)]]):
        sid=str(i);rgb=[255]*3 if i==0 else [0]*3
        proof={'shape_id':sid,'curve':{'sha256':sid},'rgb':rgb,'node_count':4*count}
        parts.append(proof)
        current[sid]={'native_type':3,'parent_path':['root'],'layer':'codes','curve':proof['curve'],
                      'node_count':proof['node_count'], 'fill':{'type':1,'color':dict(zip(
                          ('RGBRed','RGBGreen','RGBBlue'),rgb))},'outline':{'type':0}}
    receipt={'shape_id':'root','created_ids':list(current),'code_parts':parts,
             'code_geometry':{k:v for k,v in geom.items() if k!='black_rectangles'},'rectangle_count':len(rects)}
    return current,op,receipt


def test_verified_modules_retain_complete_geometry_and_explicit_paints():
    verify_created_code(*fixture())


@pytest.mark.parametrize('change', ['payload','curve','paint','outline','bounds','extra_child','missing_chunk','bitmap'])
def test_postflight_rejects_native_code_drift(change):
    current,op,receipt=deepcopy(fixture())
    if change=='payload':receipt['code_geometry']['encoded_data']='OTHER'
    elif change=='curve':current['1']['curve']={'sha256':'changed'}
    elif change=='paint':current['1']['fill']['color']['RGBRed']=20
    elif change=='outline':current['1']['outline']['type']=1
    elif change=='bounds':current['root']['bounds']['width']+=1
    elif change=='extra_child':current['foreign']={**current['1'],'parent_path':['root']}
    elif change=='missing_chunk':receipt['code_parts'].pop()
    elif change=='bitmap':current['1']['native_type']=5
    with pytest.raises(RuntimeError,match='READBACK_FAILED'):
        verify_created_code(current,op,receipt)
