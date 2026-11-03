"""Complete SAFEARRAY geometry must match detailed native node/segment semantics."""
from types import SimpleNamespace

import pytest

from core.coordinates import PageGeometry
from core.operations import _curve_elements_readback, _curve_readback


# Actual v21 sequence: mixed closed path with a cubic, then a closed hole.
ELEMENTS=[(12,118,0,0,140),(12,136,1,0,132),(30,136,1,1,132),
          (38,134,3,0,128),(35,123,3,0,128),(30,118,2,2,132),
          (12,118,1,0,136),(23,130,0,0,140),(18,130,1,0,132),
          (18,125,1,0,132),(23,125,1,0,132),(23,130,1,0,136)]


def test_bulk_preserves_order_local_indices_node_types_cubic_handles_and_holes():
    result=_curve_elements_readback(ELEMENTS,PageGeometry(0,148,1))
    assert result==[
        {'closed':True,'nodes':[(12,30),(12,12),(30,12),(30,30)],
         'node_info':[{'index':i+1,'type':n} for i,n in enumerate((0,0,1,2))],
         'segments':[{'type':0},{'type':0},
                     {'type':1,'StartingControlPoint':(38,14),'EndingControlPoint':(35,25)},
                     {'type':0}]},
        {'closed':True,'nodes':[(23,18),(18,18),(18,23),(23,23)],
         'node_info':[{'index':i+1,'type':0} for i in range(4)],
         'segments':[{'type':0} for _ in range(4)]}]
    inches=[(x/25.4,y/25.4,k,n,f) for x,y,k,n,f in ELEMENTS]
    assert _curve_elements_readback(inches,PageGeometry(0,148/25.4,25.4))==result


def test_coincident_open_ends_remain_separate_and_closing_cubic_is_retained():
    elements=[(0,0,0,1,132),(1,2,3,0,128),(2,1,3,0,128),(0,0,2,2,132)]
    open_path=_curve_elements_readback(elements,PageGeometry(0,10,1))[0]
    assert not open_path['closed'] and len(open_path['nodes'])==2
    assert len(open_path['segments'])==1
    closed=[(*elements[0][:4],140),*elements[1:-1],(*elements[-1][:4],136)]
    closed_path=_curve_elements_readback(closed,PageGeometry(0,10,1))[0]
    assert closed_path['closed'] and len(closed_path['nodes'])==1
    assert closed_path['segments']==open_path['segments']


@pytest.mark.parametrize('elements',[
    ELEMENTS[:4],                         # incomplete cubic
    [ELEMENTS[1]],                       # no path start
    [ELEMENTS[0],ELEMENTS[5]],            # missing both cubic handles
    [ELEMENTS[0],ELEMENTS[1]],            # truncated closed path
    [ELEMENTS[0],(1,2,99,0,128)],         # unknown element type
])
def test_incomplete_bulk_data_is_rejected(elements):
    with pytest.raises(ValueError):
        _curve_elements_readback(elements,PageGeometry(0,148,1))


@pytest.mark.parametrize('reason',['alias','count'])
def test_bad_array_adapter_or_count_falls_back_to_complete_reference(monkeypatch,reason):
    import core.operations as operations
    elements=[ELEMENTS[0],ELEMENTS[0]] if reason=='alias' else ELEMENTS
    records=[SimpleNamespace(PositionX=x,PositionY=y,ElementType=k,NodeType=n,Flags=f)
             for x,y,k,n,f in elements]
    curve=SimpleNamespace(GetCurveInfo=lambda:records,SubPaths=SimpleNamespace(Count=99))
    reference=[{'all_native_reference_fields':'preserved'}]
    calls=[]
    def read(shape,geo,native):
        calls.append(native)
        return reference
    monkeypatch.setattr(operations,'_curve_readback_reference',read)
    assert _curve_readback(SimpleNamespace(Curve=curve),PageGeometry(0,148,1)) is reference
    assert calls==[curve]
