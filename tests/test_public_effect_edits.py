"""Partial effect edits change requested native parameters and preserve peers."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from core.contracts import validate_batch
from core.effects import selected_effect, verify_effect_edit
from test_operations import Shape, Collection
from test_remaining_effects import CASES


EDITS = [
    {'op': 'effect.set_shadow', 'target': 'source', 'opacity': 77,
     'offset_x_mm': 3.5, 'offset_y_mm': 9, 'color_rgb': [100, 20, 30]},
    {'op': 'effect.set_push_pull', 'target': 'source', 'amplitude': 40,
     'origin_x': 21, 'origin_y': 22},
    {'op': 'effect.set_zipper', 'target': 'source', 'frequency': 10,
     'smooth': False, 'random': False},
    {'op': 'effect.set_twister', 'target': 'source', 'angle_degrees': 45},
    {'op': 'effect.set_perspective', 'target': 'source', 'horizontal_x': 160,
     'horizontal_y': 50, 'vertical_x': 20, 'vertical_y': -80, 'use_vertical': True},
]


def edit_states(index):
    before = deepcopy(CASES[index][1])
    before.update(index=1, modeled=True, opaque_vendor_state='protected')
    after = deepcopy(before)
    if index == 0:
        after['shadow'].update(Opacity=77, offset_mm=[3.5, 9],
            color=dict(zip(('RGBRed', 'RGBGreen', 'RGBBlue'), (100, 20, 30))))
    elif index == 1:
        after['distortion'].update(origin_mm=[21, 22], parameters={'Amplitude': 40})
    elif index == 2:
        after['distortion']['parameters'].update(Frequency=10, Smooth=False, Random=False)
    elif index == 3:
        after['distortion']['parameters']['Angle'] = 45
    else:
        after['perspective'].update(horizontal_vanishing_point_mm=[160, 50],
            vertical_vanishing_point_mm=[20, -80], UseVertVanishingPoint=True)
    return before, after


@pytest.mark.parametrize('index', range(5))
def test_partial_public_effect_edit_requires_complete_expected_readback(index):
    op = validate_batch([EDITS[index]])[0]
    before, after = edit_states(index)
    peer = {'index': 2, 'native_type': 99, 'unmodeled': 'protected'}
    verify_effect_edit([before, peer], [after, peer], op)
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect_edit([before, peer], [before, peer], op)
    wrong = deepcopy(after)
    wrong['opaque_vendor_state'] = 'changed'
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect_edit([before, peer], [wrong, peer], op)
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect_edit([before, peer], [after, {**peer, 'unmodeled': 'changed'}], op)


def test_partial_effect_contracts_do_not_insert_creation_defaults():
    op = validate_batch([{'op': 'effect.set_shadow', 'target': 's', 'opacity': 0}])[0]
    assert op == {'op': 'effect.set_shadow', 'target': 's', 'effect_index': 1, 'opacity': 0}
    for request in [
        {'op': item['op'], 'target': 's'} for item in EDITS
    ] + [
        {'op': 'effect.set_zipper', 'target': 's', 'frequency': 101},
        {'op': 'effect.set_push_pull', 'target': 's', 'origin_x': 2},
        {'op': 'effect.set_perspective', 'target': 's', 'horizontal_x': 2},
        {'op': 'effect.set_perspective', 'target': 's', 'point_tolerance_mm': 1},
        {'op': 'effect.set_perspective', 'target': 's', 'use_horizontal': False, 'use_vertical': False},
        {'op': 'effect.set_perspective', 'target': 's', 'use_horizontal': False, 'horizontal_x': 3, 'horizontal_y': 4},
    ]:
        with pytest.raises(ValueError):
            validate_batch([request])


def test_partial_effect_selection_rejects_wrong_family_and_distortion_subtype():
    shape = Shape(1, 3, 10, 20, 30, 40)
    for operation, kind, mode in [
        ('effect.set_shadow', 7, 0), ('effect.set_perspective', 5, 0),
        ('effect.set_push_pull', 7, 1), ('effect.set_zipper', 7, 2),
        ('effect.set_twister', 7, 0),
    ]:
        shape.Effects = Collection([SimpleNamespace(Type=kind, Distortion=SimpleNamespace(Type=mode))])
        with pytest.raises(ValueError, match='type'):
            selected_effect(shape, {'op': operation, 'effect_index': 1})


def test_perspective_edit_uses_explicit_coordinate_tolerance_without_hiding_other_fields():
    before, after = edit_states(4)
    op = validate_batch([EDITS[4]])[0]
    after['perspective']['horizontal_vanishing_point_mm'][0] += 0.0074
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect_edit([before], [after], op)
    op['point_tolerance_mm'] = 0.01
    verify_effect_edit([before], [after], op)
    after['perspective']['UseHorizVanishingPoint'] = False
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect_edit([before], [after], op)


def test_projection_mode_reset_requires_native_parallel_coordinate_proof():
    before, _ = edit_states(4)
    after = deepcopy(before)
    after['perspective'].update(UseHorizVanishingPoint=False, UseVertVanishingPoint=True,
        horizontal_vanishing_point_mm=[53792.1624, 84.2783], vertical_vanishing_point_mm=[90, -80.0005])
    op = validate_batch([{'op': 'effect.set_perspective', 'target': 'source',
        'use_horizontal': False, 'use_vertical': True, 'vertical_x': 90, 'vertical_y': -80}])[0]
    proof = {'native_effect_count': 1, 'UseHorizVanishingPoint': False, 'UseVertVanishingPoint': False,
             'parallel_points_mm': {'horizontal': [53792.1624, 84.2783], 'vertical': [90, -53589.6271]}}
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect_edit([before], [after], op)
    verify_effect_edit([before], [after], op, native_mode_reset=proof)
    for field, value in [('horizontal_vanishing_point_mm', [123, 456]), ('UseHorizVanishingPoint', True)]:
        wrong = deepcopy(after)
        wrong['perspective'][field] = value
        with pytest.raises(RuntimeError, match='READBACK_FAILED'):
            verify_effect_edit([before], [wrong], op, native_mode_reset=proof)
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        verify_effect_edit([before], [after], op, native_mode_reset={**proof, 'native_effect_count': 2})


def test_final_shadow_parameter_readback_is_checked_after_native_group_closes():
    from test_operations import Document
    from core.operations import inspect_document_raw
    from core.verification import check_patch
    doc = Document()
    doc.ActivePage.Shapes.values.append(Shape(1, 1, 10, 20, 30, 40))
    before = inspect_document_raw(doc)
    native = deepcopy(CASES[0][1])
    native.update(index=1, modeled=True)
    before['shapes'][0]['effects'] = [native]
    after = deepcopy(before)
    after['shapes'][0]['effects'][0]['shadow']['Opacity'] = 77
    op = validate_batch([{'op': 'effect.set_shadow', 'target': '1', 'opacity': 77}])[0]
    receipt = {'shape_id': '1', 'effects_before': before['shapes'][0]['effects'],
        'effects_after': after['shapes'][0]['effects'], 'created_ids': [], 'deleted_ids': [],
        'generated_ids_before': [], 'generated_root_ids': ['generated'], 'effect_participant_ids': ['1']}
    check_patch(before, after, [op], [receipt])
    wrong = deepcopy(after)
    wrong['shapes'][0]['effects'][0]['shadow']['Opacity'] = 76
    with pytest.raises(RuntimeError, match='READBACK_FAILED'):
        check_patch(before, wrong, [op], [receipt])


@pytest.mark.parametrize('arguments,field,value,allows_rotation', [
    ({'kind': 'right'}, 'Type', 4, True),
    ({'perspective_angle_degrees': 10}, 'PerspectiveAngle', 10, True),
    ({'opacity': 77}, 'Opacity', 77, False),
    ({'kind': 'bottom'}, 'Type', 1, False),
])
def test_shadow_rotation_is_limited_to_generated_objects_after_orientation_changes(
        arguments, field, value, allows_rotation, monkeypatch):
    from test_operations import Document
    from core.operations import inspect_document_raw
    from core.verification import check_patch
    doc = Document()
    source = Shape(1, 1, 10, 20, 30, 40)
    group = Shape(2, 16, 10, 20, 30, 40)
    group.Shapes = Collection([Shape(3, 1, 10, 20, 30, 40)])
    doc.ActivePage.Shapes.values.extend([source, group, Shape(4, 1, 60, 20, 30, 40)])
    resource = {'format': 'cdr_embedded_pattern_v1', 'bytes': 17, 'sha256': 'a' * 64}
    monkeypatch.setattr('core.operations.read_transparency_resources',
        lambda shapes, **kwargs: {str(shape.StaticID): resource for shape in shapes})
    before = inspect_document_raw(doc)
    native = deepcopy(CASES[0][1])
    native.update(index=1, modeled=True)
    native['shadow'].update(Type=1, PerspectiveAngle=-20, group_id='2')
    before['shapes'][0]['effects'] = [native]
    after = deepcopy(before)
    after['shapes'][0]['effects'][0]['shadow'][field] = value
    after['shapes'][1]['rotation_degrees'] = 250.0
    op = validate_batch([{'op': 'effect.set_shadow', 'target': '1', **arguments}])[0]
    receipt = {'shape_id': '1', 'effects_before': before['shapes'][0]['effects'],
        'effects_after': after['shapes'][0]['effects'], 'created_ids': [], 'deleted_ids': [],
        'generated_ids_before': ['2', '3'], 'generated_root_ids': ['2'], 'effect_participant_ids': ['1']}
    if not allows_rotation:
        with pytest.raises(RuntimeError, match='PRESERVATION_FAILED'):
            check_patch(before, after, [op], [receipt])
        return
    check_patch(before, after, [op], [receipt])
    for protected in (0, 3):
        wrong = deepcopy(after)
        wrong['shapes'][protected]['rotation_degrees'] = 250.0
        with pytest.raises(RuntimeError, match='PRESERVATION_FAILED'):
            check_patch(before, wrong, [op], [receipt])
