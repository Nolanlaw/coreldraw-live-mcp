"""Document-local style transactions with independent native appearance proofs.

The resource verifier checks the library. This module additionally predicts the
inheritance edit, compares every effective native leaf, and protects the entire
document outside the proved object appearances. No page activation or scratch
document is needed inside a command group.
"""
from copy import deepcopy
import json
from core.named_style_readback import style_references
from core.named_styles import prepare_named_style
from core.style_library_verification import (verify_style_library,color_reference,
    rgb_reference,rename_references,detach_references)
from core.style_resolution import style_definitions,resolve_style_properties


def _fail(message):raise RuntimeError('STYLE_OBJECT_FAILED: '+message)


def _rows(state):
    for page in state['pages']:yield from page['shapes']
    if state.get('master_page'):yield from state['master_page']['shapes']
    for definition in state.get('symbol_library',[]):yield from definition.get('definition_shapes',[])


def _walk(value,fn):
    if isinstance(value,dict):return {key:_walk(item,fn) for key,item in value.items()}
    if isinstance(value,list):return [_walk(item,fn) for item in value]
    return fn(value)


def _depends(properties,name,definitions,seen=()):
    for ref in style_references(properties):
        if ref['name']==name:return True
        parent=ref['name']
        if parent in seen:raise ValueError('Cyclic style inheritance')
        if parent in definitions and _depends(definitions[parent],name,definitions,(*seen,parent)):return True
    return False


def _linked_color(properties,uid,definitions,seen=()):
    found=[]
    def check(item):
        ref=color_reference(item)
        if ref is not None and ref[2]==uid:found.append(True)
        return item
    _walk(properties,check)
    if found:return True
    for ref in style_references(properties):
        parent=ref['name']
        if parent in seen:raise ValueError('Cyclic style inheritance')
        if parent in definitions and _linked_color(definitions[parent],uid,definitions,(*seen,parent)):return True
    return False


def capture_style_objects(doc,ids):
    from core.operations import _walk_shapes
    from core.appearance import resolved_native_style
    found={}
    if not ids:return found
    for page in [*doc.Pages,doc.MasterPage]:
        for shape,_ in _walk_shapes(page.Shapes):
            sid=str(shape.StaticID)
            if sid not in ids or sid in found:continue
            found[sid]={'properties':json.loads(str(shape.Style.ToString())),
                        'effective':resolved_native_style(shape.Style)}
    if found.keys()!=set(ids):_fail('a referenced object lacks a complete native style proof')
    return found


def _validate_references(before, affected):
    # This first adapter protects vector paints completely. Text typography,
    # generated effects, clones and symbol masters need their own native layout
    # intent rules; they must fail before a command group rather than be changed
    # under an appearance-only permission.
    for row in _rows(before):
        if row['shape_id'] not in affected:continue
        if (row.get('native_type') not in {1,2,3,4} or row.get('effects')
                or row.get('clone',{}).get('parent_id') is not None or row.get('clone_ids')
                or 'mesh' in row):
            raise ValueError('This named-style transaction currently requires ordinary native vector references')
        if row.get('fill',{}).get('type') not in {0,1}:
            raise ValueError('Named-style vector paint verification currently requires no fill or a uniform fill')


def _style_source(doc, op, shape, sheet, definitions):
    kind, name = op['op'], op['name']
    selected=None;source=None;category=None
    if kind=='style.create_from_shape':
        category=op['category']
        if category not in {'fill','outline','style'}:raise ValueError('Use fill, outline or a vector style set')
        native=shape.Style if category=='style' else shape.Style.GetProperty(category)
        source=json.loads(str(native.ToString()))
    elif kind.startswith('style.'):
        rows=[row for key in ('styles','style_sets') for row in sheet[key] if row['name']==name]
        if len(rows)!=1:raise ValueError('A unique editable named style is required')
        category=rows[0]['category']
        if category not in {'fill','outline','style'}:raise ValueError('This style category needs its own native intent verifier')
        if kind=='style.set_fill_rgb':
            resolved=resolve_style_properties(rows[0]['properties'],definitions)
            if resolved.get('type')!='1':raise ValueError('set_fill_rgb requires a uniform-fill style')
        if kind=='style.apply':
            from core.appearance import resolved_native_style
            native=next(item for item in [*doc.StyleSheet.AllStyles,*doc.StyleSheet.AllStyleSets] if str(item.Name)==name)
            selected=resolved_native_style(native)
    return selected, source, category


