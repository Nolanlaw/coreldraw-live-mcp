"""Document-local native style graphs and saved-file color reference rebinding.

The installed v21 StyleSheet/Style/Color interfaces are used directly. This
module does not open palettes or change global defaults. Raw inspection keeps
native identifiers; canonical color identities are only for CDR reopen checks.
"""
from __future__ import annotations

import json
import re


def _properties(style):
    value=json.loads(str(style.ToString()))
    if not isinstance(value,dict):
        raise RuntimeError('STYLE_GRAPH_READBACK_FAILED: expected native style properties')
    return value


def style_references(properties):
    """Retain the exact property path of each named-style inheritance edge."""
    references=[]
    def visit(value,path):
        if isinstance(value,dict):
            if 'inherits' in value:
                name=value['inherits']
                if not isinstance(name,str):
                    raise RuntimeError('STYLE_GRAPH_READBACK_FAILED: invalid native inheritance name')
                if name:references.append({'path':list(path),'name':name})
            for key in sorted(value):
                if key!='inherits':visit(value[key],(*path,key))
        elif isinstance(value,list):
            for i,item in enumerate(value):visit(item,(*path,i))
    visit(properties,())
    return references


def _definition(style):
    parent=style.BasedOn
    return {'name':str(style.Name),'category':str(style.CategoryName),
        'style_set':bool(style.IsStyleSet),'object_defaults':bool(style.IsObjectDefaults),
        'based_on':str(parent.Name) if parent else None,'properties':_properties(style)}


def read_stylesheet(doc):
    """Read every definition, object default and linked color in this document.

    Missing APIs are tolerated only in non-COM unit fixtures. A native failure
    is visible instead of silently removing definitions from preservation.
    """
    if not hasattr(doc,'_oleobj_') and not hasattr(doc,'StyleSheet'):return None
    sheet=doc.StyleSheet
    result={key:[_definition(style) for style in getattr(sheet,attribute)]
        for key,attribute in (('styles','AllStyles'),('style_sets','AllStyleSets'),
                              ('object_defaults','ObjectDefaults'))}
    result['color_styles']=[]
    for color in sheet.AllColorStyles:
        if not bool(color.IsColorStyle) or not str(color.ColorStyleName):
            raise RuntimeError('STYLE_GRAPH_READBACK_FAILED: unnamed or unlinked color definition')
        result['color_styles'].append({'name':str(color.ColorStyleName),'native':str(color.ToString())})
    return result


def read_shape_style_links(shape,*,allowed_names=None):
    if not hasattr(shape,'_oleobj_') and not hasattr(shape,'Style'):return None
    references=style_references(_properties(shape.Style))
    # Anonymous clone/master inheritance is already protected by its native
    # object graph. These edges identify document StyleSheet definitions only.
    return references if allowed_names is None else [r for r in references if r['name'] in allowed_names]


def read_style_set_paints(shape,references):
    """Read effective vector paints when the root inherits a named style set.

    v21 may expose inherited children through GetPropertyAsString before Undo
    and return empty child dictionaries afterwards. The exact inheritance edges
    remain in style_links; all effective fill/outline leaves are read natively
    here, so neither appearance nor association is replaced by a guessed default.
    """
    if (not hasattr(shape,'_oleobj_') or int(shape.Type) not in {1,2,3,4,5}
            or not any(ref['path']==[] for ref in references)):
        return None
    from core.appearance import resolved_native_style
    result={}
    for name in ('fill','outline'):
        native=shape.Style.GetProperty(name)
        if native is None:raise RuntimeError('STYLE_GRAPH_READBACK_FAILED: missing inherited '+name)
        result[name]=resolved_native_style(native)
    return result


_UUID=re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z')
_ZERO_UUID='00000000-0000-0000-0000-000000000000'


def canonical_color_references(value):
    """Rebind v21 document-local RGB/CMYK USER color UUIDs by first occurrence.

    Native model, channel values, tint, optional style name and reference sharing
    all stay exact. Library/spot colors, invalid strings, ordinary labels and
    file paths are untouched. Sorting dictionary keys makes encounter order
    independent of native JSON serialization order after saving a document.
    """
    references={}
    def native_color(text):
        fields=text.split(',')
        if not fields or fields[0] not in {'RGB255','CMYK'}:return text
        channels=3 if fields[0]=='RGB255' else 4
        identifier=channels+3
        if len(fields)<=identifier or fields[1]!='USER':return text
        try:
            if any(not str(v).isdigit() or not 0<=int(v)<=(255 if channels==3 else 100)
                   for v in fields[2:2+channels]):return text
            if not 0<=float(fields[2+channels])<=100:return text
        except (ValueError,OverflowError):return text
        uid=fields[identifier]
        if not _UUID.fullmatch(uid) or uid.lower()==_ZERO_UUID:return text
        key=uid.lower()
        if key not in references:references[key]='document-color:'+str(len(references))
        fields[identifier]=references[key]
        return ','.join(fields)
    def visit(item):
        if isinstance(item,dict):return {key:visit(item[key]) for key in sorted(item)}
        if isinstance(item,list):return [visit(v) for v in item]
        if isinstance(item,tuple):return tuple(visit(v) for v in item)
        if isinstance(item,str):return native_color(item)
        return item
    return visit(value)
