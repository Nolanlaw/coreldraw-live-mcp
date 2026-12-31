"""Compare final content, paint, font and generated shapes with the verified batch."""
from core.advanced_fills import ADVANCED_FILL_OPS
from core.artistic_media import ARTISTIC_CREATE, verify_calligraphic
from core.bitmaps import BITMAP_OPERATION_NAMES
from core.dimensions import DIMENSION_DETACH, DIMENSION_OPS, verify_dimension_requested
from core.effects import CREATE_EFFECT_TYPES, verify_contour, verify_effect, verify_lens_paint
from core.geometry import verify_created_arc
from core.mesh_fills import (
    MESH_FILL_OPS, verify_mesh_grid_bounds, verify_mesh_intent, verify_mesh_transparency_patch,
)
from core.mesh_node_native import MESH_NODE_OP, verify_mesh_node_result
from core.mesh_placement import verify_mesh_intrinsic_placement
from .flow import verify_flow
from .intent import _verify_final_intent
from .proofs import Patch
from .targets import _BITMAP_FRAME, _TRANSFORMS, verify_created_code


def _verify_fills(patch):
    last_fill = {}
    for op, receipt in patch.pairs():
        if op['op'].startswith('fill.'):
            last_fill.pop(receipt.get('shape_id'), None)
            if op['op'] in ADVANCED_FILL_OPS:
                last_fill[receipt['shape_id']] = receipt
    for sid, receipt in last_fill.items():
        shape = patch.current.get(sid, {})
        if shape.get('fill_details') != receipt.get('fill_details'):
            raise RuntimeError('READBACK_FAILED: final native fill details differ from the verified operation')
        if 'fill_style' in receipt and shape.get('native_styles', {}).get('fill') != receipt['fill_style']:
            raise RuntimeError('READBACK_FAILED: final copied fill style differs')


def _verify_bitmaps(patch, last_bitmap):
    for sid, wanted in last_bitmap.items():
        actual = patch.current.get(sid, {}).get('bitmap')
        if actual is None:
            raise RuntimeError('READBACK_FAILED: bitmap result disappeared')
        for key in wanted:
            if key in _BITMAP_FRAME and key in patch.bitmap_permissions.get(sid, ()):
                continue
            if key not in actual or actual[key] != wanted[key]:
                raise RuntimeError(f'READBACK_FAILED: final bitmap {key} differs from verified native operation: '
                                   f'{wanted[key]!r} != {actual.get(key)!r}')


def _verify_text_style(sid, shape, desired):
    actual = shape.get('text_style', {})
    for field in ('Size', 'Bold', 'Italic'):
        if desired.get(field) is not None and (
                field not in actual or abs(float(actual[field]) - float(desired[field])) > 0.001):
            raise RuntimeError(f'READBACK_FAILED: unrequested text style change: {sid}/{field}')
    if actual.get('Font') != desired.get('Font'):
        from core.fonts import glyph_coverage
        resolved = glyph_coverage(str(desired['Font']), shape.get('text', '')).get('resolved_font')
        fonts = {str(desired.get('Font', '')).casefold(), str(resolved or '').casefold()}
        if str(actual.get('Font', '')).casefold() not in fonts:
            raise RuntimeError(f'READBACK_FAILED: requested text font differs for {sid}')


def _verify_text(patch):
    # A font-family request cannot reset bold, italic or size, or move the text.
    text_intent = {}
    transformed = {row.get('shape_id') for op, row in patch.pairs() if op['op'] in _TRANSFORMS}
    for op, receipt in patch.pairs():
        sid = receipt.get('shape_id')
        if sid not in patch.previous or op['op'] not in {'text.set_style', 'text.set_content'} or 'start' in op:
            continue
        desired = text_intent.setdefault(sid, dict(patch.previous[sid].get('text_style', {})))
        if op['op'] == 'text.set_style':
            for argument, field in [('font_family', 'Font'), ('font_size_pt', 'Size'), ('bold', 'Bold'), ('italic', 'Italic')]:
                if argument in op:
                    desired[field] = op[argument]
    for sid, desired in text_intent.items():
        if sid not in patch.current:
            continue
        shape = patch.current[sid]
        _verify_text_style(sid, shape, desired)
        old_bounds = patch.previous[sid].get('bounds', {})
        if sid not in transformed and any(abs(shape['bounds'][key] - old_bounds[key]) > 0.001
                                          for key in ('x', 'y') if key in old_bounds):
            raise RuntimeError(f'READBACK_FAILED: unrequested text movement for {sid}')


def _verify_mesh(previous, shape, op, receipt):
    kind, sid = op['op'], receipt['shape_id']
    if kind in MESH_FILL_OPS:
        verify_mesh_intent(shape, op)
    if kind in {'fill.create_mesh', 'fill.set_mesh_grid'}:
        verify_mesh_grid_bounds(previous[sid], shape)
    if kind == 'fill.set_mesh_transparency':
        verify_mesh_transparency_patch(previous[sid]['mesh'], shape['mesh'], op, receipt['mesh_rgb_before'])
    if kind == MESH_NODE_OP:
        verify_mesh_node_result(shape, receipt)
    if kind in {'fill.set_mesh_grid', MESH_NODE_OP} and 'mesh_placement' in previous[sid]:
        verify_mesh_intrinsic_placement(previous[sid], shape)


