"""Isolated content, structural and formatting permissions."""
from copy import deepcopy
from core.tables import TABLE_OP_NAMES, preflight_table
from core.flow_runs import same_rich_text
from core.table_grid import (
    _require, _close, _bounds, _utf16_length, _shape_index, _grid, _same_except, _same_shape,
    _merged_cell,
)
from core.table_runs import _flow, _story_slicer, _text, _measurements, _mapped


def _check_creation(previous, current, row, op, new, visible, origin):
    root = row['shape_id']
    new_root = current[root]
    _require(root not in previous and row['table_before'] is None,'creation identity differs')
    _require((new['rows_count'],new['columns_count'])==(op['rows'],op['columns']),'creation grid differs')
    _require(len(visible)==op['rows']*op['columns'] and all(c['row_span']==c['column_span']==1 for c in visible.values()),'creation unexpectedly merged cells')
    box=op['bounds'];_require(_close(origin[0],box['x']) and _close(origin[1],box['y']) and
        _close(sum(new['row_heights_mm']),box['height']) and _close(sum(new['column_widths_mm']),box['width']),'creation placement differs')
    for key in ('row_heights_mm','column_widths_mm'):
        if key in op:_require(all(_close(a,b) for a,b in zip(op[key],new[key])),'requested grid measurements differ')
    if op.get('name'):_require(new_root['name']==op['name'],'creation name differs')
    if op.get('layer'):_require(new_root['layer']==op['layer'],'creation layer differs')
    _check_initial_content(op, current, visible)


def _check_initial_content(op, current, visible):
    for pos,cell in visible.items():
        text=current[cell['text_shape_id']]
        wanted=op.get('initial_texts');wanted=wanted[pos[0]-1][pos[1]-1] if wanted is not None else ''
        _require(cell['text']==wanted and not cell['placed_shape_ids'],'initial cell content differs')
        if 'font_size_pt' in op:_require(_close(text['text_style']['Size'],op['font_size_pt']) and
            all(_close(r['Size'],op['font_size_pt']) for r in text['text_runs']),'initial font size differs')
        _require(op.get('allow_overflow',False) or not text.get('text_overflow'),'initial text overflow')


def _check_edit(previous, current, row, op, new, origin, new_index):
    root = row['shape_id']
    new_root = current[root]
    _require(root in previous,'edit target was replaced')
    target=op.get('shape_id') or op.get('target')
    _require(target==root or target==previous[root].get('name') and
             sum(s.get('name')==target for s in previous.values())==1,'request refers to another target')
    # Index membership depends only on IDs and parent paths. A changed
    # parent (including placed artwork) always requires a separate index.
    same_graph = previous is current or (previous.keys() == current.keys() and all(
        shape.get('parent_path', ()) == current[sid].get('parent_path', ())
        for sid, shape in previous.items()
    ))
    old_index = new_index if same_graph else _shape_index(previous, root)
    old,prior,old_origin=_grid(previous,root,old_index)
    _require(row['table_before']==old,'before proof differs from actual table')
    preflight_table(op,old);_measurements(old,new,op)
    changing={'rows_count','columns_count','cells_count','row_heights_mm','column_widths_mm','cells'}
    _require(_same_except(old, new, changing), 'unrequested table metadata changed')
    _require(origin==old_origin and old['separated_borders']==new['separated_borders'] and
             old['cell_spacing_mm']==new['cell_spacing_mm'],'unrequested table origin/borders changed')
    expected_bounds={**previous[root]['bounds'],
        'width':previous[root]['bounds']['width']+sum(new['column_widths_mm'])-sum(old['column_widths_mm']),
        'height':previous[root]['bounds']['height']+sum(new['row_heights_mm'])-sum(old['row_heights_mm'])}
    _bounds(new_root['bounds'],expected_bounds)
    return old_index, old, prior


