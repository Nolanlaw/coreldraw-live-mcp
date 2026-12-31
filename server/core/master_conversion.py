"""Native layer ownership conversion and independent complete content witnesses.

The typed transaction reuses the installed v21 Layer.Master property and verifies
complete source geometry, all page projections and native layer ownership.
"""
from copy import deepcopy
from typing import Literal
from pydantic import Field
from core.contract_base import Model
from core.layout import resolve_layer


class LayerMaster(Model):
    op:Literal['layer.set_master']
    layer:str=Field(min_length=1)
    master:bool


def read_layer_content(doc,layer,style_names=None):
    """Pair full geometry with the same native identities in compact page state."""
    from core.ops.snapshot import inspect_document_raw
    roots=list(layer.Shapes);result={}
    for key,detail in (('complete_shapes',True),('compact_shapes',False)):
        value=inspect_document_raw(doc,max_shapes=100000,curve_detail=detail,_shapes=roots,
            **({'_style_names':style_names} if style_names is not None else {}))
        if value['truncated']:raise ValueError('Layer content exceeds complete inspection scope')
        rows=value['shapes']
        # Scoped source readers omit Layer.Name because symbol editing layers
        # do not expose it. Here the owning native Layer is independently known.
        for row in rows:row['layer']=str(layer.Name)
        result[key]=rows
    return result


def prepare_master_conversion(doc,before,op):
    page=doc.ActivePage;number=int(page.Index);promote=op['master']
    scope='page' if promote else 'page_master'
    layer=resolve_layer(doc,page,op['layer'],scope)
    if bool(layer.IsSpecialLayer):raise ValueError('A system layer cannot change ownership')
    if not bool(layer.Editable):raise ValueError('Unlock the source layer before converting its ownership')
    if promote:
        normal=[row for row in page.Layers if not bool(row.IsSpecialLayer)]
        if len(normal)<2:raise ValueError('Retain one normal page layer before promoting the source')
        for other in doc.Pages:
            for item in other.AllLayers:
                if str(item.Name)!=op['layer']:continue
                if int(other.Index)==number and not bool(item.Master):continue
                raise ValueError('Rename the source to a document-unique layer name before promoting it')
    elif any(str(item.Name)==op['layer'] for item in page.Layers):
        raise ValueError('Rename the master to avoid the bound page layer name collision')
    bound=before['pages'][number-1];master_ids=set(bound.get('master_shape_ids',[]))
    rows=[row for row in bound['shapes'] if row['layer']==op['layer']
          and (row['shape_id'] in master_ids)==(not promote)]
    ids={row['shape_id'] for row in rows}
    from core.ops.index import _walk_shapes
    native_ids={str(shape.StaticID) for shape,_ in _walk_shapes(layer.Shapes)}
    if ids!=native_ids:raise ValueError('Every source identity must be represented on the bound page')
    for row in rows:
        if (row['native_type'] not in {1,2,3,4,6,7} or row.get('effects') or row.get('clone')
                or 'powerclip' in row['parent_path'] or 'mesh' in row
                or len(row.get('text_flow',{}).get('chain_shape_ids',[]))>1):
            raise ValueError('This ownership adapter currently requires ordinary vector/text groups without linked effects')
    sheet=before.get('style_sheet')
    names=({row['name'] for key in ('styles','style_sets','object_defaults') for row in sheet[key]}
           if sheet is not None else None)
    if promote:
        content=read_layer_content(doc,layer,names)
        if content['compact_shapes']!=rows:
            from core.verify.delta import differences
            raise ValueError('Layer source witness differs from the complete page: '+str(differences(rows,content['compact_shapes'],limit=5)))
        complete=content['complete_shapes']
    else:complete=deepcopy(rows)  # Master geometry is already complete and origin-corrected.
    return {'operation':deepcopy(op),'page_index':number,'source_scope':scope,
            'source_ids':sorted(ids),'source_complete':complete,'style_names':names}


def apply_master_conversion(doc,op,plan):
    if plan.get('operation')!=op:raise ValueError('A matching complete ownership preflight is required')
    layer=resolve_layer(doc,doc.ActivePage,op['layer'],plan['source_scope'])
    layer.Master=op['master']
    return {'layout_op':op['op'],'layer':op['layer'],'master':op['master'],
            'converted_shape_ids':plan['source_ids'],'bound_page_index':plan['page_index']}
