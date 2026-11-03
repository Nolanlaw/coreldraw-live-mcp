"""Numerical and editable-plan regressions for the geological tools."""
import math
import pytest

from core.contracts import validate_batch
from core.geology.models import (
    AnalyteValue, AzimuthType, REESeriesConfig, RoseDiagramConfig, SampleGeochem,
    StereonetConfig, StratigraphicColumnConfig, StratigraphicUnit, StructuralFeature,
)
from core.geology.ree_series import (
    PM_SM89, ReferenceModelRegistry, build_ree_series_plan,
    calculate_geochem_anomalies, normalize_sample, unit_conversion_factor,
)
from core.geology.rose_diagram import calculate_circular_stats, build_rose_diagram_plan
from core.geology.stereonet import plane_to_pole, project_line_to_stereonet, build_stereonet_plan
from core.geology.stratigraphic_column import (build_stratigraphic_column_plan,
    DEFAULT_LITHOLOGY_COLORS,get_lithology_color)


def test_axial_mean_and_undefined_balanced_direction():
    stats = calculate_circular_stats([10, 190], AzimuthType.AXIAL)
    assert stats['count'] == 2
    assert stats['mean_azimuth_deg'] == pytest.approx(10)
    assert stats['resultant_length_r'] == pytest.approx(1)
    balanced = calculate_circular_stats([0, 180])
    assert balanced['mean_azimuth_deg'] is None
    assert balanced['circular_std_deg'] is None
    assert build_rose_diagram_plan([0, 180]).metadata['statistics'] == balanced
    with pytest.raises(ValueError):
        RoseDiagramConfig(azimuth_type=AzimuthType.AXIAL, bin_width_deg=24)


def test_reference_composition_units_and_censoring():
    # Values independently read from pyrolite 0.3.8.post1: CI MS95.
    sample = SampleGeochem('sample-001', unit='ppm', analytes={
        'Sm': AnalyteValue(.148), 'Eu': AnalyteValue(.0563),
        'Gd': AnalyteValue(199, unit='ppb'), 'Ce': AnalyteValue.parse('<0.05'),
    })
    norm = normalize_sample(sample)
    assert [norm[k] for k in ('Sm', 'Eu', 'Gd')] == pytest.approx([1, 1, 1])
    assert norm['Ce'] is None
    assert calculate_geochem_anomalies(norm)['eu_anomaly'] == pytest.approx(1)
    assert unit_conversion_factor('ppb', 'wt%') == pytest.approx(1e-7)
    assert PM_SM89['La'] == pytest.approx(.687)
    with pytest.raises(ValueError):
        ReferenceModelRegistry.register_custom('PM_SM89', {'La':1}, source='other')
    with pytest.raises(ValueError):
        AnalyteValue.parse('<invalid')
    plan = build_ree_series_plan([sample], REESeriesConfig())
    bounds=plan.metadata['log_bounds']
    assert bounds['min'] < 0 < bounds['max'] and bounds['max']-bounds['min'] >= 2
    caption=next(op for op in plan.flatten_operations() if op.get('text','').startswith('Sample / '))
    assert caption['bounds']['width']==130 and caption['bounds']['y']==25
    audit = plan.metadata['samples'][0]
    assert audit['sample_id'] == 'sample-001'
    assert audit['assays']['Ce']['censored'] and audit['assays']['Ce']['detection_limit'] == .05
    assert audit['assays']['Gd']['unit'] == 'ppb'
    assert audit['normalized']['Ce'] is None


def test_stereonet_cardinals_projection_and_pole():
    assert project_line_to_stereonet(0, 0, 10) == pytest.approx((0, -10), abs=1e-8)
    assert project_line_to_stereonet(90, 0, 10) == pytest.approx((10, 0), abs=1e-8)
    assert project_line_to_stereonet(90, 30, 10, 'equal_area') == pytest.approx((10/math.sqrt(2), 0), abs=1e-8)
    assert project_line_to_stereonet(90, 30, 10, 'equal_angle') == pytest.approx((10/math.sqrt(3), 0), abs=1e-8)
    assert plane_to_pole(0, 45) == pytest.approx((270, 45))
    with pytest.raises(ValueError):
        StereonetConfig(hemisphere='upper')
    with pytest.raises(ValueError):
        StructuralFeature(feature_id='fault', feature_type='plane', strike=0, dip=45, dip_direction=270)


def test_real_depth_intervals_and_editable_batch_contracts():
    units = [StratigraphicUnit('S1', 'Member A', 'Sandstone', 0, 3),
             StratigraphicUnit('S2', 'Member A', 'Mudstone', 3, 5)]
    strat = build_stratigraphic_column_plan(units, StratigraphicColumnConfig(scale_mm_per_unit=8))
    assert (strat.metadata['min_depth'], strat.metadata['max_depth']) == (0, 5)
    with pytest.raises(ValueError, match='units'):
        build_stratigraphic_column_plan([units[0], StratigraphicUnit('S3', 'B', 'Shale', 3, 5, depth_unit='ft')])
    with pytest.raises(ValueError, match='overlap'):
        build_stratigraphic_column_plan([units[0], StratigraphicUnit('S3', 'B', 'Shale', 2, 5)])
    stereo = build_stereonet_plan([StructuralFeature('F1', 'plane', strike=30, dip=60)])
    rose = build_rose_diagram_plan([10, 20, 190])
    for plan in (strat, stereo, rose):
        assert plan.batches and all(1 <= len(batch) <= 250 for batch in plan.batches)
        assert all(validate_batch(batch) for batch in plan.batches)
        operations = plan.flatten_operations()
        assert any(op['op']=='shape.create_curve' for op in operations)
        assert any(op['op'].startswith('text.create_') for op in operations)


def test_stratigraphic_header_fits_measured_native_label_and_specific_lithology_wins():
    unit=StratigraphicUnit('S1','Member A','Claystone',0,3)
    ops=build_stratigraphic_column_plan([unit]).flatten_operations()
    header=next(op for op in ops if op.get('text')=='Depth (m)')
    # v21 with Microsoft YaHei 7.5pt bold measured 14.1488 x 2.7724 mm.
    assert header['bounds']['width'] > 14.1488
    assert header['bounds']['height'] > 2.7724
    assert get_lithology_color('Claystone') == DEFAULT_LITHOLOGY_COLORS['claystone']
    assert get_lithology_color('Claystone',(1,2,3)) == (1,2,3)
    assert get_lithology_color('粉砂岩') == DEFAULT_LITHOLOGY_COLORS['siltstone']
    assert get_lithology_color('角砾岩') == DEFAULT_LITHOLOGY_COLORS['breccia']


def test_spider_element_labels_use_a_readable_compact_size_and_follow_tick_positions():
    sample=SampleGeochem('S',unit='ppm',analytes={'La':AnalyteValue(1)})
    plan=build_ree_series_plan([sample], REESeriesConfig(diagram_type='spider',reference_model='PM_SM89'))
    ops=plan.flatten_operations()
    labels=[op for op in ops if op['op']=='text.create_artistic' and op.get('text') in ('Cs','Rb','Tm','Yb','Lu')]
    assert len(labels)==5 and all(op['font_size_pt']==6 for op in labels)
    assert all(a['bounds']['x']<b['bounds']['x'] for a,b in zip(labels,labels[1:]))
