"""Resolve explicit native style inheritance; retain every local override.

This resolves the serialized definition graph, not unrecorded Corel defaults.
Native effective-style reads remain authoritative for implicit defaults.
"""
from copy import deepcopy


def style_definitions(graph):
    result={}
    for key in ('styles','style_sets','object_defaults'):
        for row in graph.get(key,[]):
            name=row['name']
            if name in result:raise RuntimeError('STYLE_GRAPH: ambiguous definition '+name)
            result[name]=row['properties']
    return result


def resolve_style_properties(properties,definitions):
    def resolve(value,stack):
        if isinstance(value,list):return [resolve(item,stack) for item in value]
        if not isinstance(value,dict):return deepcopy(value)
        parent=value.get('inherits')
        base={}
        if parent:
            if not isinstance(parent,str):raise RuntimeError('STYLE_GRAPH: invalid inheritance name')
            if parent in stack:raise RuntimeError('STYLE_GRAPH: inheritance cycle '+' -> '.join((*stack,parent)))
            if parent not in definitions:raise RuntimeError('STYLE_GRAPH: missing definition '+parent)
            base=resolve(definitions[parent],(*stack,parent))
            if not isinstance(base,dict):raise RuntimeError('STYLE_GRAPH: invalid parent definition '+parent)
        for key,value in value.items():
            if key=='inherits':continue
            base[key]=overlay(base.get(key),value,stack)
        return base
    def overlay(base,override,stack):
        if isinstance(override,dict):
            if override.get('inherits'):return resolve(override,stack)
            merged=deepcopy(base) if isinstance(base,dict) else {}
            for key,value in override.items():merged[key]=overlay(merged.get(key),value,stack)
            return merged
        return resolve(override,stack)
    if not isinstance(properties,dict):raise RuntimeError('STYLE_GRAPH: expected native properties')
    return resolve(properties,())