def _cell_fields(cell, after, op, selected):
    kind = op['op']
    for key in ('cell_shape_id','text_shape_id','placed_shape_ids','margins_mm','equal_margins','text',
                'horizontal_alignment','vertical_alignment'):
        if key not in cell and key not in after:continue
        if key=='text' and kind=='table.set_cell_text' and selected:
            _require(after[key]==op['text'],'requested text differs')
        elif selected and kind=='table.set_cell_margins' and key in {'margins_mm','equal_margins'}:
            margins={side:op[side+'_mm'] for side in ('left','top','right','bottom')}
            _require(all(_close(after['margins_mm'][side],v) for side,v in margins.items()),'requested margins differ')
            _require(after['equal_margins']==(len(set(margins.values()))==1),'equal-margin flag differs')
        elif selected and kind=='table.set_cell_alignment' and key in {'horizontal_alignment','vertical_alignment'}:
            axis=key.split('_')[0]
            if axis in op:
                mapping={'left':1,'right':2,'center':3,'justify':4} if axis=='horizontal' else {'top':0,'center':1,'bottom':2}
                _require(after[key]==mapping[op[axis]],'requested alignment differs')
            else:_require(after[key]==cell[key],'unrequested alignment changed')
        else:_require(after[key]==cell[key],'unrequested cell content/margins changed')


def _cell_paint(previous, current, sid, op, selected, permissions):
    kind = op['op']
    if selected and kind=='table.set_cell_fill':
        left=deepcopy(previous[sid]);right=deepcopy(current[sid])
        for value in (left,right):
            value.pop('fill',None);value.pop('fill_details',None)
            value.get('native_styles',{}).pop('fill',None)
        _same_shape(left,right,{'bounds'})
        fill=current[sid]['fill'];color=fill.get('color',{})
        _require(fill['type']==1 and [color.get(k) for k in ('RGBRed','RGBGreen','RGBBlue')]==list(op['rgb']),'requested cell fill differs')
        permissions[sid]={'bounds','fill','fill_details','native_styles'}
    else:
        _same_shape(previous[sid],current[sid],{'bounds'});permissions[sid]={'bounds'}


def _cell_text(previous, current, tid, op, selected, permissions):
    kind = op['op']
    changed=kind=='table.set_cell_text' and selected
    expected_text=previous[tid]
    if selected and kind=='table.set_cell_alignment':
        expected_text=deepcopy(expected_text)
        if 'vertical' in op:
            valign={'top':0,'center':1,'bottom':2}[op['vertical']]
            expected_text['text_flow']['frame_properties']['vertical_alignment']=valign
            expected_text['text_flow']['frame_properties']['style']['v_justify']=str(valign)
            expected_text.get('native_styles',{}).setdefault('frame',{})['v_justify']=str(valign)
        if 'horizontal' in op:
            align={'left':1,'right':2,'center':3,'justify':4}[op['horizontal']]
            expected_text.get('native_styles',{}).setdefault('paragraph',{})['justify']=str(align-1)
            for run in expected_text['text_runs']:
                run['Alignment']=align
                run.get('native_styles',{}).get('paragraph',{}).pop('justify',None)
    if changed or expected_text != current[tid]:
        _text(expected_text,current[tid],changed=changed,size=op.get('font_size_pt') if changed else None,
              allow_overflow=op.get('allow_overflow',False))
    fields={'bounds','text_flow','text_runs','text_overflow'}
    if changed:
        fields.add('text')
        if op.get('font_size_pt') is not None:fields.update({'text_style','native_styles'})
        _require(op.get('allow_overflow',False) or not current[tid].get('text_overflow'),'replacement text overflow')
    if selected and kind=='table.set_cell_alignment':
        fields.update({'native_styles','text_style'})
        if 'horizontal' in op:fields.add('paragraph_style')
    permissions[tid]=fields


def _preserve_cells(previous, current, old_index, op, prior, visible, permissions):
    kind = op['op']
    expected_cells=set();merged=[]
    if kind=='table.merge_cells':
        merged=[c for (r,col),c in prior.items() if op['row_start']<=r<=op['row_end'] and op['column_start']<=col<=op['column_end']]
    merged_positions={(cell['row'],cell['column']) for cell in merged}
    for pos,cell in prior.items():
        if pos in merged_positions:continue
        mapped=_mapped(cell,op)
        if mapped is None:continue
        r,c,rs,cs=mapped;after=visible.get((r,c));expected_cells.add((r,c))
        _require(after is not None and (after['row_span'],after['column_span'])==(rs,cs),'cell identity/span mapping differs')
        selected=pos==(op.get('row'),op.get('column'))
        _cell_fields(cell, after, op, selected)
        sid,tid=cell['cell_shape_id'],cell['text_shape_id']
        _cell_paint(previous, current, sid, op, selected, permissions)
        _cell_text(previous, current, tid, op, selected, permissions)
        # Placed artwork is preserved in full. Unsupported native relocation
        # fails rather than dropping its style/curve fields from protection.
        for pid in cell['placed_shape_ids']:
            for key in old_index[1][pid]:_require(key in current and previous[key]==current[key],'placed artwork changed')
    if merged:
        expected_cells.add(_merged_anchor(previous, current, old_index, op, merged, visible, permissions))
    return expected_cells


