"""Prove participation and generated content for one operation at a time."""
from core.artistic_media import ARTISTIC_CREATE
from core.bitmaps import BITMAP_OPERATION_NAMES
from core.clones import CLONE_OP_NAMES
from core.dimensions import DIMENSION_OPS
from core.effects import (
    CREATE_EFFECT_TYPES, EFFECT_LIFECYCLE, verify_baked_shape, verify_effect_edit,
    verify_separated_shadow_part,
)
from core.repetition import verify_repetition
from core.text_flow import TEXT_FLOW_OP_NAMES
from core.text_path import TEXT_PATH_OP_NAMES, verify_text_path_patch
from .proofs import Patch
from .targets import _BITMAP_FRAME, _TRANSFORMS, _resolve_id, verify_reflow_frame_paint


def _text_path(patch, sid, op, receipt):
    previous, current = patch.previous, patch.current
    pid = receipt['path_shape_id']
    if sid not in previous or sid not in current or pid not in previous or pid not in current:
        raise RuntimeError('PRESERVATION_FAILED: path edit created or deleted a participant')
    verify_text_path_patch(previous[sid], current[sid], previous[pid], current[pid], op, receipt)
    # Curved native layouts split equal-format runs per glyph. The
    # helper compares complete UTF-16 intervals before allowing that
    # representation change; no character attribute is discarded.
    patch.allow(sid, {'bounds', 'effects', 'text_native_type', 'text_flow', 'text_runs'})
    patch.allow(pid, {'effects'})


def _flow_participants(patch, sid, op, receipt):
    patch.expected_new.update(receipt.get('created_ids', []))
    patch.expected_deleted.update(receipt.get('deleted_ids', []))
    prior = patch.previous[sid]['text_flow']['chain_shape_ids']
    if op['op'] == 'text.link_frames':
        target = _resolve_id(patch.previous, op['target_shape_id'])
        if target != receipt['target_shape_id'] or prior[-1] != sid:
            raise RuntimeError('READBACK_FAILED: link endpoints differ')
        expected = {*prior, target}
    else:
        expected = {patch.final_id(key) for key in prior}
    if set(receipt['flow_participant_ids']) != expected:
        raise RuntimeError('PRESERVATION_FAILED: unexpected text flow participant')
    for key in expected:
        patch.allow(key, {'text', 'text_runs', 'text_style', 'text_flow', 'text_overflow'})


def _bitmap(patch, sid, kind, receipt):
    patch.expected_new.update(receipt.get('created_ids', []))
    patch.expected_deleted.update(receipt.get('deleted_ids', []))
    fields = {
        'bitmap.resample': {'pixel_width', 'pixel_height', 'dpi_x', 'dpi_y', 'content_digest',
                            'content_components', 'source_frame', 'crop_curve'},
        'bitmap.convert_mode': {'mode', 'mode_code', 'native_image_type', 'bits_per_pixel',
                                'content_digest', 'content_components'},
        'bitmap.crop': {'cropped', 'crop_envelope_modified'} | _BITMAP_FRAME,
    }.get(kind, set())
    patch.bitmap_permissions.setdefault(sid, set()).update(fields)


def _transform_resources(patch, sid, kind, receipt):
    for key, value in patch.previous.items():
        if key != sid and sid not in value.get('parent_path', ()):
            continue
        if 'mesh_placement' in value:
            patch.allow(key, {'mesh_placement'})
            if key == sid and kind in {'shape.resize', 'shape.set_bounds'} and 'mesh_affine' in receipt:
                patch.allow(key, {'rotation_degrees'})
        if 'bitmap' in value:
            patch.allow(key, {'bitmap'})
            patch.bitmap_permissions.setdefault(key, set()).update(_BITMAP_FRAME)
        for peer in value.get('text_flow', {}).get('chain_shape_ids', []):
            patch.allow(peer, {'text_flow', 'text_overflow'})
            frame = patch.current.get(peer, {}).get('text_flow', {}).get('frame_text')
            if frame and patch.previous[peer]['text_flow'].get('frame_text') != frame:
                verify_reflow_frame_paint(patch.previous[peer], patch.current[peer])
                patch.allow(peer, {'fill', 'outline'})


