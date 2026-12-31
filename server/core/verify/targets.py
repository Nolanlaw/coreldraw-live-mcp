"""Receipt validation, binding against the original graph and explicit limits."""
from core.artistic_media import ARTISTIC_CREATE
from core.bitmaps import BITMAP_OPERATION_NAMES
from core.text_flow import TEXT_FLOW_OP_NAMES


_TRANSFORMS = {'shape.move', 'shape.resize', 'shape.set_bounds', 'shape.rotate',
               'shape.flip', 'shape.skew', 'shape.align'}
_BITMAP_FRAME = {'source_frame', 'crop_curve', 'dpi_x', 'dpi_y'}


def verify_reflow_frame_paint(before, after):
    """A frame's first ink may change when existing differently styled text flows in."""
    from core.text_flow import same_rich_text
    if (before.get('text') != after.get('text')
            or not same_rich_text(before.get('text_runs', []), after.get('text_runs', []))):
        raise RuntimeError('PRESERVATION_FAILED: reflow changed story text or actual character formats')
    flow = after['text_flow']
    interval = flow.get('frame_interval_utf16')
    if not interval or interval['count'] <= 0:
        raise RuntimeError('READBACK_FAILED: reflow paint lacks an allocated native frame interval')
    start, count = interval['start'], interval['count']
    raw = after['text'].encode('utf-16-le')
    if (start < 0 or count < 0 or (start + count) * 2 > len(raw)
            or raw[start * 2:(start + count) * 2].decode('utf-16-le') != flow['frame_text']):
        raise RuntimeError('READBACK_FAILED: reflow frame allocation differs from its story interval')
    row = next((r for r in after['text_runs'] if r['Start'] <= start < r['Start'] + r['Length']), None)
    if row is None:
        raise RuntimeError('READBACK_FAILED: allocated frame glyph has no protected native run')
    actual = row.get('native_styles', {}).get('character', {})
    for paint in ('fill', 'outline'):
        if paint not in actual or after.get('native_styles', {}).get(paint) != actual[paint]:
            raise RuntimeError('PRESERVATION_FAILED: derived frame ' + paint + ' differs from actual allocated glyph')


def _verify_code_part(part, proof, sid, layer, number):
    rgb = [255, 255, 255] if number == 0 else [0, 0, 0]
    color = part.get('fill', {}).get('color', {})
    if (part['native_type'] != 3 or part['parent_path'] != [sid] or part['layer'] != layer
            or part.get('curve') != proof['curve'] or part.get('node_count') != proof['node_count']
            or proof.get('rgb') != rgb or part.get('fill', {}).get('type') != 1
            or [color.get(k) for k in ('RGBRed', 'RGBGreen', 'RGBBlue')] != rgb
            or part.get('outline', {}).get('type') != 0):
        raise RuntimeError('READBACK_FAILED: code module geometry or paint differs')


def verify_created_code(current, op, receipt):
    """Bind the verified complete module geometry to the transaction snapshot."""
    from core.codes import code_geometry
    geometry = code_geometry(op)
    expected = {k: v for k, v in geometry.items() if k != 'black_rectangles'}
    count = len(geometry['black_rectangles'])
    if receipt.get('code_geometry') != expected or receipt.get('rectangle_count') != count:
        raise RuntimeError('READBACK_FAILED: encoded code data or pattern differs')
    sid = receipt['shape_id']
    root = current[sid]
    parts = receipt.get('code_parts', [])
    children = {key for key, value in current.items() if sid in value['parent_path']}
    if (root['native_type'] != 7 or children != {p['shape_id'] for p in parts}
            or set(receipt.get('created_ids', [])) != {sid, *children}):
        raise RuntimeError('READBACK_FAILED: code group content differs')
    expected_nodes = [4] + [4 * min(90, count - i) for i in range(0, count, 90)]
    if [p.get('node_count') for p in parts] != expected_nodes:
        raise RuntimeError('READBACK_FAILED: code geometry is incomplete')
    for number,proof in enumerate(parts):
        _verify_code_part(current[proof['shape_id']], proof, sid, root['layer'], number)
    bounds = {'x': op['x'], 'y': op['y'], 'width': geometry['width_mm'], 'height': geometry['height_mm']}
    if any(abs(root['bounds'][key] - value) > 0.00011 for key, value in bounds.items()):
        raise RuntimeError('READBACK_FAILED: code physical bounds differ')


def _validate_patch_inputs(operations, results, allowed_changes):
    if not isinstance(results, (list, tuple)) or len(results) != len(operations):
        raise RuntimeError("READBACK_FAILED: receipt count does not match operation count")
    for index, (op, receipt) in enumerate(zip(operations, results)):
        if (not isinstance(receipt, dict)
                or ('op' in receipt and receipt['op'] != op['op'])
                or ('index' in receipt and (type(receipt['index']) is not int or receipt['index'] != index))):
            raise RuntimeError(f"READBACK_FAILED: invalid operation receipt at index {index}")
        if op['op'].startswith(('shape.', 'curve.', 'fill.', 'outline.', 'transparency.', 'text.',
                                 'bitmap.', 'effect.', 'symbol.', 'dimension.', 'connector.', 'powerclip.',
                                 'table.', 'clone.', 'artistic_media.')):
            if not isinstance(receipt.get('shape_id'), str) or not receipt['shape_id'].strip():
                raise RuntimeError(f"READBACK_FAILED: missing receipt shape_id at index {index}")
    return _explicit_fields(allowed_changes)


