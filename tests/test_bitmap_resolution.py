"""Effective density follows native pixel axes under affine transformations."""
import math
import pytest
from core.bitmap_resolution import resolution_from_points
from core.production_preflight import assess_document


@pytest.mark.parametrize("angle,mirror,shear", [(0,1,0),(30,1,0),(90,-1,0),(-75,1,0.3)])
def test_full_image_grid_density_uses_edge_vectors_instead_of_page_axis_box(angle,mirror,shear):
    radians=math.radians(angle)
    def point(x,y):
        x=mirror*x+shear*y
        return [50+x*math.cos(radians)-y*math.sin(radians),80+x*math.sin(radians)+y*math.cos(radians)]
    points=[point(0,0),point(50,0),point(50,37.5),point(0,37.5)]
    result=resolution_from_points(points,64,48)
    assert result['dpi_x']==pytest.approx(32.512,abs=0.00001)
    assert result['dpi_y']==pytest.approx(32.512/math.sqrt(1+shear**2),abs=0.00001)


def test_precise_native_density_wins_over_the_rounded_legacy_value():
    image={'shape_id':'photo','native_type':5,'bitmap':{'dpi_x':33,'dpi_y':33,
        'effective_resolution':resolution_from_points([[0,0],[50,0],[50,37.5],[0,37.5]],64,48)}}
    report=assess_document({'pages':[{'canvas':{'width':210,'height':297},'shapes':[image]}]},min_bitmap_dpi=32.7)
    assert report['checks']['bitmaps']['status']=='fail'


@pytest.mark.parametrize("points", [[[0,0]]*4,[[0,0],[50,0],[50,30],[0,40]],[[0,0],[float('nan'),0],[50,40],[0,40]]])
def test_non_affine_or_degenerate_frame_cannot_report_a_density(points):
    with pytest.raises(ValueError):
        resolution_from_points(points,64,48)