def _effect_roots(effect):
    return {part[k] for part in effect.values() if isinstance(part, dict)
            for k in ('group_id', 'bevel_group_id') if k in part}


def _generated_scope(previous, sid, index, receipt, roots):
    generated = {k for k, s in previous.items() if k in roots or roots.intersection(s.get('parent_path', ()))}
    # Verify deletion against the original graph independently of the native receipt.
    if receipt['deleted_ids']:
        prior = previous.get(sid, {}).get('effects') or []
        original = prior[index - 1] if 0 < index <= len(prior) else {}
        if roots != _effect_roots(original) or not set(receipt['deleted_ids']) <= generated:
            raise RuntimeError('PRESERVATION_FAILED: effect deleted unrelated objects')
    if not set(receipt['generated_ids_before']).issuperset(generated):
        raise RuntimeError('PRESERVATION_FAILED: missing generated effect scope')
    return generated


def _separated_shadow(patch, sid, receipt, roots, generated):
    parts = receipt.get('separated_shadow_parts', [])
    if (len(parts) != 1 or {part['old_id'] for part in parts} != generated - roots
            or set(receipt['created_ids']) != {part['new_id'] for part in parts}
            or set(receipt['deleted_ids']) != generated):
        raise RuntimeError('PRESERVATION_FAILED: separated shadow dependency mapping differs')
    part = parts[0]
    verify_separated_shadow_part(patch.previous[part['old_id']], patch.current[part['new_id']], part['transparency'])
    old_order = [s['shape_id'] for s in patch.before['shapes'] if s['shape_id'] not in generated]
    new_order = [s['shape_id'] for s in patch.after['shapes'] if s['shape_id'] not in receipt['created_ids']]
    if old_order != new_order:
        raise RuntimeError('PRESERVATION_FAILED: shadow separation reordered unrelated objects')
    siblings = [s['shape_id'] for s in patch.after['shapes']
                if not s['parent_path'] and s['layer'] == patch.current[sid]['layer']]
    if siblings.index(part['new_id']) != siblings.index(sid) + 1:
        raise RuntimeError('READBACK_FAILED: static shadow is not immediately behind its controller')


def _separated_blend(patch, blend, roots):
    for key in ('start_shape_id', 'end_shape_id'):
        peer = blend[key]
        old_effects = patch.previous[peer].get('effects') or []
        matches = [i for i, effect in enumerate(old_effects, 1) if effect.get('native_type') == 0
                   and effect['blend']['group_id'] == blend['group_id']]
        if len(matches) != 1:
            raise RuntimeError('READBACK_FAILED: missing unique blend controller relationship')
        verify_effect_edit(old_effects, patch.current[peer].get('effects'),
                           {'op': 'effect.separate', 'effect_index': matches[0]})
    for key in roots:
        if key not in patch.current or patch.current[key]['native_type'] != 7:
            raise RuntimeError('READBACK_FAILED: separated blend is not an ordinary native group')
        patch.allow(key, {'type', 'native_type', 'fill', 'outline'})


def _generated_permissions(patch, op, receipt, selected, generated):
    for key in generated & patch.current.keys():
        patch.allow(key, {'bounds', 'curve', 'display_curve', 'node_count', 'fill', 'outline',
                          'native_styles', 'native_shape'})
        if op['op'] == 'effect.separate':
            patch.allow(key, {'type', 'native_type'})
        if op['op'] == 'effect.set_shadow':
            patch.allow(key, {'embedded_mask_resource'})
            # Direction changes rotate the generated shadow. Opacity alone cannot.
            observed = receipt['effects_after'][op['effect_index'] - 1]['shadow']
            if any(argument in op and selected['shadow'][field] != observed[field]
                   for argument, field in (('kind', 'Type'), ('perspective_angle_degrees', 'PerspectiveAngle'))):
                patch.allow(key, {'rotation_degrees'})


