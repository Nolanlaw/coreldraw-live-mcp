"""Native outline units and pair counts must roundtrip, including silent host failures."""
from types import SimpleNamespace

import pytest

from core.appearance import apply_outline
from core.contracts import validate_batch


def fixtures(corrupt=False):
    class Color:
        RGBRed=RGBGreen=RGBBlue=0
        def RGBAssign(self, r, g, b): self.RGBRed,self.RGBGreen,self.RGBBlue=r,g,b
    class Style:
        def __init__(self, count, flat): self.DashCount=count;self.flat=list(flat)
        def DashLength(self, i): return self.flat[2*i-2]
        def GapLength(self, i): return 99 if corrupt else self.flat[2*i-1]
    calls=[]
    def make(count, flat):
        calls.append((count,flat))
        return Style(count,flat)
    outline=SimpleNamespace(Width=0,Color=Color(),LineCaps=0,LineJoin=0)
    return SimpleNamespace(Outline=outline),SimpleNamespace(CreateOutlineStyle=make),calls


def test_native_dash_count_uses_pairs_and_exact_non_mm_width():
    shape,app,calls=fixtures()
    apply_outline(shape,{'width_mm':.254,'rgb':[10,20,30],'dash_pattern':[4,2,1,3],
                         'line_caps':'round','line_join':'bevel'},SimpleNamespace(factor=25.4),app)
    assert calls==[(2,(4,2,1,3))]
    assert shape.Outline.Width==pytest.approx(.01)


def test_host_ignoring_a_requested_gap_is_rejected():
    shape,app,_=fixtures(corrupt=True)
    with pytest.raises(RuntimeError,match='dash/gap pairs differ'):
        apply_outline(shape,{'width_mm':.3,'rgb':[10,20,30],'dash_pattern':[4,2]},SimpleNamespace(factor=1),app)


def test_fractional_dash_units_cannot_silently_round_to_native_long():
    with pytest.raises(ValueError,match='require integers'):
        validate_batch([{'op':'outline.set','target':'line','width_mm':.3,'dash_pattern':[3.5,2]}])
