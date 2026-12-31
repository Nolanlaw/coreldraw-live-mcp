"""Exact document-style resource intent, calibrated against v21 native transitions."""
from copy import deepcopy
import re

_UUID=re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z')
_ZERO='00000000-0000-0000-0000-000000000000'


def _fail(message):raise RuntimeError('STYLE_LIBRARY_FAILED: '+message)


def color_reference(text):
    if not isinstance(text,str):return None
    fields=text.split(',')
    if len(fields)<5 or fields[1]!='USER':return None
    indexes=[i for i,part in enumerate(fields) if _UUID.fullmatch(part)]
    if len(indexes)!=1 or indexes[0]<4:return None
    index=indexes[0]
    return fields,index,fields[index].lower()


def rgb_reference(native,rgb):
    ref=color_reference(native)
    if ref is None:_fail('native color identity is missing')
    fields,index,uid=ref
    return ','.join(['RGB255','USER',*[str(v) for v in rgb],fields[index-1],fields[index],*fields[index+1:]])


def _walk(value,fn):
    if isinstance(value,dict):return {k:_walk(v,fn) for k,v in value.items()}
    if isinstance(value,list):return [_walk(v,fn) for v in value]
    return fn(value)


def rename_references(value,old,new):
    if isinstance(value,dict):
        return {key:(new if key=='inherits' and item==old else rename_references(item,old,new))
                for key,item in value.items()}
    if isinstance(value,list):return [rename_references(item,old,new) for item in value]
    return deepcopy(value)


def _overlay(base,local):
    if not isinstance(local,dict) or 'inherits' in local:return deepcopy(local)
    result=deepcopy(base) if isinstance(base,dict) else {}
    for key,item in local.items():result[key]=_overlay(result.get(key),item)
    return result


def detach_references(value,name,properties):
    if isinstance(value,dict):
        if value.get('inherits')==name:
            value=_overlay(properties,{k:v for k,v in value.items() if k!='inherits'})
        return {k:detach_references(v,name,properties) for k,v in value.items()}
    if isinstance(value,list):return [detach_references(item,name,properties) for item in value]
    return deepcopy(value)


def _named(sheet,name):
    found=[(key,row) for key in ('styles','style_sets') for row in sheet[key] if row['name']==name]
    if len(found)!=1:_fail('named definition is missing or ambiguous: '+name)
    return found[0]


def _color(sheet,name):
    found=[row for row in sheet['color_styles'] if row['name']==name]
    if len(found)!=1:_fail('color definition is missing or ambiguous: '+name)
    return found[0]


def _native_renamed_order(expected,after,key):
    # v21 reorders AllStyleSets (and other named collections) when a name
    # changes. Names identify resources; collection positions are not references.
    # Permit the native order of this renamed collection only after proving its
    # exact unique membership; all definition values are still compared below.
    rows={row['name']:row for row in expected[key]}
    names=[row['name'] for row in after[key]]
    if len(rows)!=len(expected[key]) or len(set(names))!=len(names) or set(rows)!=set(names):
        _fail('renaming changed resource membership or made names ambiguous')
    expected[key]=[rows[name] for name in names]


def _color_edges(sheet,uid,fn):
    def change(value):
        ref=color_reference(value)
        return fn(value,ref) if ref is not None and ref[2]==uid else value
    for key in ('styles','style_sets','object_defaults'):
        for row in sheet[key]:row['properties']=_walk(row['properties'],change)


def _expected_creation(expected, before, after, op, source_properties):
    name = op["name"]
    if not isinstance(source_properties,dict):_fail('source appearance proof is required')
    key='style_sets' if op['category']=='style' else 'styles'
    rows=[row for row in after[key] if row['name']==name]
    if len(rows)!=1 or any(row['name']==name for k in ('styles','style_sets','object_defaults') for row in before[k]):
        _fail('creation did not add exactly one new named definition')
    wanted={'name':name,'category':op['category'],'style_set':key=='style_sets',
        'object_defaults':False,'based_on':source_properties.get('inherits') or None,
        'properties':source_properties}
    if rows[0]!=wanted:_fail('created style differs from the captured source appearance')
    expected[key]=deepcopy(after[key])
    if [row for row in expected[key] if row['name']!=name]!=before[key]:
        _fail('style creation changed existing definitions or order')


def _expected_color_change(expected, before, after, op):
    kind, name = op["op"], op["name"]
    if kind=='color_style.create':
        rows=[row for row in after['color_styles'] if row['name']==name]
        if len(rows)!=1 or any(row['name']==name for row in before['color_styles']):_fail('new color definition is missing or duplicated')
        ref=color_reference(rows[0]['native'])
        if ref is None or ref[2]==_ZERO or ref[1]!=6 or ref[0][:6]!=['RGB255','USER',*map(str,op['value']),'100']:
            _fail('new linked color has incorrect model, channels or identity')
        expected['color_styles']=deepcopy(after['color_styles'])
        if [row for row in expected['color_styles'] if row['name']!=name]!=before['color_styles']:
            _fail('color creation changed another color definition')
    elif kind=='color_style.set_rgb':
        row=_color(expected,name);ref=color_reference(row['native'])
        if ref is None:_fail('linked color identity is missing')
        row['native']=rgb_reference(row['native'],op['value'])
        _color_edges(expected,ref[2],lambda text,ref:rgb_reference(text,op['value']))
    elif kind in {'color_style.rename','color_style.delete'}:
        row=_color(expected,name);ref=color_reference(row['native'])
        if ref is None:_fail('linked color identity is missing')
        if kind.endswith('.rename'):row['name']=op['new_name']
        else:expected['color_styles'].remove(row)
        def update(text,reference):
            fields,index,_=reference
            if ','.join(fields[index+1:])!=name:return text
            return ','.join([*fields[:index+1],*([op['new_name']] if kind.endswith('.rename') else [])])
        _color_edges(expected,ref[2],update)
        if kind.endswith('.rename'):_native_renamed_order(expected,after,'color_styles')
    else:_fail('unknown style intent')


def verify_style_library(before,after,op,*,source_properties=None):
    expected=deepcopy(before);kind=op['op'];name=op['name']
    if kind=='style.create_from_shape':
        _expected_creation(expected, before, after, op, source_properties)
    elif kind in {'style.apply','color_style.apply'}:
        pass
    elif kind=='style.set_fill_rgb':
        _,row=_named(expected,name)
        if row['category']!='fill':_fail('RGB edit does not target a fill style')
        row['properties']['primaryColor']='RGB255,USER,'+','.join(map(str,op['value']))+',100,'+_ZERO
    elif kind=='style.rename':
        renamed_key,row=_named(expected,name);row['name']=op['new_name']
        for key in ('styles','style_sets','object_defaults'):
            for item in expected[key]:
                if item['based_on']==name:item['based_on']=op['new_name']
                item['properties']=rename_references(item['properties'],name,op['new_name'])
        _native_renamed_order(expected,after,renamed_key)
    elif kind=='style.delete':
        key,row=_named(expected,name);expected[key].remove(row)
        for group in ('styles','style_sets','object_defaults'):
            for item in expected[group]:
                if item['based_on']==name:item['based_on']=row['based_on']
                item['properties']=detach_references(item['properties'],name,row['properties'])
    else:
        _expected_color_change(expected, before, after, op)
    if expected!=after:
        from core.verify.delta import differences
        _fail('unrequested definition/default/color change: '+str(differences(expected,after,limit=5)))
    return {'style_library_verified':True,'resource_name':name,'operation':kind}
