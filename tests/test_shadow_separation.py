"""Separation keeps the exact original embedded mask and all other leaf fields."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core.effects import selected_effect
from test_operations import Shape, Collection

RESOURCE = {'format': 'cdr_embedded_pattern_v1', 'bytes': 115654, 'sha256': 'a' * 64}
TRANSPARENCY = {'mode': '0', 'startTransparency': '0.4', 'fill': {
    'type': '9', 'fillName': '01234567-89ab-cdef-0123-456789abcdef.1.colorbitmap', 'tilingWidth': '352401'}}


def test_shadow_separation_requires_one_supported_native_mask():
    shape = Shape(1, 3, 10, 20, 30, 40)
    child = Shape(3, 1, 10, 20, 30, 40)
    children = SimpleNamespace(Count=1, Item=lambda index: child if index == 1 else None)
    effect = SimpleNamespace(Type=5, DropShadow=SimpleNamespace(ShadowGroup=SimpleNamespace(Shapes=children)))
    shape.Effects = Collection([effect])
    assert selected_effect(shape, {'op': 'effect.separate', 'effect_index': 1}) is effect
    shape.Effects = Collection([effect, effect])
    with pytest.raises(ValueError, match='one'):
        selected_effect(shape, {'op': 'effect.separate', 'effect_index': 1})


def test_shadow_leaf_requires_exact_original_mask_bytes_and_geometry():
    from core.effects import verify_separated_shadow_part
    from core.advanced_fills import bind_transparency_resource
    before = {'shape_id': '3', 'parent_path': ['2'], 'native_type': 1, 'name': '',
              'bounds': {'x': 1, 'y': 2, 'width': 3, 'height': 4},
              'embedded_mask_resource': RESOURCE, 'native_styles': {'fill': {'type': '1'}}}
    after = deepcopy(before)
    after.update(shape_id='8', parent_path=[])
    after['native_styles']['transparency'] = bind_transparency_resource(
        {'transparency': TRANSPARENCY}, RESOURCE)['transparency']
    verify_separated_shadow_part(before, after, TRANSPARENCY)
    for field, value in [('bounds', {'x': 9}), ('parent_path', ['wrong']),
                         ('embedded_mask_resource', {**RESOURCE, 'sha256': 'b' * 64})]:
        wrong = deepcopy(after); wrong[field] = value
        with pytest.raises(RuntimeError, match='READBACK_FAILED'):
            verify_separated_shadow_part(before, wrong, TRANSPARENCY)
    wrong = deepcopy(after); wrong['native_styles']['fill']['type'] = '2'
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_separated_shadow_part(before, wrong, TRANSPARENCY)
