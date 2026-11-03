"""Public effect requests must match complete native parameter readback."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core.contracts import validate_batch
from core.effects import verify_effect, selected_effect
from test_operations import Shape, Collection
from types import SimpleNamespace


CASES = [
    ({'op': 'effect.create_shadow', 'target': 'source', 'opacity': 60,
      'feather': 10, 'offset_x_mm': 4, 'offset_y_mm': 3,
      'color_rgb': [20, 30, 40]},
     {'native_type': 5, 'shadow': {
         'Type': 0, 'Opacity': 60, 'Feather': 10, 'FeatherType': 4,
         'FeatherEdge': 0, 'PerspectiveAngle': -45, 'PerspectiveStretch': 1,
         'Fade': 1, 'MergeMode': 0, 'offset_mm': [4, 3], 'group_id': 'generated',
         'color': dict(zip(('RGBRed', 'RGBGreen', 'RGBBlue'), (20, 30, 40)))}}),
    ({'op': 'effect.create_push_pull', 'target': 'source',
      'origin_x': 30, 'origin_y': 40, 'amplitude': 20},
     {'native_type': 7, 'distortion': {'Type': 0, 'origin_mm': [30, 40],
                                     'parameters': {'Amplitude': 20}}}),
    ({'op': 'effect.create_zipper', 'target': 'source',
      'origin_x': 30, 'origin_y': 40, 'amplitude': 10, 'frequency': 5,
      'random': True, 'smooth': True, 'local': True},
     {'native_type': 7, 'distortion': {'Type': 1, 'origin_mm': [30, 40],
         'parameters': {'Amplitude': 10, 'Frequency': 5,
                        'Random': True, 'Smooth': True, 'Local': True}}}),
    ({'op': 'effect.create_twister', 'target': 'source',
      'origin_x': 30, 'origin_y': 40, 'angle_degrees': 30},
     {'native_type': 7, 'distortion': {'Type': 2, 'origin_mm': [30, 40],
                                     'parameters': {'Angle': 30}}}),
    ({'op': 'effect.create_perspective', 'target': 'source',
      'horizontal_x': 150, 'horizontal_y': 40},
     {'native_type': 8, 'perspective': {
         'UseHorizVanishingPoint': True, 'UseVertVanishingPoint': False,
         'horizontal_vanishing_point_mm': [150, 40],
         'vertical_vanishing_point_mm': [30, -50000]}}),
]


@pytest.mark.parametrize('operation,native', CASES)
def test_requested_public_effect_matches_native_parameters(operation, native):
    op = validate_batch([operation])[0]
    verify_effect([native], op)
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect([], op)


@pytest.mark.parametrize('case_index,field,value', [
    (0, ('shadow', 'Opacity'), 59),
    (0, ('shadow', 'offset_mm'), [4, -3]),
    (0, ('shadow', 'Feather'), 11),
    (0, ('shadow', 'MergeMode'), 9),
    (1, ('distortion', 'origin_mm'), [30, -40]),
    (2, ('distortion', 'parameters', 'Local'), False),
    (3, ('distortion', 'parameters', 'Angle'), -30),
    (4, ('perspective', 'UseVertVanishingPoint'), True),
    (4, ('perspective', 'horizontal_vanishing_point_mm'), [150, -40]),
])
def test_wrong_effect_parameter_is_not_accepted(case_index, field, value):
    request, actual = deepcopy(CASES[case_index])
    node = actual
    for key in field[:-1]:
        node = node[key]
    node[field[-1]] = value
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect([actual], validate_batch([request])[0])


def test_perspective_needs_complete_requested_point_pairs():
    for arguments in ({}, {'horizontal_x': 2},
                      {'horizontal_x': 2, 'horizontal_y': 3, 'vertical_x': 4}):
        with pytest.raises(ValueError):
            validate_batch([{'op': 'effect.create_perspective', 'target': 's', **arguments}])
    for arguments in ({'vertical_x': 2, 'vertical_y': 3},
                      {'horizontal_x': 2, 'horizontal_y': 3, 'vertical_x': 4, 'vertical_y': 5}):
        assert validate_batch([{'op': 'effect.create_perspective', 'target': 's', **arguments}])


def test_native_perspective_precision_requires_explicit_caller_tolerance():
    operation, native = deepcopy(CASES[4])
    native['perspective']['horizontal_vanishing_point_mm'][1] += 0.0074
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect([native], validate_batch([operation])[0])
    verify_effect([native], validate_batch([{**operation, 'point_tolerance_mm': 0.01}])[0])
    native['perspective']['horizontal_vanishing_point_mm'][1] += 0.01
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect([native], validate_batch([{**operation, 'point_tolerance_mm': 0.01}])[0])


@pytest.mark.parametrize('kind', [5, 7, 8])
def test_public_effect_remove_selects_the_requested_native_family(kind):
    shape = Shape(1, 3, 10, 20, 30, 40)
    effect = SimpleNamespace(Type=kind, Distortion=SimpleNamespace(Type=0))
    shape.Effects = Collection([effect])
    assert selected_effect(shape, {'op': 'effect.remove', 'effect_index': 1}) is effect
