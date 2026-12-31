"""Verify explicit layer scope and protect all non-target page/master content."""
from copy import deepcopy
from math import isfinite


def _fail(message):
    raise RuntimeError('PRESERVATION_FAILED: ' + message)


def _applies(op, scope, bound):
    requested = op.get('scope') or 'page'
    if scope == 'page':
        return bound and requested == 'page'
    if scope == 'master':
        return requested == 'master'
    return requested == 'master' or (bound and requested == 'page_master')


def verify_layer_rows(before, after, operations, *, scope='page', bound=True):
    expected = deepcopy(before)
    created = []
    for op in operations:
        if not op['op'].startswith('layer.') or not _applies(op, scope, bound):
            continue
        kind = op['op']
        if kind == 'layer.create':
            created.append(op['name'])
            continue
        name = op['layer']
        matches = [row for row in expected if row['name'] == name]
        if len(matches) != 1:
            _fail('layer target is missing or ambiguous in its declared scope')
        row = matches[0]
        if kind == 'layer.set_flags':
            for field in ('visible', 'editable', 'printable'):
                if field in op:row[field] = op[field]
        elif kind == 'layer.rename':
            row['name'] = op['name']
        elif kind == 'layer.delete':
            expected.remove(row)
        elif kind == 'layer.order':
            others = [other for other in expected if other is not row and not other.get('special')]
            if not others:continue
            reference = (next(other for other in expected if other['name'] == op['reference_layer'])
                         if op.get('reference_layer') else
                         (others[0] if op['position'] == 'front' else others[-1]))
            expected.remove(row)
            index = expected.index(reference) + (op['position'] in {'below', 'back'})
            expected.insert(index, row)
    actual = []
    found = []
    for row in after:
        if row['name'] not in created:
            actual.append(row)
            continue
        wanted = {'name': row['name'], 'visible': True, 'editable': True, 'printable': True}
        if scope != 'page' or any('master' in row for row in before+after):
            wanted.update(master=scope!='page', special=False)
        if row != wanted:_fail('new layer flags or ownership differ')
        found.append(row['name'])
    if sorted(found) != sorted(created) or actual != expected:
        _fail('layer membership, order or unrequested flags changed')


def verify_background(before, after, operations):
    changes = [op for op in operations if op['op'] == 'document.set_background']
    if not changes:
        if before != after:_fail('unrequested page background change')
        return
    op = changes[-1]
    if not isinstance(after, dict) or after.get('mode') != (1 if op['mode'] == 'solid' else 0):
        _fail('requested background type differs')
    flag = op.get('print_export', before.get('print_export'))
    if after.get('print_export') != flag:_fail('background print/export setting differs')
    if op['mode'] == 'solid':
        fields = str(after.get('color', '')).split(',')
        if len(fields) < 5 or fields[0] != 'RGB255' or fields[2:5] != [str(v) for v in op['color_rgb']]:
            _fail('requested background RGB differs')


def verify_page_layout(before, after, operations, *, bound=True):
    if 'all_layers' in before or 'all_layers' in after:
        if 'all_layers' not in before or 'all_layers' not in after:_fail('complete layer stack coverage disappeared')
        verify_all_layer_rows(before['all_layers'],after['all_layers'],operations,bound=bound)
        for key,master in (('layers',False),('master_layers',True)):
            if after.get(key,[])!=[row for row in after['all_layers'] if bool(row['master'])==master]:
                _fail('page layer subset differs from the complete native stack')
    else:
        verify_layer_rows(before.get('layers', []), after.get('layers', []), operations, bound=bound)
        verify_layer_rows(before.get('master_layers', []), after.get('master_layers', []), operations,
                          scope='page_master', bound=bound)
    verify_background(before.get('background'), after.get('background'), operations)
    if 'all_layers' in after and any(op['op']=='layer.order' for op in operations):
        master_ids=set(before.get('master_shape_ids',[]))
        expected=[shape['shape_id'] for layer in after['all_layers']
                  for shape in before['shapes'] if shape['layer']==layer['name']
                  and (shape['shape_id'] in master_ids)==bool(layer['master'])]
        if expected!=[shape['shape_id'] for shape in after['shapes']]:
            _fail('layer stacking changed object order within a layer or differs from the native stack')


