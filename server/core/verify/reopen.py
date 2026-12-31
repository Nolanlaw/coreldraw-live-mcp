"""Normalize process-local identities and observed CorelDRAW reload differences."""
from copy import deepcopy
import math
import unicodedata

from .delta import differences


def empty_cjk_refill_character_unchanged(before, after):
    """v21 resolves only dormant Latin face metadata when refilling CJK text.

    The native font-method probe reproduces the same technology/version change
    with Text, InsertAfterWide and ReplaceWide. Keep the actual glyph face and
    every other root property strict, including dormant family/charset/style.
    """
    text = after.get('text', '')
    if (before.get('native_type') != 6 or after.get('native_type') != 6
            or before.get('text') != '' or before.get('text_runs') != []
            or not text or any(ord(ch) > 0xffff or not unicodedata.name(ch, '').startswith(
                ('CJK UNIFIED IDEOGRAPH', 'CJK COMPATIBILITY IDEOGRAPH')) for ch in text)
            or before.get('text_style') != after.get('text_style')):
        return False
    old = before.get('native_styles', {}).get('character')
    new = after.get('native_styles', {}).get('character')
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    wanted = old.get('farEast')
    style = before.get('text_style', {})
    if not isinstance(wanted, dict) or not wanted or not style.get('Font'):
        return False
    if not _matches_refill_runs(after.get('text_runs', []), text, style, wanted):
        return False
    old, new = deepcopy(old), deepcopy(new)
    for value in (old, new):
        face = value.get('latin')
        if not isinstance(face, dict):
            return False
        for field in ('technology', 'version'):
            face.pop(field, None)
    return old == new


def _matches_refill_runs(runs, text, style, wanted):
    cursor = 0
    for row in runs:
        value = row.get('Text', '')
        if (not value or row.get('Start') != cursor or row.get('Length') != len(value)
                or text[cursor:cursor + len(value)] != value
                or any(row.get(k) != style.get(k) for k in ('Font', 'Size', 'Bold', 'Italic'))
                or str(row.get('CharSet')) != str(wanted.get('charset'))):
            return False
        actual = row.get('native_styles', {}).get('character', {}).get('farEast', {})
        if any(actual.get(k) != v for k, v in wanted.items()):
            return False
        cursor += len(value)
    return cursor == len(text)


def _pages(state):
    return state['pages'] if isinstance(state.get('pages'), list) else [state]


def _dimension_ids(shapes):
    roots = {s['shape_id'] for s in shapes if s.get('native_type') == 14}
    ids = {}
    for root in roots:
        descendants = (s for s in shapes if root in s['parent_path'])
        for number, shape in enumerate(descendants):
            ids[shape['shape_id']] = f'dimension:{root}:part:{number}'
    return ids


def _rebind_dimension(dim, points, ids):
    dim['label_id'] = ids.get(dim['label_id'], dim['label_id'])
    for point in points.values():
        point['shape_id'] = ids.get(point['shape_id'], point['shape_id'])


def canonical_dimension_parts(state):
    """Rebind only native-generated dimension descendants, keeping real content.

    v21 redo may recreate a slanted dimension's generated curve with a new
    StaticID. Root, independent label, source and all user-authored IDs stay
    strict; every part's order, hierarchy, complete geometry and style stay
    compared. Raw inspection continues to return the current native IDs.
    """
    if not any(s.get('native_type') == 14 for page in _pages(state) for s in page.get('shapes', [])):
        return state
    result = deepcopy(state)
    for page in _pages(result):
        shapes = page.get('shapes', [])
        ids = _dimension_ids(shapes)
        for shape in shapes:
            shape['shape_id'] = ids.get(shape['shape_id'], shape['shape_id'])
            shape['parent_path'] = [ids.get(key, key) for key in shape['parent_path']]
            if 'dimension' in shape:
                dim = shape['dimension']
                _rebind_dimension(dim, dim.get('points', {}), ids)
            connection = shape.get('connection', {})
            for key in ('source_id', 'target_id'):
                if key in connection:
                    connection[key] = ids.get(connection[key], connection[key])
    return result


def _align_tick(a, b):
    if (isinstance(a, (int, float)) and not isinstance(a, bool)
            and isinstance(b, (int, float)) and not isinstance(b, bool)):
        return a if math.isfinite(a) and math.isfinite(b) and abs(a - b) <= 0.00010000001 else b
    if isinstance(a, (list, tuple)) and isinstance(b, type(a)) and len(a) == len(b):
        return type(b)(_align_tick(x, y) for x, y in zip(a, b))
    return b