def prepare_style_change(doc,before,op,shape=None):
    sheet=before.get('style_sheet')
    if not isinstance(sheet,dict):raise ValueError('Complete document stylesheet readback is required')
    definitions=style_definitions(sheet);kind=op['op'];name=op['name']
    target=str(shape.StaticID) if shape is not None else None
    uid=None
    if kind.startswith('color_style.') and kind!='color_style.create':
        colors=[row for row in sheet['color_styles'] if row['name']==name]
        if len(colors)!=1:raise ValueError('A unique document color style is required')
        ref=color_reference(colors[0]['native'])
        if ref is None:raise ValueError('A linked native color identity is required')
        uid=ref[2]
    def references(row):
        properties={**row.get('native_styles',{}),
                    '_named_links':[{'inherits':ref['name']} for ref in row.get('style_links',[])]}
        return (_linked_color(properties,uid,definitions) if uid else _depends(properties,name,definitions))
    global_change=kind in {'style.set_fill_rgb','style.rename','style.delete',
        'color_style.set_rgb','color_style.rename','color_style.delete'}
    affected={row['shape_id'] for row in _rows(before) if global_change and references(row)}
    if target:affected.add(target)
    referenced=bool(affected) or any(
        (_linked_color(properties,uid,definitions) if uid else _depends(properties,name,definitions))
        for properties in definitions.values())
    prepare_named_style(doc,op,shape,referenced=referenced if kind.endswith('.delete') else None)
    _validate_references(before, affected)
    selected, source, category = _style_source(doc, op, shape, sheet, definitions)
    return {'operation':deepcopy(op),'target':target,'affected_ids':sorted(affected),'category':category,
            'source_properties':source,'selected_effective':selected,
            'objects':capture_style_objects(doc,affected),'color_uid':uid}


def _nonempty(value):
    if isinstance(value,dict):return {key:_nonempty(item) for key,item in value.items() if item!={}}
    if isinstance(value,list):return [_nonempty(item) for item in value]
    return value


def _apply_explicit_delta(effective,before,after):
    result=deepcopy(effective)
    for key in before.keys()|after.keys():
        if before.get(key)==after.get(key):continue
        if key not in after:_fail('an explicit property disappeared without a default rule: '+key)
        old,new=before.get(key),after[key]
        if isinstance(old,dict) and isinstance(new,dict):
            result[key]=_apply_explicit_delta(result.get(key,{}),old,new)
        else:result[key]=deepcopy(new)
    return result


def _color_change(value,op,uid):
    def replace(item):
        ref=color_reference(item)
        if ref is None or ref[2]!=uid:return item
        if op['op']=='color_style.set_rgb':return rgb_reference(item,op['value'])
        fields,index,_=ref
        if ','.join(fields[index+1:])!=op['name']:return item
        return ','.join([*fields[:index+1],*([op['new_name']] if op['op'].endswith('.rename') else [])])
    return _walk(value,replace)