def _effect_lifecycle(patch, sid, op, receipt):
    kind, index = op['op'], op['effect_index']
    patch.expected_new.update(receipt['created_ids'])
    patch.expected_deleted.update(receipt['deleted_ids'])
    prior_effects = receipt['effects_before']
    selected = prior_effects[index - 1]
    if (kind in {'effect.set_shadow', 'effect.set_push_pull', 'effect.set_zipper',
                 'effect.set_twister', 'effect.set_perspective'}
            and patch.last_source_write.get(sid) is receipt):
        verify_effect_edit(prior_effects, patch.current[sid].get('effects'), op,
                           native_mode_reset=receipt.get('perspective_mode_reset'))
    roots = _effect_roots(selected)
    generated = _generated_scope(patch.previous, sid, index, receipt, roots)
    if kind == 'effect.separate' and selected['native_type'] == 5:
        _separated_shadow(patch, sid, receipt, roots, generated)
    for key in receipt['effect_participant_ids']:
        patch.allow(key, {'effects'})
    if kind == 'effect.separate' and selected['native_type'] == 0:
        _separated_blend(patch, selected['blend'], roots)
    else:
        _generated_permissions(patch, op, receipt, selected, generated)
    if selected['native_type'] == 2 or (selected['native_type'] in {7, 8} and kind != 'effect.bake'):
        patch.allow(sid, {'bounds', 'curve', 'display_curve'})
    if kind == 'effect.bake':
        verify_baked_shape(patch.previous[sid], patch.current[sid], receipt)
        patch.allow(sid, {'type', 'native_type', 'curve', 'display_curve', 'native_shape', 'node_count'})


def _created_effect(patch, sid, op, receipt):
    patch.expected_new.update(receipt.get('created_ids', []))
    if op['op'] == 'effect.create_blend':
        other = op['other_shape_id']
        if other not in patch.current:
            other = next(k for k, s in patch.current.items() if s['name'] == other)
        if list(receipt['effect_participant_ids']) != [sid, other]:
            raise RuntimeError('READBACK_FAILED: unexpected blend participant order')
        patch.allow(other, {'effects'})


def verify_resources(patch: Patch, op, receipt, fields):
    kind, sid = op['op'], receipt.get('shape_id')
    if kind == ARTISTIC_CREATE:
        patch.expected_new.update(receipt['created_ids'])
    if kind == 'shape.step_repeat':
        copied = verify_repetition(patch.previous, patch.current, op, receipt)
        if copied != set(receipt['created_ids']):
            raise RuntimeError('REPEAT_FAILED: unexpected generated scope')
        patch.expected_new.update(copied)
    if kind in TEXT_PATH_OP_NAMES:
        _text_path(patch, sid, op, receipt)
    if kind in TEXT_FLOW_OP_NAMES:
        _flow_participants(patch, sid, op, receipt)
    if kind in BITMAP_OPERATION_NAMES:
        _bitmap(patch, sid, kind, receipt)
    if kind in _TRANSFORMS and sid:
        _transform_resources(patch, sid, kind, receipt)
    if kind in {'text.set_style', 'text.set_content'} and sid:
        for peer in patch.previous.get(sid, {}).get('text_flow', {}).get('chain_shape_ids', []):
            patch.allow(peer, fields | {'text_style'})
    if sid and sid not in patch.previous:
        patch.expected_new.add(sid)
    if (kind in {'bitmap.trace', 'shape.duplicate', 'shape.create_code', 'effect.create_contour'}
            or kind in CLONE_OP_NAMES or kind in DIMENSION_OPS):
        patch.expected_new.update(receipt.get('created_ids', []))
    if kind in EFFECT_LIFECYCLE:
        _effect_lifecycle(patch, sid, op, receipt)
    if kind in CREATE_EFFECT_TYPES:
        _created_effect(patch, sid, op, receipt)