def _explicit_fields(allowed_changes):
    if allowed_changes is None:
        return None
    if not isinstance(allowed_changes, list):
        raise ValueError('allowed_changes must be a list')
    explicit = {}
    for item in allowed_changes:
        if (not isinstance(item, dict) or set(item) != {'object_id', 'properties'}
                or not isinstance(item['object_id'], str) or not item['object_id'].strip()
                or not isinstance(item['properties'], (list, set))
                or any(not isinstance(p, str) or not p.strip() for p in item['properties'])):
            raise ValueError('allowed_changes requires object_id and properties of nonempty strings')
        explicit.setdefault(item['object_id'], set()).update(
            'bounds' if p == 'text_bounds' else p for p in item['properties'])
    return explicit


def _resolve_id(shapes, target):
    if target in shapes:
        return target
    matches = [key for key, shape in shapes.items() if shape.get('name') == target]
    if len(matches) != 1:
        raise RuntimeError(f'PRESERVATION_FAILED: missing or ambiguous operation target {target!r}')
    return matches[0]


def _creates_shape(kind):
    return (kind.startswith(('shape.create_', 'text.create_', 'dimension.create_'))
            or kind in {'shape.group', 'shape.boolean', 'shape.duplicate', 'shape.step_repeat',
                        'bitmap.import', 'bitmap.trace', 'connector.create', 'symbol.define',
                        'symbol.create_instance', 'table.create', ARTISTIC_CREATE})


def _check_selector(known, replacements, op, row):
    kind = op['op']
    actual = row.get('source_id') if kind == 'symbol.define' else (row.get('replaced_source_id') or row.get('shape_id'))
    for key in ('shape_id', 'target'):
        if not op.get(key):
            continue
        expected = op[key] if key == 'shape_id' else _resolve_id(known, op[key])
        while expected in replacements:
            expected = replacements[expected]
        if actual != expected:
            raise RuntimeError('PRESERVATION_FAILED: receipt identity differs from operation target')


def _check_replacement_scope(known, op, row, selector, replaced, sid):
    removed = {replaced} if replaced is not None else set()
    if op['op'] == 'bitmap.rasterize_vector' and not op.get('retain_source', True):
        source = _resolve_id(known, selector)
        if sid != source:
            removed.add(source)
    if set(row.get('deleted_ids', [])) != removed:
        raise RuntimeError('PRESERVATION_FAILED: receipt deleted unrelated objects')
    if set(row.get('created_ids', [])) - {sid}:
        raise RuntimeError('PRESERVATION_FAILED: unexpected replacement scope')


def _bind_targets(previous, current, operations, results):
    """Bind destructive receipts to the input graph before following replacement IDs."""
    known = dict(previous)
    replacements = {}
    for op, row in zip(operations, results):
        kind, sid = op['op'], row.get('shape_id')
        selector = op.get('shape_id') or op.get('target')
        replaced = row.get('replaced_source_id')
        if replaced is not None and kind not in {'bitmap.convert_mode', 'text.unlink_frame'}:
            raise RuntimeError('PRESERVATION_FAILED: unrequested identity replacement')
        if not selector and (kind in {'shape.delete', 'shape.ungroup', 'symbol.define', 'symbol.detach'}
                             or replaced is not None):
            raise RuntimeError('PRESERVATION_FAILED: missing deletion target')
        if _creates_shape(kind) and sid in known:
            raise RuntimeError('PRESERVATION_FAILED: creation reused an existing identity')
        if selector and kind not in {'shape.duplicate', 'shape.step_repeat', 'shape.create_clone',
                                     'bitmap.trace', 'bitmap.rasterize_vector'}:
            _check_selector(known, replacements, op, row)
        if replaced is not None:
            if replaced not in known or sid in known or replaced in replacements:
                raise RuntimeError('PRESERVATION_FAILED: invalid replacement identities')
            replacements[replaced] = sid
            # Keep the old ID resolvable without duplicating its name in the active graph.
            known[replaced] = {**known[replaced], 'name': None}
        if kind in BITMAP_OPERATION_NAMES | TEXT_FLOW_OP_NAMES:
            _check_replacement_scope(known, op, row, selector, replaced, sid)
        if sid and sid not in known:
            if not (_creates_shape(kind) or kind == 'bitmap.rasterize_vector' or replaced is not None):
                raise RuntimeError('PRESERVATION_FAILED: operation receipt introduced an unrelated object')
            known[sid] = current.get(sid, {'name': op.get('name')})
    return replacements


def _restrict_permissions(explicit, permissions, net_new, net_deleted, final_id):
    if explicit is None:
        return
    for ids, action, label in ((net_new, {'create', 'created', 'creation'}, 'creation'),
                               (net_deleted, {'delete', 'deleted', 'deletion'}, 'deletion')):
        for sid in ids:
            if not action.intersection(explicit.get(sid, ())):
                raise RuntimeError(f'PRESERVATION_FAILED: unauthorized object {label} {sid}')
    final_fields = {}
    for sid, fields in explicit.items():
        final_fields.setdefault(final_id(sid), set()).update(fields)
    for key, fields in permissions.items():
        fields.intersection_update(final_fields.get(key, ()))