def _merged_anchor(previous, current, old_index, op, merged, visible, permissions):
    pos = op['row_start'], op['column_start']
    anchor = visible.get(pos)
    _require(anchor is not None and (anchor['row_span'],anchor['column_span'])==
        (op['row_end']-op['row_start']+1,op['column_end']-op['column_start']+1),'merged span differs')
    texts=[c for c in merged if c['text']];wanted='\r'.join(c['text'] for c in texts)
    _require(anchor['text']==wanted,'merge lost text')
    target=current[anchor['text_shape_id']];offset=0
    take = _story_slicer(target['text_runs'])
    for cell in texts:
        length=_utf16_length(cell['text'])
        _require(same_rich_text(previous[cell['text_shape_id']]['text_runs'],take(offset,offset+length)),'merge reset character formatting')
        offset+=length+1
    first=merged[0]
    _merged_cell(previous[first['cell_shape_id']],current[anchor['cell_shape_id']])
    _same_shape(previous[first['text_shape_id']],target,{'shape_id','parent_path','bounds','text','text_runs','text_flow','text_overflow'})
    _flow(previous[first['text_shape_id']]['text_flow'],target['text_flow'])
    _require(not target.get('text_overflow') or any(previous[c['text_shape_id']].get('text_overflow') for c in merged),'merge introduced overflow')
    _require(anchor['margins_mm']==first['margins_mm'] and anchor['equal_margins']==first['equal_margins'],'merge changed margins')
    placed=[pid for c in merged for pid in c['placed_shape_ids']]
    _require(anchor['placed_shape_ids']==placed,'merge lost placed artwork')
    root = current[anchor['cell_shape_id']]['parent_path'][0]
    for cell in merged:
        prefix=[root,cell['cell_shape_id']]
        for pid in cell['placed_shape_ids']:
            for key in old_index[1][pid]:
                wanted_shape=deepcopy(previous[key]);wanted_shape['parent_path']=[root,anchor['cell_shape_id'],*wanted_shape['parent_path'][len(prefix):]]
                _require(current.get(key)==wanted_shape,'merge changed placed artwork');permissions[key]={'parent_path'}
    return pos


def _check_additions(op, old, prior, visible, expected_cells):
    kind = op['op']
    extra=set(visible)-expected_cells
    if kind in {'table.insert_row','table.insert_column'}:
        word='row' if kind.endswith('row') else 'column';index=op[word+'_index'] or old[word+'s_count']+1
        _require(all(p[0 if word=='row' else 1]==index for p in extra),'new cells outside inserted band')
    elif kind in {'table.unmerge_cells','table.split_cell'}:
        source=prior[op['row'],op['column']];nr=op.get('rows',source['row_span']);nc=op.get('columns',source['column_span'])
        _require(extra=={(r,c) for r in range(op['row'],op['row']+nr) for c in range(op['column'],op['column']+nc)}-{(op['row'],op['column'])},'subdivision cells differ')
    else:_require(not extra,'unexpected new cell')
    for pos in extra:
        cell=visible[pos];_require(not cell['text'] and not cell['placed_shape_ids'] and
            cell['row_span']==cell['column_span']==1,'new cell contains unrequested content')


def table_patch_permissions(previous,current,operations,results):
    permissions,created,deleted={},set(),set()
    for op,row in zip(operations,results):
        if op['op'] not in TABLE_OP_NAMES:continue
        _require(len(operations)==len(results)==1,'operation must have its own transaction')
        root=row['shape_id'];kind=op['op'];new_root=current.get(root)
        _require(new_root is not None and row['table_after']==new_root.get('table'),'after proof differs from actual table')
        new_index=_shape_index(current,root)
        new,visible,origin=_grid(current,root,new_index)
        permissions[root]={'table','bounds'}
        if kind=='table.create':
            _check_creation(previous, current, row, op, new, visible, origin)
            created.update(new_index[1][root]);continue
        old_index, old, prior = _check_edit(previous, current, row, op, new, origin, new_index)
        expected = _preserve_cells(previous, current, old_index, op, prior, visible, permissions)
        _check_additions(op, old, prior, visible, expected)
        old_ids,new_ids=old_index[1][root],new_index[1][root]
        created.update(new_ids-old_ids);deleted.update(old_ids-new_ids)
    return permissions,created,deleted