def verify_all_layer_rows(before,after,operations,*,bound):
    expected=deepcopy(before);created=[]
    def target(name,scope):
        matches=[row for row in expected if row['name']==name and bool(row['master'])==(scope!='page')]
        if len(matches)!=1:_fail('complete stack layer target is missing or ambiguous')
        return matches[0]
    for op in operations:
        if not op['op'].startswith('layer.'):continue
        scope=op.get('scope') or 'page'
        if scope!='master' and not bound:continue
        kind=op['op']
        if kind=='layer.create':
            created.append((op['name'],scope!='page'));continue
        row=target(op['layer'],scope)
        if kind=='layer.rename':row['name']=op['name']
        elif kind=='layer.delete':expected.remove(row)
        elif kind=='layer.set_flags':
            for field in ('visible','editable','printable'):
                if field in op:row[field]=op[field]
        elif kind=='layer.order':
            if op.get('reference_layer'):
                reference=target(op['reference_layer'],op.get('reference_scope') or scope)
            else:
                others=[item for item in expected if item is not row and not item['special']
                    and (scope=='page_master' or bool(item['master'])==(scope!='page'))]
                if not others:continue
                reference=others[0] if op['position']=='front' else others[-1]
            expected.remove(row)
            expected.insert(expected.index(reference)+(op['position'] in {'below','back'}),row)
    actual=[];found=[]
    for row in after:
        key=(row['name'],bool(row['master']))
        if key not in created:actual.append(row);continue
        if row!={'name':row['name'],'master':key[1],'visible':True,'editable':True,'printable':True,'special':False}:
            _fail('new complete-stack layer flags differ')
        found.append(key)
    if sorted(found)!=sorted(created) or actual!=expected:
        _fail('unrequested complete layer stack order, membership or flags changed')


def _translated_geometry(value, field, dx, dy):
    result = deepcopy(value)
    point = lambda p: type(p)((round(float(p[0])+dx,5)+0.0, round(float(p[1])+dy,5)+0.0))
    if field == 'bounds':
        result['x'] = round(result['x']+dx,5)+0.0
        result['y'] = round(result['y']+dy,5)+0.0
    elif field=='native_shape':
        if isinstance(result,dict) and result.get('kind')=='ellipse':
            center=result['center_mm']
            center['x']=round(center['x']+dx,5)+0.0
            center['y']=round(center['y']+dy,5)+0.0
    elif isinstance(result,list):
        for sub in result:
            sub['nodes'] = [point(p) for p in sub['nodes']]
            for segment in sub['segments']:
                for key in ('StartingControlPoint','EndingControlPoint'):
                    if key in segment:segment[key] = point(segment[key])
    elif result is not None:
        _fail('master curve projection requires complete native nodes')
    return result


def _check_projection_metadata(definition, page):
    projected = [s['shape_id'] for s in page['shapes'] if s['shape_id'] in definition]
    if page.get('master_shape_ids') != projected:
        _fail('master projection identity metadata differs from native objects')
    offset = page.get('master_projection_offset_mm')
    if projected:
        if not isinstance(offset,list) or len(offset)!=2 or not all(
                isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v) for v in offset):
            _fail('native master projection origin is missing or invalid')
    elif offset is not None:
        _fail('unrepresented master projection has an unexpected origin')


def _projected_shape(old, new, was, offset):
    if offset is None or len(offset) != 2:
        _fail('native page projection origin is missing')
    dx, dy = offset
    if was is None:
        expected = deepcopy(new)
        for field in ('bounds','curve','display_curve','native_shape'):
            if field in expected:expected[field] = _translated_geometry(expected[field],field,dx,dy)
    else:
        expected = deepcopy(was)
        for field in old.keys() | new.keys():
            if field == 'page' or old.get(field) == new.get(field):continue
            if field not in new:expected.pop(field,None)
            elif field in {'bounds','curve','display_curve','native_shape'}:
                expected[field] = _translated_geometry(new[field],field,dx,dy)
            elif old.get(field) == was.get(field):expected[field] = deepcopy(new[field])
            else:_fail('changed master property lacks an independent page projection rule: '+field)
    return expected


def _check_projection_order(new_page, new_master, ids, current):
    layer_order=[row['name'] for row in new_page.get('master_layers',[])]
    expected_order = ([s['shape_id'] for layer in layer_order for s in new_master
                      if s['shape_id'] in current and s['layer']==layer]
                      if layer_order else [s['shape_id'] for s in new_master if s['shape_id'] in current])
    if [s['shape_id'] for s in new_page['shapes'] if s['shape_id'] in ids] != expected_order:
        _fail('master page projection order differs from the native definition')


