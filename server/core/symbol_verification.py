"""Verify symbol resource changes and the actual content of instance subtrees."""
from copy import deepcopy

from core.symbols import SYMBOL_OP_NAMES


def _require(condition, message):
    if not condition:
        raise RuntimeError('PRESERVATION_FAILED: symbol ' + message)


def _subtree(shapes, root, *, content_only=False):
    prefix = [*shapes[root]['parent_path'], root]
    return [s for s in shapes.values() if (not content_only and s['shape_id'] == root)
            or s['parent_path'][:len(prefix)] == prefix]


def _bind_proof(proof, shapes, parts, prefix):
    expected = deepcopy(parts)
    for shape in expected:
        shape['layer'] = None
        shape['parent_path'] = shape['parent_path'][len(prefix):]
    if proof.get('page_shapes') != expected:
        from core.verification import differences
        _require(False,'native content proof differs from final page state: '+
                 str(differences(expected,proof.get('page_shapes'),limit=5)))


def symbol_patch_permissions(previous, current, operations, results):
    permissions, created, deleted = {}, set(), set()
    for op, row in zip(operations, results):
        kind = op['op']
        if kind not in SYMBOL_OP_NAMES:
            continue
        sid = row['shape_id']
        if kind == 'symbol.define':
            source = row['source_id']
            _require(source in previous and sid in current and sid not in previous,
                     'definition conversion identities differ')
            old = _subtree(previous, source)
            new = _subtree(current, sid, content_only=True)
            _bind_proof(row['symbol_before'], previous, old, previous[source]['parent_path'])
            _bind_proof(row['symbol_after'], current, new, [*current[sid]['parent_path'], sid])
            _require(row['symbol_before']['local_shapes'] == row['symbol_after']['local_shapes'],
                     'definition conversion changed source geometry, text, or style')
            deleted.update(s['shape_id'] for s in old)
            created.update(s['shape_id'] for s in _subtree(current, sid))
            for key in {s['shape_id'] for s in old} & {s['shape_id'] for s in new}:
                permissions.setdefault(key, set()).add('parent_path')
        elif kind == 'symbol.create_instance':
            _require(sid in current and sid not in previous, 'instance identity differs')
            new = _subtree(current, sid, content_only=True)
            _bind_proof(row['symbol_after'], current, new, [*current[sid]['parent_path'], sid])
            created.update(s['shape_id'] for s in _subtree(current, sid))
            for key, value in (('x', op['x_mm']), ('y', op['y_mm'])):
                _require(abs(current[sid]['bounds'][key] - value) <= .00011, 'instance placement differs')
        else:
            _require(sid in previous and sid not in current and previous[sid]['native_type'] == 23,
                     'detached instance identity differs')
            old = _subtree(previous, sid, content_only=True)
            ids = row['detached_ids']
            new = [s for s in current.values() if s['shape_id'] in ids or set(ids).intersection(s['parent_path'])]
            _bind_proof(row['symbol_before'], previous, old, [*previous[sid]['parent_path'], sid])
            _bind_proof(row['symbol_after'], current, new, previous[sid]['parent_path'])
            _require(row['symbol_before']['local_shapes'] == row['symbol_after']['local_shapes'],
                     'detachment changed editable content')
            deleted.add(sid)
            old_ids, new_ids = {s['shape_id'] for s in old}, {s['shape_id'] for s in new}
            deleted.update(old_ids - new_ids)
            created.update(new_ids - old_ids)
            for key in old_ids & new_ids:
                permissions.setdefault(key, set()).add('parent_path')
        if kind != 'symbol.detach':
            root = current[sid]
            canonical_name = row['definition_name']
            _require(canonical_name.strip().casefold() == op['definition_name'].strip().casefold() and
                     root['native_type'] == 23 and root.get('symbol', {}).get('definition_name') == canonical_name,
                     'instance refers to another definition')
            if op.get('name'):
                _require(root['name'] == op['name'], 'requested instance name differs')
    return permissions, created, deleted


def verify_symbol_library(before, after, operations, results):
    """Allow membership changes only for actual page instance additions/removals."""
    old = {d['name']: d for d in before.get('symbol_library', [])}
    new = {d['name']: d for d in after.get('symbol_library', [])}
    definitions = {row['definition_name']: row for op, row in zip(operations, results) if op['op'] == 'symbol.define'}
    _require(new.keys() - old.keys() == definitions.keys() and not old.keys() - new.keys(),
             'unexpected definition creation or deletion')
    def instances(state, name):
        return {s['shape_id'] for page in state['pages'] for s in page['shapes']
                if s.get('symbol', {}).get('definition_name') == name}
    membership = {'instance_count', 'instances', 'instance_ids'}
    for name, current in new.items():
        prior = old.get(name)
        actual = set(current['instance_ids'])
        _require(actual == set(current['instances']) and len(actual) == current['instance_count'],
                 'instance membership is inconsistent')
        if prior is not None:
            expected = (set(prior['instance_ids']) - (instances(before, name) - instances(after, name))) | (
                instances(after, name) - instances(before, name))
            _require(actual == expected, 'instance membership changed outside the page edit')
            _require({k:v for k,v in prior.items() if k not in membership} ==
                     {k:v for k,v in current.items() if k not in membership},
                     'an existing master or its metadata changed')
        else:
            row = definitions[name]
            _require(actual == {row['shape_id']} and not current['linked'] and not current['has_links'],
                     'new definition has unexpected instances or external links')
            _require(current['definition_shapes'] == row['symbol_before']['local_shapes'],
                     'new master differs from its original source')
            op = next(op for op, receipt in zip(operations, results)
                      if op['op'] == 'symbol.define' and receipt['definition_name'] == name)
            _require(current['description'] == op.get('description', ''), 'definition description differs')
    for op, row in zip(operations, results):
        if op['op'] in {'symbol.define', 'symbol.create_instance'}:
            _require(row['symbol_after']['local_shapes'] == new[row['definition_name']]['definition_shapes'],
                     'instance content differs from its master')
