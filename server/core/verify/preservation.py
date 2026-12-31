"""Account for graph changes and enforce the intersection with the caller's limits."""
from core.dimensions import verify_dimension_graph
from core.layout_verification import verify_page_layout
from core.style_paint import style_field
from .delta import differences
from .proofs import Patch
from .reopen import empty_cjk_refill_character_unchanged
from .targets import _restrict_permissions


def _dimension_scopes(patch, edits):
    scopes = set()
    previous, current = patch.previous, patch.current
    for root in previous.keys() & current.keys():
        if root in patch.detached_dimensions or 'dimension' not in previous[root]:
            continue
        dim = previous[root]['dimension']
        related = {root, dim['label_id'], *(p['shape_id'] for p in dim['points'].values())}
        authorized = root in edits or any(
            patch.permissions.get(key, set()) & {'bounds', 'curve', 'native_shape', 'text_style', 'text'}
            for sid in related for key in [sid, *previous.get(sid, {}).get('parent_path', [])])
        if not authorized:
            continue
        scopes.add(root)
        old_children = {key for key, s in previous.items() if root in s['parent_path']}
        new_children = {key for key, s in current.items() if root in s['parent_path']}
        patch.expected_new.update(new_children - old_children)
        patch.expected_deleted.update(old_children - new_children)
        for key in old_children & new_children:
            patch.allow(key, {'bounds', 'curve', 'node_count', 'rotation_degrees', 'display_curve'})
        patch.allow(root, {'bounds', 'display_curve'})
    return scopes


def _net_changes(patch):
    net_new = patch.expected_new - patch.expected_deleted
    net_deleted = patch.expected_deleted - patch.expected_new
    if patch.current.keys() - patch.original_ids != net_new:
        raise RuntimeError("PRESERVATION_FAILED: unexpected object creation")
    if patch.original_ids - patch.current.keys() != net_deleted:
        raise RuntimeError("PRESERVATION_FAILED: unexpected object deletion")
    return net_new, net_deleted


def _siblings(state, target):
    return [s['shape_id'] for s in state['shapes']
            if s['parent_path'] == target['parent_path'] and s['layer'] == target['layer']]


def _order_index(op, previous, expected, old_index):
    position = op['position']
    if position == 'front':
        return 0
    if position == 'back':
        return len(expected)
    if position == 'forward':
        return max(0, old_index - 1)
    if position == 'backward':
        return min(len(expected), old_index + 1)
    reference = op['reference_id']
    if reference not in previous:
        reference = next(k for k, s in previous.items() if s['name'] == reference)
    return expected.index(reference) + (position == 'behind')


def _check_order(patch):
    for op, receipt in patch.pairs():
        if op['op'] != 'shape.order':
            continue
        sid = receipt['shape_id']
        target = patch.previous[sid]
        expected = _siblings(patch.before, target)
        old_index = expected.index(sid)
        expected.remove(sid)
        expected.insert(_order_index(op, patch.previous, expected, old_index), sid)
        if _siblings(patch.after, target) != expected:
            raise RuntimeError('READBACK_FAILED: requested object order differs')
        if ([s['shape_id'] for s in patch.before['shapes'] if s['shape_id'] != sid]
                != [s['shape_id'] for s in patch.after['shapes'] if s['shape_id'] != sid]):
            raise RuntimeError('PRESERVATION_FAILED: relative order of unmoved objects changed')


def _check_dimensions(patch, edits, scopes):
    previous, current = patch.previous, patch.current
    for key in previous.keys() & current.keys():
        if key in patch.detached_dimensions or 'dimension' not in previous[key]:
            continue
        old, new = previous[key]['dimension'], current[key].get('dimension')
        if new is None:
            raise RuntimeError('PRESERVATION_FAILED: native dimension state disappeared')
        if old != new or key in edits:
            if key not in scopes:
                raise RuntimeError('PRESERVATION_FAILED: unrequested dimension reflow')
            label = old['label_id']
            verify_dimension_graph(old, new, previous[label], current[label], edits.get(key), previous, current)
            patch.allow(key, {'dimension', 'bounds', 'display_curve'})
            patch.allow(label, {'text', 'text_runs', 'bounds', 'rotation_degrees', 'text_flow',
                                'text_overflow', 'text_style'})


def _changed_keys(old, new):
    return {name for name in old.keys() | new.keys() if old.get(name) != new.get(name)}


def _check_styles(key, old, new, fields, refills):
    left, right = old.get('native_styles', {}), new.get('native_styles', {})
    forbidden = {name for name in _changed_keys(left, right) if style_field(name) not in fields}
    if ('character' in forbidden and key in refills
            and empty_cjk_refill_character_unchanged(old, new)):
        forbidden.remove('character')
    if forbidden:
        details = {name: differences(left.get(name), right.get(name))[:3] for name in sorted(forbidden)}
        raise RuntimeError(f'PRESERVATION_FAILED: object {key} changed native styles {details}')


def _check_fields(patch):
    refills = {r.get('shape_id') for op, r in patch.pairs() if op['op'] == 'text.set_content'}
    changes = []
    for key in patch.previous.keys() & patch.current.keys():
        old, new = patch.previous[key], patch.current[key]
        bitmap_changes = _changed_keys(old.get('bitmap', {}), new.get('bitmap', {}))
        forbidden = bitmap_changes - patch.bitmap_permissions.get(key, set())
        if forbidden:
            raise RuntimeError(f'PRESERVATION_FAILED: object {key} changed protected bitmap fields {sorted(forbidden)}')
        fields = patch.permissions.get(key, set())
        _check_styles(key, old, new, fields, refills)
        changed = _changed_keys(old, new) - {'native_styles'}
        disallowed = changed - fields
        if disallowed:
            detail = {field: {'before': old.get(field), 'after': new.get(field)} for field in sorted(disallowed)}
            raise RuntimeError(f"PRESERVATION_FAILED: object {key} changed protected fields {detail}")
        if changed:
            changes.append({"shape_id": key, "properties": sorted(changed)})
    return changes


def verify_preservation(patch: Patch):
    for field in ('canvas', 'native_unit', 'reference_point', 'color_context'):
        if patch.before.get(field) != patch.after.get(field):
            raise RuntimeError(f"PRESERVATION_FAILED: document/page setting changed: {field}")
    verify_page_layout(patch.before, patch.after, patch.operations)
    edits = {r['shape_id']: op for op, r in patch.pairs() if op['op'] == 'dimension.set_options'}
    scopes = _dimension_scopes(patch, edits)
    net_new, net_deleted = _net_changes(patch)
    _check_order(patch)
    _check_dimensions(patch, edits, scopes)
    # Intersect last so no derived permission can escape the caller's limits.
    _restrict_permissions(patch.explicit, patch.permissions, net_new, net_deleted, patch.final_id)
    changes = _check_fields(patch)
    return {"protected_objects_unchanged": True, "changed": changes,
            "created": sorted(net_new), "deleted": sorted(net_deleted)}
