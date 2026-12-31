"""Prove subtree changes and the resulting layer, parent and connector updates."""
from core.bitmaps import verify_monochrome_paint
from core.clone_verification import clone_patch_permissions
from .proofs import Patch


def _delete(patch, sid, receipt):
    previous = patch.previous
    removed = {sid} | {key for key, shape in previous.items() if sid in shape.get("parent_path", ())}
    if 'dimension' in previous.get(sid, {}):
        removed.add(previous[sid]['dimension']['label_id'])
    if 'deleted_ids' in receipt and set(receipt['deleted_ids']) != removed:
        raise RuntimeError("PRESERVATION_FAILED: deletion receipt differs from target subtree")
    patch.expected_deleted.update(removed)


def _check_monochrome(patch, sid, index):
    if sid not in patch.previous or sid not in patch.current:
        return
    paint_writes = {'fill.set_rgb', 'fill.set_cmyk', 'fill.remove', 'fill.set_gradient',
                    'outline.set', 'bitmap.convert_mode'}
    if any(later.get('shape_id') == sid and following['op'] in paint_writes
           for following, later in zip(patch.operations[index + 1:], patch.results[index + 1:])):
        return
    old, new = patch.previous[sid], patch.current[sid]
    paint_before = {**new, **{field: old[field] for field in ('fill', 'outline')}}
    paint_before['native_styles'] = {
        **new.get('native_styles', {}),
        **{field: old.get('native_styles', {}).get(field, {}) for field in ('fill', 'outline')},
    }
    verify_monochrome_paint(paint_before, new)


def _ungroup(patch, sid, recursive):
    removed = {sid}
    if recursive:
        removed.update(key for key, s in patch.previous.items()
                       if sid in s['parent_path'] and s['native_type'] == 7)
    patch.expected_deleted.update(removed)
    for key, shape in patch.previous.items():
        if sid in shape['parent_path'] and key not in removed:
            patch.allow(key, {'parent_path'})
            wanted = [p for p in shape['parent_path'] if p not in removed]
            if patch.current.get(key, {}).get('parent_path') != wanted:
                raise RuntimeError('READBACK_FAILED: ungrouped parent path differs')


def _powerclip_add(patch, sid, container_id):
    if container_id not in patch.previous:
        container_id = next(k for k, s in patch.previous.items() if s['name'] == container_id)
    for key, shape in patch.previous.items():
        if key == sid or sid in shape['parent_path']:
            patch.allow(key, {'parent_path'})
            wanted = [container_id, 'powerclip', *shape['parent_path']]
            if patch.current.get(key, {}).get('parent_path') != wanted:
                raise RuntimeError('READBACK_FAILED: PowerClip content parent differs')


def _powerclip_extract(patch, sid):
    prefix = [*patch.previous[sid]['parent_path'], sid, 'powerclip']
    for key, shape in patch.previous.items():
        path = shape['parent_path']
        if path[:len(prefix)] == prefix:
            patch.allow(key, {'parent_path'})
            if patch.current.get(key, {}).get('parent_path') != path[len(prefix):]:
                raise RuntimeError('READBACK_FAILED: extracted parent path differs')


def verify_target(patch: Patch, index, op, receipt, fields):
    kind, sid = op['op'], receipt.get('shape_id')
    if kind == 'shape.delete':
        _delete(patch, sid, receipt)
    if sid:
        patch.allow(sid, fields)
        if kind == 'bitmap.convert_mode' and op['mode'] == 'black_white':
            patch.allow(sid, {'fill', 'outline'})
            _check_monochrome(patch, sid, index)
        if kind == 'text.set_style' and any(k in op for k in (
                'alignment', 'character_spacing', 'word_spacing', 'line_spacing')):
            patch.allow(sid, {'paragraph_style'})
    if kind == 'shape.group':
        for target in op['shape_ids']:
            key = target if target in patch.previous else next(
                (k for k, s in patch.previous.items() if s['name'] == target), target)
            patch.allow(key, {'parent_path', 'layer'})
    elif kind == 'shape.ungroup':
        _ungroup(patch, sid, op['recursive'])
    elif kind == 'powerclip.add':
        _powerclip_add(patch, sid, op['container_id'])
    elif kind == 'powerclip.extract':
        _powerclip_extract(patch, sid)


def _moved_layers(patch):
    # Moving a group changes the layer of its nested children as a consequence,
    # while keeping their hierarchy and all other fields protected.
    moved_layers = {}
    for op, receipt in patch.pairs():
        sid = receipt.get('shape_id')
        if op['op'] == 'shape.move_to_layer' and sid:
            moved_layers[sid] = op['layer']
    for sid, layer in list(moved_layers.items()):
        if 'layer' in patch.permissions.get(sid, set()):
            for key, item in patch.previous.items():
                if sid in item.get('parent_path', []):
                    patch.allow(key, {'layer'})
                    moved_layers.setdefault(key, layer)
    for sid, layer in moved_layers.items():
        if sid in patch.current and patch.current[sid].get('layer') != layer:
            raise RuntimeError(f"READBACK_FAILED: destination layer differs for {sid}")
    if moved_layers and all(op['op'] in {'shape.move_to_layer', 'layer.create'} for op in patch.operations):
        before_order = [s['shape_id'] for s in patch.before['shapes'] if s['shape_id'] not in moved_layers]
        after_order = [s['shape_id'] for s in patch.after['shapes'] if s['shape_id'] not in moved_layers]
        if before_order != after_order:
            raise RuntimeError("PRESERVATION_FAILED: relative order of unmoved objects changed")


def _contained_translation(patch):
    for op, receipt in patch.pairs():
        sid = receipt.get('shape_id')
        if op['op'] not in {'shape.move', 'shape.align'} or sid not in patch.previous or sid not in patch.current:
            continue
        old, new = patch.previous[sid]['bounds'], patch.current[sid]['bounds']
        for key, shape in patch.previous.items():
            if sid not in shape.get('parent_path', ()) or key not in patch.current:
                continue
            dx, dy = new['x'] - old['x'], new['y'] - old['y']
            patch.allow(key, {'bounds', 'curve', 'display_curve', 'native_shape'})
            box = shape['bounds']
            expected = {**box, 'x': box['x'] + dx, 'y': box['y'] + dy}
            if any(abs(patch.current[key]['bounds'][k] - v) > 0.001 for k, v in expected.items()):
                raise RuntimeError('READBACK_FAILED: contained object translation differs')


def _connectors(patch):
    for key, shape in patch.previous.items():
        relation = shape.get('connection', {})
        endpoints = relation.get('source_id'), relation.get('target_id')
        if any(target in patch.permissions for target in endpoints if target):
            patch.allow(key, {'bounds', 'connection'})
            if relation and patch.current.get(key, {}).get('connection'):
                for field in ('source_id', 'target_id'):
                    if relation[field] != patch.current[key]['connection'][field]:
                        raise RuntimeError("PRESERVATION_FAILED: connector relationship changed")


def expand_hierarchy(patch: Patch):
    patch.include(clone_patch_permissions(patch.previous, patch.current, patch.operations, patch.results))
    _moved_layers(patch)
    for key in list(patch.permissions):
        for ancestor in patch.previous.get(key, {}).get('parent_path', []):
            if ancestor in patch.previous:
                patch.allow(ancestor, {'bounds'})
    _contained_translation(patch)
    _connectors(patch)