def _verify_spiral(shape, op, receipt):
    proof = receipt.get('native_spiral', {})
    if (shape.get('native_type') != 3 or shape.get('node_count') != 4 * op['revolutions'] + 1
            or shape.get('curve') != proof.get('curve')):
        raise RuntimeError('READBACK_FAILED: native spiral geometry differs')
    if any(abs(shape['bounds'][key] - op['bounds'][key]) > .0002 for key in ('x', 'y', 'width', 'height')):
        raise RuntimeError('READBACK_FAILED: native spiral bounds differ')


def _verify_dimension(current, shape, op, receipt):
    verify_dimension_requested(shape.get('dimension', {}), op, receipt)
    label_id = shape['dimension']['label_id']
    if label_id not in current or current[label_id]['native_type'] != 6:
        raise RuntimeError('READBACK_FAILED: native dimension label is missing')
    if not op['op'].startswith('dimension.create_'):
        return
    from core.fonts import glyph_coverage
    font = glyph_coverage(op['font_family'], current[label_id]['text'])
    names = {op['font_family'].casefold(), str(font['resolved_font']).casefold()}
    for row in current[label_id]['text_runs']:
        if str(row['Font']).casefold() not in names or abs(row['Size'] - op['font_size_pt']) > .001:
            raise RuntimeError('READBACK_FAILED: dimension glyph font/size differs')
        fill = row['native_styles']['character']['fill']
        if str(fill.get('type')) != '1' or fill.get('primaryColor') != receipt['dimension_text_color']:
            raise RuntimeError('READBACK_FAILED: dimension text ink differs')


def _verify_created_effect(patch, shape, op, receipt):
    template = None
    if op['op'] == 'effect.create_envelope':
        template_id = op['template_id']
        template = next(s['curve'] for s in patch.current.values()
                        if s['shape_id'] == template_id or s['name'] == template_id)
    verify_effect(shape.get('effects'), op, participants=receipt.get('effect_participant_ids'), template_curve=template)
    sid = receipt['shape_id']
    if op['op'] == 'effect.create_lens' and sid in patch.previous:
        verify_lens_paint(patch.previous[sid]['fill'], shape['fill'], op)


def _verify_created_text(shape, op, receipt, writes):
    if op.get('paragraph_effects'):
        from core.paragraph_effects import verify_created_paragraph_effects
        verify_created_paragraph_effects(shape, op, receipt)
    elif 'text' not in writes[receipt['shape_id']] and shape.get('text') != op['text']:
        raise RuntimeError('READBACK_FAILED: created text differs')
    if (shape['bounds']['width'] > op['bounds']['width'] + 0.01
            or shape['bounds']['height'] > op['bounds']['height'] + 0.01):
        raise RuntimeError(f"TEXT_DOES_NOT_FIT: {op.get('name') or receipt.get('shape_id')} "
            f"needs {shape['bounds']['width']} x {shape['bounds']['height']} mm; "
            f"available {op['bounds']['width']} x {op['bounds']['height']} mm")
    if shape.get("text_overflow"):
        raise RuntimeError("TEXT_OVERFLOW: Corel reports a paragraph overflow")


def _verify_operations(patch, writes):
    for op, receipt in patch.pairs():
        shape = patch.current.get(receipt.get('shape_id'))
        kind = op['op']
        if shape is None:
            continue
        _verify_mesh(patch.previous, shape, op, receipt)
        if kind == ARTISTIC_CREATE:
            verify_calligraphic(patch.current, op, receipt)
        if kind == 'shape.create_code':
            verify_created_code(patch.current, op, receipt)
        if kind == 'shape.create_spiral':
            _verify_spiral(shape, op, receipt)
        if kind in DIMENSION_OPS - {DIMENSION_DETACH}:
            _verify_dimension(patch.current, shape, op, receipt)
        if kind in {'shape.create_arc', 'shape.create_pie'}:
            verify_created_arc(shape.get('native_shape', {}), op)
        if kind == 'effect.create_contour':
            verify_contour(shape.get('effects'), op)
        if kind in CREATE_EFFECT_TYPES:
            _verify_created_effect(patch, shape, op, receipt)
        if kind in {'text.create_frame', 'text.create_artistic'}:
            _verify_created_text(shape, op, receipt, writes)


def verify_final(patch: Patch):
    last_bitmap = {receipt['shape_id']: receipt['bitmap_after'] for op, receipt in patch.pairs()
                   if op['op'] in BITMAP_OPERATION_NAMES}
    verify_flow(patch)
    _verify_fills(patch)
    _verify_bitmaps(patch, last_bitmap)
    writes = _verify_final_intent(patch.previous, patch.current, patch.after.get('canvas', {}),
                                  patch.operations, patch.results, patch.before.get('reference_point'))
    _verify_text(patch)
    _verify_operations(patch, writes)
