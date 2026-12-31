"""Whole-document intent for the native Layer.Master ownership transition."""
from copy import deepcopy
from core.layout_verification import _translated_geometry
from core.layout import resolve_layer
from core.master_conversion import read_layer_content


def _fail(message):raise RuntimeError('MASTER_CONVERSION_FAILED: '+message)


def _same(expected,actual,message):
    if expected!=actual:
        from core.verify.delta import differences
        _fail(message+': '+str(differences(expected,actual,limit=5)))


def _translate(shape,dx,dy,page):
    value=deepcopy(shape);value['page']=page
    for field in ('bounds','curve','display_curve','native_shape'):
        if field in value:value[field]=_translated_geometry(value[field],field,dx,dy)
    return value


def _offsets(pages):
    first=pages[0]['canvas'];result=[]
    for page in pages:
        canvas=page['canvas'];factor=canvas['native_units_to_mm']
        if factor!=first['native_units_to_mm']:_fail('page units differ')
        result.append((round((first['native_page_left']-canvas['native_page_left'])*factor,5),
                       round((canvas['native_page_top']-first['native_page_top'])*factor,5)))
    return result


def _bound_content(doc, plan, source, native_source, name, promote):
    if promote:
        _same(source,native_source,'bound source content or placement changed')
        bound_result=deepcopy(source)
    else:
        layer=resolve_layer(doc,doc.ActivePage,name,'page')
        proof=read_layer_content(doc,layer,plan['style_names'])
        _same(source,proof['complete_shapes'],'demotion changed complete source geometry or appearance')
        _same(proof['compact_shapes'],native_source,'compact page state differs from complete source witness')
        bound_result=deepcopy(proof['compact_shapes'])
    return bound_result


def _verify_stacks(before, after, wanted, index, name, promote):
    old_bound = before['pages'][index]
    old_source=[row for row in old_bound['all_layers'] if row['name']==name and bool(row['master'])==(not promote)]
    if len(old_source)!=1:_fail('source layer is missing or ambiguous')
    converted={**old_source[0],'master':promote}
    for i,(old_page,new_page) in enumerate(zip(before['pages'],after['pages'])):
        stack=deepcopy(old_page['all_layers'])
        if i==index:
            stack=[deepcopy(converted) if row['name']==name and bool(row['master'])==(not promote) else row for row in stack]
            _same(stack,new_page['all_layers'],'bound layer stack changed outside ownership')
        elif promote:
            additions=[row for row in new_page['all_layers'] if row['name']==name and row['master']]
            _same([converted],additions,'new page master flags differ from the source')
            retained=[row for row in new_page['all_layers'] if not (row['name']==name and row['master'])]
            _same(stack,retained,'promotion reordered or changed existing page layers')
        else:
            stack=[row for row in stack if not (row['name']==name and row['master'])]
            _same(stack,new_page['all_layers'],'demotion changed other page layers')
        for field,master in (('layers',False),('master_layers',True)):
            _same([row for row in new_page['all_layers'] if bool(row['master'])==master],new_page[field],
                  'page layer subsets differ from the complete stack')
        for field in ('layers','master_layers','all_layers'):wanted['pages'][i][field]=deepcopy(new_page[field])
    return converted


def _verify_definitions(old_master, new_master, converted, name, promote):
    old_layers=old_master['layers']
    if promote:
        additions=[row for row in new_master['layers'] if row['name']==name]
        _same([converted],additions,'new master definition flags differ')
        _same(old_layers,[row for row in new_master['layers'] if row['name']!=name],
              'promotion changed existing master definitions')
    else:
        _same([row for row in old_layers if row['name']!=name],new_master['layers'],
              'demotion changed other master definitions')


def _project_pages(before, after, wanted, index, ids, offsets, promote, source, bound_result):
    dx, dy = offsets[index]
    master_shapes = wanted['master_page']['shapes']
    master_ids={row['shape_id'] for row in master_shapes}
    for i,(old_page,new_page) in enumerate(zip(before['pages'],after['pages'])):
        rows=[deepcopy(row) for row in old_page['shapes'] if row['shape_id'] not in ids]
        if promote:
            px,py=offsets[i]
            rows.extend(_translate(row,px-dx,py-dy,i+1) for row in source)
        elif i==index:rows.extend(bound_result)
        ordered=[]
        for layer in new_page['all_layers']:
            ordered.extend(row for row in rows if row['layer']==layer['name']
                           and (row['shape_id'] in master_ids)==bool(layer['master']))
        if len(ordered)!=len(rows):_fail('a shape has no unique layer ownership after conversion')
        wanted['pages'][i]['shapes']=ordered
        wanted['pages'][i]['master_shape_ids']=[row['shape_id'] for row in ordered if row['shape_id'] in master_ids]
        wanted['pages'][i]['master_projection_offset_mm']=list(offsets[i]) if wanted['pages'][i]['master_shape_ids'] else None


def verify_master_conversion(doc,before,after,op,plan):
    number=plan['page_index'];index=number-1;promote=op['master'];name=op['layer']
    ids=set(plan['source_ids']);source=plan['source_complete'];wanted=deepcopy(before)
    if len(before['pages'])!=len(after['pages']):_fail('page membership changed')
    new_bound = after['pages'][index]
    native_source=[row for row in new_bound['shapes'] if row['shape_id'] in ids]
    bound_result = _bound_content(doc, plan, source, native_source, name, promote)
    converted = _verify_stacks(before, after, wanted, index, name, promote)
    old_master=before['master_page'];new_master=after['master_page']
    _verify_definitions(old_master, new_master, converted, name, promote)
    offsets=_offsets(before['pages']);dx,dy=offsets[index]
    master_shapes=[deepcopy(row) for row in old_master['shapes'] if row['shape_id'] not in ids]
    if promote:master_shapes.extend(_translate(row,-dx,-dy,0) for row in source)
    master_order=[row['name'] for row in new_master['layers']]
    master_shapes=[row for layer in master_order for row in master_shapes if row['layer']==layer]
    wanted['master_page']={**old_master,'layers':deepcopy(new_master['layers']),'shapes':master_shapes}
    _project_pages(before, after, wanted, index, ids, offsets, promote, source, bound_result)
    _same(wanted,after,'ownership conversion changed content outside the predicted page/master projection')
    return {'master_conversion_verified':True,'source_shape_count':len(ids),'pages_verified':len(after['pages']),
            'native_complete_geometry_verified':True,'other_content_unchanged':True}