def _align_fields(old, new, keys):
    for key in keys:
        if key in old and key in new:
            new[key] = _align_tick(old[key], new[key])


def _align_paths(old, new):
    if not isinstance(old, list) or not isinstance(new, list):
        return
    for left, right in zip(old, new):
        _align_fields(left, right, ('nodes',))
        for a, b in zip(left.get('segments', []), right.get('segments', [])):
            _align_fields(a, b, ('StartingControlPoint', 'EndingControlPoint'))


def _align_dimensions(old_shapes, new_shapes):
    roots = {s['shape_id'] for s in old_shapes if s.get('native_type') == 14}
    labels = {s['dimension']['label_id'] for s in old_shapes
              if s.get('native_type') == 14 and 'dimension' in s}
    old_by_id = {s['shape_id']: s for s in old_shapes}
    for shape in new_shapes:
        sid = shape['shape_id']
        old = old_by_id.get(sid)
        if old is None:
            continue
        generated = roots.intersection(old.get('parent_path', []))
        if generated or sid in roots or sid in labels:
            bounds = old.get('bounds', {})
            _align_fields(bounds, shape.get('bounds', {}), bounds)
        if sid in roots and 'dimension' in shape:
            _align_fields(old.get('dimension', {}), shape['dimension'], ('label_anchor_mm',))
        if generated:
            _align_paths(old.get('curve'), shape.get('curve'))


def dimension_restoration_differences(before, after):
    """Compare restored content, allowing one observed v21 derived grid tick.

    This is only an undo/redo restoration rule, never the external-edit guard.
    Sources, references, text, formatting, node/segment types, hierarchy and
    all ordinary geometry remain exact. Dimension-generated full node/control
    coordinates and dimension/label bounds/anchor may differ by 0.0001mm.
    A compact digest cannot qualify for this rule: full coordinates are needed.
    """
    left = deepcopy(canonical_dimension_parts(before))
    right = deepcopy(canonical_dimension_parts(after))
    for old_page, new_page in zip(_pages(left), _pages(right)):
        _align_dimensions(old_page.get('shapes', []), new_page.get('shapes', []))
    return differences(left, right)


def _latin(ch):
    # Native angle labels use the Latin face for the degree sign.
    return ord(ch) < 128 or ch == '\N{DEGREE SIGN}' or unicodedata.name(ch, '').startswith('GREEK ')


def _cjk(ch):
    return ch.isspace() or 0x3400 <= ord(ch) <= 0x9fff or 0x20000 <= ord(ch) <= 0x323af


def _used_faces(row):
    text = row.get('Text', '')
    if text.isascii() or (text and all(_latin(ch) for ch in text)):
        return {'latin'}
    if text and all(_cjk(ch) for ch in text):
        return {'farEast'}
    if (text and row.get('native_styles', {}).get('paragraph', {}).get('RTL') in (0, '0', False)
            and all(_latin(ch) or _cjk(ch) for ch in text)):
        return {'latin', 'farEast'}
    return {'latin', 'farEast', 'RTL'}


def _drop_descriptor(face):
    for key in ('font', 'charset', 'technology', 'version'):
        face.pop(key, None)


def _normalize_text(shape):
    # Only these two unused secondary whites on empty uniform text fail to persist.
    styles = shape.get('native_styles', {})
    fill = styles.get('fill', {})
    default_whites = {
        'CMYK,USER,0,0,0,0,100,00000000-0000-0000-0000-000000000000',
        'RGB255,USER,255,255,255,100,00000000-0000-0000-0000-000000000000',
    }
    if (shape.get('native_type') == 6 and shape.get('text') == '' and not shape['text_runs']
            and str(fill.get('type')) == '1' and fill.get('secondaryColor') in default_whites):
        fill['secondaryColor'] = 'v21_nonpersistent_empty_uniform_secondary_white'
    # The root descriptors resolve on reload. Preserve each used face on the actual runs.
    for script in ('latin', 'farEast', 'RTL'):
        _drop_descriptor(styles.get('character', {}).get(script, {}))
    for row in shape['text_runs']:
        used = _used_faces(row)
        faces = row.get('native_styles', {}).get('character', {})
        for script in ('latin', 'farEast', 'RTL'):
            values = faces.get(script, {})
            values.pop('fontdoc', None)
            if script not in used:
                _drop_descriptor(values)


def _rebind_table(table, ids):
    for cell in table['cells']:
        for key in ('cell_shape_id', 'text_shape_id'):
            if key in cell:
                cell[key] = ids.get(cell[key], cell[key])
        if 'placed_shape_ids' in cell:
            cell['placed_shape_ids'] = [ids.get(key, key) for key in cell['placed_shape_ids']]


