"""Baking must remove only a modeled deformation and keep its complete curve."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from core.contracts import validate_batch
from core.effects import selected_effect, verify_effect_edit
from test_operations import Shape, Collection


def test_bake_contract_and_blend_separation_are_available():
    assert validate_batch([{'op': 'effect.bake', 'target': 'curve'}])[0]['effect_index'] == 1
    shape = Shape(1, 3, 10, 20, 30, 40)
    effect = SimpleNamespace(Type=0)
    shape.Effects = Collection([effect])
    assert selected_effect(shape, {'op': 'effect.separate', 'effect_index': 1}) is effect


@pytest.mark.parametrize('kind', [7, 8])
def test_bake_requires_one_native_deformation(kind):
    shape = Shape(1, 3, 10, 20, 30, 40)
    effect = SimpleNamespace(Type=kind, Distortion=SimpleNamespace(Type=0))
    shape.Effects = Collection([effect])
    assert selected_effect(shape, {'op': 'effect.bake', 'effect_index': 1}) is effect
    shape.Effects = Collection([effect, effect])
    with pytest.raises(ValueError, match='one'):
        selected_effect(shape, {'op': 'effect.bake', 'effect_index': 1})


@pytest.mark.parametrize('kind', [0, 1, 2, 5, 6])
def test_bake_does_not_convert_other_effect_families(kind):
    shape = Shape(1, 3, 10, 20, 30, 40)
    shape.Effects = Collection([SimpleNamespace(Type=kind)])
    with pytest.raises(ValueError, match='deformation'):
        selected_effect(shape, {'op': 'effect.bake', 'effect_index': 1})


def test_bake_effect_readback_rejects_a_noop():
    before = [{'index': 1, 'native_type': 7, 'modeled': True,
               'distortion': {'Type': 0, 'origin_mm': [2, 3], 'parameters': {'Amplitude': 20}}}]
    op = {'op': 'effect.bake', 'effect_index': 1}
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect_edit(before, before, op)
    verify_effect_edit(before, [], op)


@pytest.mark.parametrize('native_kind', [2, 3])
def test_bake_requires_exact_original_visual_curve(native_kind):
    from core.effects import verify_baked_shape
    signature = {'format': 'corel_curve_elements_mm_v1', 'elements': 13, 'sha256': 'a' * 64}
    before = {'native_type': native_kind, 'effects': [{'native_type': 7, 'modeled': True}],
              'curve' if native_kind == 3 else 'display_curve': signature}
    actual = {'native_type': 3, 'type': 'curve', 'curve': signature}
    receipt = {'baked_curve_before': signature}
    verify_baked_shape(before, actual, receipt)
    wrong = deepcopy(actual); wrong['curve']['sha256'] = 'b' * 64
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_baked_shape(before, wrong, receipt)
    wrong = {**actual, 'effects': before['effects']}
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_baked_shape(before, wrong, receipt)
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_baked_shape(before, actual, {'baked_curve_before': {'sha256': 'wrong'}})