def verify_master_projections(old_master, new_master, old_page, new_page):
    old = {s['shape_id']:s for s in old_master}
    new = {s['shape_id']:s for s in new_master}
    ids = old.keys() | new.keys()
    previous = {s['shape_id']:s for s in old_page['shapes'] if s['shape_id'] in ids}
    current = {s['shape_id']:s for s in new_page['shapes'] if s['shape_id'] in ids}
    for definition, page in ((old,old_page),(new,new_page)):
        _check_projection_metadata(definition, page)
    if previous and current and old_page.get('master_projection_offset_mm') != new_page.get('master_projection_offset_mm'):
        _fail('native page projection origin changed')
    offset = new_page.get('master_projection_offset_mm')
    for sid in ids:
        was, now = previous.get(sid), current.get(sid)
        if old.get(sid) == new.get(sid):
            if was != now:_fail('unchanged master has a changed page projection')
            continue
        if sid not in new:
            if now is not None:_fail('deleted master still has a page projection')
            continue
        if now is None:
            if was is not None:_fail('master projection disappeared')
            continue  # Odd/even or non-page desktop content remains explicit.
        expected = _projected_shape(old.get(sid), new[sid], was, offset)
        expected['page'] = now['page']
        if expected != now:_fail('master page projection changed outside its verified definition')
    _check_projection_order(new_page, new_master, ids, current)


def _check_master_content(before, after, old_master, new_master, page_index, operations):
    verify_layer_rows(old_master['layers'], new_master['layers'], operations, scope='master')
    for key in old_master.keys() | new_master.keys():
        if key not in {'layers', 'shapes'} and old_master.get(key) != new_master.get(key):
            _fail('master definition coordinate frame changed')
    old_by_id = {s['shape_id']: s for s in old_master['shapes']}
    new_by_id = {s['shape_id']: s for s in new_master['shapes']}
    master_ids = old_by_id.keys() | new_by_id.keys()
    for document, definition in ((before, old_by_id), (after, new_by_id)):
        first = {s['shape_id']: s for s in document['pages'][0]['shapes']}
        for sid, row in definition.items():
            if sid not in first:
                if old_by_id.get(sid) != new_by_id.get(sid):
                    _fail('an unrepresented master definition changed')
                continue
            left = {k:v for k,v in row.items() if k != 'page'}
            right = {k:v for k,v in first[sid].items() if k != 'page'}
            if left != right:_fail('master definition differs from its page1 projection')
    # On page1 the native definition and bound check cover the same objects.
    # On another bound page, master IDs must also be represented there, so
    # that the existing complete per-object intent verifier covers the edit.
    bound_old = {s['shape_id'] for s in before['pages'][page_index-1]['shapes']}
    bound_new = {s['shape_id'] for s in after['pages'][page_index-1]['shapes']}
    for sid in master_ids:
        if old_by_id.get(sid) != new_by_id.get(sid) and sid not in bound_old | bound_new:
            _fail('changed master definition is outside the bound intent check')
    return master_ids


def verify_other_pages(before, after, page_index, operations):
    """Bound-page content intent is checked separately by check_patch.

    A shared object's complete native definition must match its page1 projection.
    Removing only those proved identities from other pages allows an intentional
    shared edit while retaining all ordinary objects, settings and layer flags.
    """
    if len(before['pages']) != len(after['pages']):_fail('unexpected page count change')
    old_master = before.get('master_page')
    new_master = after.get('master_page')
    if (old_master is None) != (new_master is None):_fail('master readback coverage disappeared')
    master_ids = set()
    if old_master is not None:
        master_ids = _check_master_content(before, after, old_master, new_master, page_index, operations)
    for i, (old, new) in enumerate(zip(before['pages'], after['pages']), 1):
        if old_master is not None:
            verify_master_projections(old_master['shapes'], new_master['shapes'], old, new)
        if i == page_index:continue
        verify_page_layout(old, new, operations, bound=False)
        left, right = deepcopy(old), deepcopy(new)
        for value in (left, right):
            value['shapes'] = [s for s in value['shapes'] if s['shape_id'] not in master_ids]
            for key in ('layers', 'master_layers', 'all_layers', 'background',
                        'master_shape_ids', 'master_projection_offset_mm'):value.pop(key, None)
        if left != right:_fail('operation changed ordinary content on another page')
    excluded = {'pages', 'master_page'}
    if ({k:v for k,v in before.items() if k not in excluded}
            != {k:v for k,v in after.items() if k not in excluded}):
        _fail('operation changed document settings or resources')