def _rebind_effect(effect, ids):
    if 'controller_shape_ids' in effect:
        effect['controller_shape_ids'] = [ids.get(i, i) for i in effect['controller_shape_ids']]
    for relationship in effect.get('text_path_controls', []):
        for key in ('text_shape_id', 'path_shape_id'):
            if key in relationship:
                relationship[key] = ids.get(relationship[key], relationship[key])
    for part in effect.values():
        if not isinstance(part, dict):
            continue
        for key in part:
            if key.endswith('_id'):
                part[key] = ids.get(part[key], part[key])
            if key == 'frozen_child_ids':
                part[key] = [ids.get(i, i) for i in part[key]]


def _rebind_shape(shape, ids, global_ids, master_ids):
    if shape['shape_id'] in master_ids:
        # Independent copies cannot masquerade as a shared master object.
        shape['master_shape_ref'] = master_ids[shape['shape_id']]
    shape['shape_id'] = ids[shape['shape_id']]
    shape['parent_path'] = [ids.get(key, key) for key in shape['parent_path']]
    if 'text_runs' in shape:
        _normalize_text(shape)
    if 'connection' in shape:
        connection = shape['connection']
        for key in ('source_id', 'target_id'):
            connection[key] = ids.get(connection[key], connection[key])
    if 'text_flow' in shape:
        flow = shape['text_flow']
        for key in ('shape_id', 'next_shape_id', 'previous_shape_id'):
            flow[key] = ids.get(flow[key], flow[key])
        flow['chain_shape_ids'] = [ids.get(key, key) for key in flow['chain_shape_ids']]
    if 'table' in shape:
        _rebind_table(shape['table'], ids)
    if 'dimension' in shape:
        dim = shape['dimension']
        _rebind_dimension(dim, dim['points'], ids)
    if 'clone' in shape:
        clone = shape['clone']
        parent = clone['parent_id']
        clone['parent_id'] = ids.get(parent, global_ids.get(parent, parent))
        clone['child_ids'] = [ids.get(key, global_ids.get(key, key)) for key in clone['child_ids']]
    for effect in shape.get('effects', []):
        _rebind_effect(effect, ids)


def _normalize_symbols(definitions, global_ids):
    for definition in definitions:
        for key in ('instances', 'instance_ids'):
            definition[key] = [global_ids.get(value, value) for value in definition[key]]
        if definition.get('definition_shapes') is not None:
            # Unused masters have no page instance but retain full protected content.
            page = {'canvas': {'native_units_to_mm': 1}, 'shapes': definition['definition_shapes']}
            content = {'pages': [page], 'origin': [0, 0], 'unit': 3}
            definition['definition_shapes'] = reopened_content(content)['pages'][0]['shapes']


def reopened_content(state):
    """Compare page/object structure while explicitly rebinding StaticIDs.

    Shape order, names (including duplicate names), type, hierarchy, text,
    geometry, styles and layers remain part of the comparison.
    """
    state = deepcopy(state)
    factor = state["pages"][0]["canvas"]["native_units_to_mm"] if state["pages"] else 1
    state["origin"] = [round(float(value) * factor, 5) for value in state["origin"]]
    # Document.Unit is the COM caller's numeric unit. Corel opens a new COM
    # document with its default unit, independently of the saved ruler units.
    # Compare physical content in millimetres and retain the actual ruler units.
    state["unit"] = "canonical_mm"
    global_ids = {shape['shape_id']: f'page:{pi}:object:{si}'
                  for pi, page in enumerate(state['pages']) for si, shape in enumerate(page['shapes'])}
    master = state.get('master_page')
    master_ids = {shape['shape_id']: f'master:object:{i}'
                  for i, shape in enumerate(master.get('shapes', []))} if master else {}
    if master is not None:
        content = {'pages': [master], 'origin': [0, 0], 'unit': state.get('unit', 3)}
        state['master_page'] = reopened_content(content)['pages'][0]
    _normalize_symbols(state.get('symbol_library', []), global_ids)
    for page in state['pages']:
        if 'master_shape_ids' in page:
            page['master_shape_ids'] = [master_ids.get(sid, global_ids.get(sid, sid))
                                        for sid in page['master_shape_ids']]
        for key in ('native_page_left', 'native_page_top', 'native_units_to_mm'):
            page['canvas'].pop(key, None)
        ids = {shape['shape_id']: f'object:{index}' for index, shape in enumerate(page['shapes'])}
        for shape in page['shapes']:
            _rebind_shape(shape, ids, global_ids, master_ids)
    return state