def _expected_object(old,op,plan,before_sheet,after_sheet,sid):
    root=deepcopy(old['properties']);effective=deepcopy(old['effective']);kind=op['op'];name=op['name']
    category=plan['category']
    if kind in {'style.create_from_shape','style.apply'} and sid==plan['target']:
        root={'inherits':name} if category=='style' else {**root,category:{'inherits':name}}
        if kind=='style.apply':
            if category=='style':effective=deepcopy(plan['selected_effective'])
            else:effective[category]=deepcopy(plan['selected_effective'])
    elif kind=='style.rename':root=rename_references(root,name,op['new_name'])
    elif kind=='style.delete':root=detach_references(root,name,style_definitions(before_sheet)[name])
    elif kind.startswith('color_style.') and kind not in {'color_style.create','color_style.apply'}:
        root=_color_change(root,op,plan['color_uid']);effective=_color_change(effective,op,plan['color_uid'])
    if kind=='color_style.apply' and sid==plan['target']:
        paint=op.get('paint','fill');color=next(row['native'] for row in before_sheet['color_styles'] if row['name']==name)+','+name
        if paint=='fill':
            prior=effective['fill'];root['fill']=deepcopy(old['properties'].get('fill',{}))
            root['fill'].update({key:prior[key] for key in ('overprint','screenSpec')})
            inherited=old['properties'].get('fill',{}).get('inherits')
            if inherited:root['fill']['inherits']=inherited
            root['fill'].update(type='1',primaryColor=color)
            effective['fill'].update(type='1',primaryColor=color)
        else:
            root.setdefault('outline',{})['color']=color;effective['outline']['color']=color
    if kind in {'style.set_fill_rgb','style.rename','style.delete'}:
        old_resolved=resolve_style_properties(old['properties'],style_definitions(before_sheet))
        new_resolved=resolve_style_properties(root,style_definitions(after_sheet))
        effective=_apply_explicit_delta(effective,old_resolved,new_resolved)
    return {'properties':root,'effective':effective}


def _paint_color(app,text):
    from core.operations import _color
    fields=text.split(',')
    if fields[0]=='RGB255':value=app.CreateRGBColor(*map(int,fields[2:5]))
    elif fields[0]=='CMYK':value=app.CreateCMYKColor(*map(int,fields[2:6]))
    else:_fail('this native paint model needs an exact color verifier')
    return _color(value)


def verify_style_change(doc,before,after,op,plan):
    old_sheet,new_sheet=before['style_sheet'],after['style_sheet']
    library=verify_style_library(old_sheet,new_sheet,op,source_properties=plan['source_properties'])
    actual=capture_style_objects(doc,plan['affected_ids']);expected={}
    for sid,old in plan['objects'].items():
        wanted=_expected_object(old,op,plan,old_sheet,new_sheet,sid);expected[sid]=wanted
        if (_nonempty(wanted['properties'])!=_nonempty(actual[sid]['properties'])
                or wanted['effective']!=actual[sid]['effective']):
            from core.verification import differences
            _fail('requested inheritance or effective appearance differs for '+sid+': '+str(differences(wanted,actual[sid],limit=5)))
    protected=deepcopy(after);protected['style_sheet']=deepcopy(old_sheet)
    previous={}
    for row in _rows(before):previous.setdefault(row['shape_id'],row)
    names=set(style_definitions(new_sheet))
    for row in _rows(protected):
        sid=row['shape_id']
        if sid not in expected:continue
        old=previous[sid];wanted=expected[sid]['effective'];was=plan['objects'][sid]['effective']
        links=[r for r in style_references(actual[sid]['properties']) if r['name'] in names]
        if row.get('style_links')!=links:_fail('shape inheritance readback disagrees with its native style')
        for paint in ('fill','outline'):
            if wanted.get(paint)==was.get(paint):continue
            native=wanted[paint]
            if paint=='fill':
                wanted_fill={'type':int(native['type']),'color':None}
                if wanted_fill['type']==1:wanted_fill['color']=_paint_color(doc.Application,native['primaryColor'])
                if row.get('fill')!=wanted_fill:_fail('visible native fill disagrees with the requested style')
            else:
                width=round(float(native['width'])/10000,5)
                wanted_outline={**old['outline'],'type':1 if width else 0,'width_mm':width,
                                'color':_paint_color(doc.Application,native['color'])}
                if row.get('outline')!=wanted_outline:_fail('visible native outline disagrees with the requested style')
            row[paint]=deepcopy(old[paint])
        for field in ('native_styles','style_links'):
            if field in old:row[field]=deepcopy(old[field])
            else:row.pop(field,None)
    if protected!=before:
        from core.verification import differences
        _fail('unrequested document content changed: '+str(differences(before,protected,limit=5)))
    return {**library,'native_object_styles_verified':len(expected),'all_other_content_unchanged':True}
