"""Bind table edits to the complete cell graph and preserve editable content."""
from copy import deepcopy
import math
from core.tables import TABLE_OP_NAMES,preflight_table
from core.text_flow import same_rich_text,slice_runs,rich_text_difference


def _require(condition,message):
    if not condition:raise RuntimeError('PRESERVATION_FAILED: table '+message)


def _close(a,b):
    return isinstance(a,(int,float)) and isinstance(b,(int,float)) and math.isfinite(a) and math.isfinite(b) and abs(a-b)<=.00011


def _bounds(actual,wanted):
    _require(actual.keys()==wanted.keys() and all(_close(actual[k],v) for k,v in wanted.items()),'cell/frame geometry differs from the grid')


def _parts(shapes,root):
    return {sid for sid,s in shapes.items() if sid==root or root in s.get('parent_path',[])}


def _grid(shapes,root):
    shape=shapes[root];table=shape['table']
    _require(table['format']=='native_table_v1','unknown native table metadata format')
    _require(shape['native_type']==21 and not shape['parent_path'],'target is not an independent native table')
    rows,cols=table['rows_count'],table['columns_count']
    _require(isinstance(rows,int) and isinstance(cols,int) and rows>0 and cols>0 and rows*cols<=100000,'invalid grid size')
    heights,widths=table['row_heights_mm'],table['column_widths_mm']
    _require(len(heights)==rows and len(widths)==cols and all(math.isfinite(v) and v>0 for v in heights+widths),'invalid grid measurements')
    _require(not table['separated_borders'],'separated-border grid layout requires its own verified geometry contract')
    _require(len(table['cells'])==rows*cols,'incomplete logical grid')
    cells={(c['row'],c['column']):c for c in table['cells']}
    _require(list(cells)==[(r,c) for r in range(1,rows+1) for c in range(1,cols+1)],'missing, duplicated or misordered cells')
    visible={p:c for p,c in cells.items() if c['visible']}
    _require(len(visible)==table['cells_count'] and (1,1) in visible,'visible cell count or anchor differs')
    first=shapes[visible[1,1]['cell_shape_id']]['bounds'];origin=(first['x'],first['y'])
    owners={};expected={root};containers=set()
    for (r,c),cell in visible.items():
        rs,cs=cell['row_span'],cell['column_span']
        _require(isinstance(rs,int) and isinstance(cs,int) and rs>0 and cs>0 and r+rs-1<=rows and c+cs-1<=cols,'span is outside grid')
        _require(cell['merged']==(rs>1 or cs>1),'visible merge flag differs from span')
        for rr in range(r,r+rs):
            for cc in range(c,c+cs):
                _require((rr,cc) not in owners,'overlapping cell spans');owners[rr,cc]=(r,c)
        sid,tid=cell['cell_shape_id'],cell['text_shape_id']
        _require(sid not in containers and sid in shapes and tid in shapes,'cell/text identity missing or aliased')
        containers.add(sid);expected.update((sid,tid))
        _require(shapes[sid]['parent_path']==[root] and shapes[sid]['native_type']==21 and
                 shapes[tid]['parent_path']==[root,sid] and shapes[tid]['native_type']==6,'cell/text parent graph differs')
        _require(cell['content_scope']=='cell_shape' and cell['text']==shapes[tid]['text'],'cell text differs from actual story')
        text=shapes[tid];position=0
        for run in text['text_runs']:
            count=len(run['Text'].encode('utf-16-le'))//2
            _require(run['Start']==position and run['Length']==count and count>0,'incomplete rich text interval')
            position+=count
        _require(''.join(run['Text'] for run in text['text_runs'])==text['text'],'rich text differs from story')
        flow=text['text_flow']
        _require(flow['shape_id']==tid and flow['chain_shape_ids']==[tid] and
                 not flow.get('has_next') and not flow.get('has_previous'),'cell text has an unaccounted frame link')
        interval=flow.get('frame_interval_utf16')
        if interval is not None:
            count=interval['count'];raw=text['text'].encode('utf-16-le')
            _require(interval['start']==0 and 0<=count<=len(raw)//2 and
                     raw[:count*2].decode('utf-16-le')==flow['frame_text'],'allocated frame text differs')
        _require(flow.get('overflow',False)==text.get('text_overflow',False),'overflow readbacks disagree')
        wanted={'x':origin[0]+sum(widths[:c-1]),'y':origin[1]+sum(heights[:r-1]),
                'width':sum(widths[c-1:c+cs-1]),'height':sum(heights[r-1:r+rs-1])}
        _require(_close(cell['width_mm'],wanted['width']) and _close(cell['height_mm'],wanted['height']),'logical cell size differs')
        _bounds(shapes[sid]['bounds'],wanted)
        margins=cell['margins_mm'];text_box={'x':wanted['x']+margins['left'],'y':wanted['y']+margins['top'],
            'width':wanted['width']-margins['left']-margins['right'],'height':wanted['height']-margins['top']-margins['bottom']}
        _require(text_box['width']>0 and text_box['height']>0,'margins leave no editable text frame')
        _bounds(shapes[tid]['bounds'],text_box)
        columns=shapes[tid]['text_flow']['frame_properties']['column_widths_mm']
        _require(len(columns)==1 and _close(columns[0],text_box['width']),'text frame width differs')
        placed=cell['placed_shape_ids']
        _require(len(placed)==len(set(placed)) and tid not in placed,'placed graphics are aliased')
        direct={key for key,s in shapes.items() if s['parent_path']==[root,sid]}
        _require(direct=={tid,*placed},'cell has unaccounted content')
        for pid in placed:
            _require(pid in shapes,'placed artwork missing')
            expected.update(_parts(shapes,pid))
    _require(len(owners)==rows*cols,'uncovered logical cells')
    for pos,cell in cells.items():
        if cell['visible']:_require(owners[pos]==pos,'visible cell is covered')
        else:
            anchor=cell['spanning_cell_anchor']
            _require(cell['content_scope']=='merged_anchor' and list(reversed(owners[pos]))==anchor and
                     cell['row_span']==cell['column_span']==0,'covered cell has a different spanning anchor')
    _require(_parts(shapes,root)==expected,'unexpected table descendant')
    return table,visible,origin


def _same_shape(before,after,allowed):
    _require({k:v for k,v in before.items() if k not in allowed}==
             {k:v for k,v in after.items() if k not in allowed},'unrequested object content or style changed')


def _merged_cell(before,after):
    """A new v21 merge container materializes default no-fill metadata.

    This one observed constructor transition applies only to a newly generated
    cell with no actual paint. Existing objects and every other style stay exact.
    """
    expected=deepcopy(before)
    suffix=',100,00000000-0000-0000-0000-000000000000'
    defaults={'type':'0','primaryColor':'CMYK,USER,0,0,0,100'+suffix,
              'secondaryColor':'CMYK,USER,0,0,0,0'+suffix}
    sparse={'type':'0','overprint':'0','winding':'0'}
    old=expected.get('native_styles',{}).get('fill');new=after.get('native_styles',{}).get('fill')
    if old==defaults and new==sparse and before['shape_id']!=after['shape_id'] and before['fill']['type']==after['fill']['type']==0:
        expected['native_styles']['fill']=sparse
    _same_shape(expected,after,{'shape_id','bounds'})


def _flow(before,after):
    old,new=deepcopy(before),deepcopy(after)
    for value in (old,new):
        for key in ('shape_id','chain_shape_ids','overflow','frame_text','frame_interval_utf16'):value.pop(key,None)
        value['frame_properties'].pop('column_widths_mm',None)
    _require(old==new,'unrequested text layout properties changed')


def _sized_native_style(styles,size):
    expected=deepcopy(styles)
    # v21 stores script font sizes in 1/10000 mm; TextRange.Size is points.
    native_size=str(round(size*254000/72))
    for script in ('latin','farEast','RTL'):
        values=expected.get('character',{}).get(script)
        if isinstance(values,dict) and 'size' in values:values['size']=native_size
    return expected


def _replacement_runs(old,new_text,*,include_insertions=False):
    """Match the existing native span editor's equal ranges and caret inheritance."""
    from difflib import SequenceMatcher
    from core.fonts import utf16_boundaries
    boundaries=utf16_boundaries(old['text']);result=[];offset=0;insertions=[]
    for kind,first,last,start,end in SequenceMatcher(None,old['text'],new_text,autojunk=False).get_opcodes():
        if kind=='delete':continue
        text=new_text[start:end];count=len(text.encode('utf-16-le'))//2
        if kind=='equal':rows=slice_runs(old['text_runs'],boundaries[first],boundaries[last])
        else:
            index=first if kind=='replace' else max(0,first-1)
            index=min(index,len(boundaries)-2)
            rows=slice_runs(old['text_runs'],boundaries[index],boundaries[index+1])
            _require(len(rows)==1,'ambiguous inherited caret formatting')
            rows[0].update(Start=0,Length=count,Text=text)
            insertions.append((offset,offset+count))
        result.extend({**row,'Start':row['Start']+offset} for row in rows)
        offset+=count
    return (result,insertions) if include_insertions else result


def _native_inserted_font_resolution(wanted,actual,insertions):
    """Account for v21 resolving new CJK-caret text to the visible font.

    Corel's own InsertAfterWide changes the inserted range's Latin font and
    face version to the inherited Far East face. Existing glyphs and every
    other style field remain subject to the ordinary complete comparison.
    """
    cuts=sorted({v for rows in (wanted,actual) for row in rows
                 for v in (row['Start'],row['Start']+row['Length'])}
                | {v for pair in insertions for v in pair})
    result=[]
    for start,end in zip(cuts,cuts[1:]):
        left,right=slice_runs(wanted,start,end),slice_runs(actual,start,end)
        if len(left)!=1 or len(right)!=1:return wanted
        row=deepcopy(left[0]);observed=right[0]
        if any(lo<=start and end<=hi for lo,hi in insertions):
            source=row.get('native_styles',{}).get('character',{})
            target=observed.get('native_styles',{}).get('character',{})
            east=source.get('farEast',{});latin=source.get('latin',{});new_latin=target.get('latin',{})
            identity=('font','technology','version')
            if (str(row.get('CharSet'))=='134' and east.get('font')==row.get('Font')
                    and all(key in east and key in latin and key in new_latin for key in identity)
                    and all(new_latin[key]==east[key] for key in identity)):
                for key in identity:latin[key]=east[key]
        row['Start']=start;result.append(row)
    return result


def _text(old,new,*,changed=False,size=None,allow_overflow=False):
    # Overflow can also change frame allocation and other derived layout
    # fields. Report the direct failure before comparing those consequences.
    _require(allow_overflow or not new.get('text_overflow') or old.get('text_overflow'),'edit introduced text overflow')
    allowed={'shape_id','parent_path','bounds','text_flow','text_overflow','text_runs'}
    if changed:allowed.add('text')
    expected=deepcopy(old)
    if size is not None:
        expected['text_style']['Size']=size
        expected['native_styles']=_sized_native_style(expected['native_styles'],size)
    _same_shape(expected,new,allowed)
    _flow(old['text_flow'],new['text_flow'])
    if old['text_runs'] or not changed:
        if changed:wanted,insertions=_replacement_runs(old,new['text'],include_insertions=True)
        else:wanted,insertions=deepcopy(old['text_runs']),[]
        if size is not None:
            for row in wanted:
                row['Size']=size
                if 'native_styles' in row:row['native_styles']=_sized_native_style(row['native_styles'],size)
        if insertions:wanted=_native_inserted_font_resolution(wanted,new['text_runs'],insertions)
        detail=rich_text_difference(wanted,new['text_runs'])
        _require(detail is None,'replacement text changed protected character formatting: '+str(detail))
    if size is not None:
        _require(_close(new['text_style']['Size'],size) and all(_close(r['Size'],size) for r in new['text_runs']),'requested font size differs')


def _measurements(old,new,op):
    kind=op['op'];expected=[list(old['row_heights_mm']),list(old['column_widths_mm'])]
    axis=0 if 'row' in kind else 1
    if kind in {'table.distribute_rows','table.distribute_columns'}:
        axis=0 if kind.endswith('rows') else 1
        expected[axis]=[sum(expected[axis])/len(expected[axis])]*len(expected[axis])
    elif kind in {'table.insert_row','table.insert_column','table.delete_row','table.delete_column'}:
        word=('row','column')[axis];index=op[word+'_index'] or len(expected[axis])+1
        if '.insert_' in kind:
            value=op.get(('height_mm','width_mm')[axis],new[('row_heights_mm','column_widths_mm')[axis]][index-1])
            expected[axis].insert(index-1,value)
        else:expected[axis].pop(index-1)
    elif kind in {'table.set_row_height','table.set_column_width'}:
        index=op[('row_index','column_index')[axis]]-1;value=op[('height_mm','width_mm')[axis]]
        if op.get('resize_table',True):expected[axis][index]=value
        else:
            actual=new[('row_heights_mm','column_widths_mm')[axis]]
            _require(_close(sum(actual),sum(expected[axis])) and _close(actual[index],value),'fixed-size table measurement differs')
            expected[axis]=actual
    elif kind=='table.split_cell':
        for a,word in enumerate(('row','column')):
            index=op[word]-1;count=op[word+'s'];value=expected[a][index]
            expected[a][index:index+1]=[value/count]*count
    for key,wanted in zip(('row_heights_mm','column_widths_mm'),expected):
        _require(len(new[key])==len(wanted) and all(_close(a,b) for a,b in zip(new[key],wanted)),'row/column measurements differ')


def _mapped(cell,op):
    r,c,rs,cs=(cell[k] for k in ('row','column','row_span','column_span'));kind=op['op']
    if kind in {'table.insert_row','table.delete_row','table.insert_column','table.delete_column'}:
        axis='row' if kind.endswith('row') else 'column';index=op[axis+'_index']
        if index:
            start,span=(r,rs) if axis=='row' else (c,cs)
            if '.delete_' in kind:
                if start<=index<start+span:
                    _require(span==1,'delete across merged spans requires unmerge first');return None
                start-=start>index
            elif index<=start:start+=1
            elif index<start+span:span+=1
            if axis=='row':r,rs=start,span
            else:c,cs=start,span
    if kind=='table.split_cell':
        tr,tc=op['row'],op['column'];nr,nc=op['rows'],op['columns']
        if (r,c)==(tr,tc):rs=cs=1
        else:
            if r>tr:r+=nr-1
            elif r<=tr<r+rs:rs+=nr-1
            if c>tc:c+=nc-1
            elif c<=tc<c+cs:cs+=nc-1
    if kind=='table.unmerge_cells' and (r,c)==(op['row'],op['column']):rs=cs=1
    return r,c,rs,cs


def table_patch_permissions(previous,current,operations,results):
    permissions,created,deleted={},set(),set()
    for op,row in zip(operations,results):
        if op['op'] not in TABLE_OP_NAMES:continue
        _require(len(operations)==len(results)==1,'operation must have its own transaction')
        root=row['shape_id'];kind=op['op'];new_root=current.get(root)
        _require(new_root is not None and row['table_after']==new_root.get('table'),'after proof differs from actual table')
        new,visible,origin=_grid(current,root)
        permissions[root]={'table','bounds'}
        if kind=='table.create':
            _require(root not in previous and row['table_before'] is None,'creation identity differs')
            _require((new['rows_count'],new['columns_count'])==(op['rows'],op['columns']),'creation grid differs')
            _require(len(visible)==op['rows']*op['columns'] and all(c['row_span']==c['column_span']==1 for c in visible.values()),'creation unexpectedly merged cells')
            box=op['bounds'];_require(_close(origin[0],box['x']) and _close(origin[1],box['y']) and
                _close(sum(new['row_heights_mm']),box['height']) and _close(sum(new['column_widths_mm']),box['width']),'creation placement differs')
            for key in ('row_heights_mm','column_widths_mm'):
                if key in op:_require(all(_close(a,b) for a,b in zip(op[key],new[key])),'requested grid measurements differ')
            if op.get('name'):_require(new_root['name']==op['name'],'creation name differs')
            if op.get('layer'):_require(new_root['layer']==op['layer'],'creation layer differs')
            for pos,cell in visible.items():
                text=current[cell['text_shape_id']]
                wanted=op.get('initial_texts');wanted=wanted[pos[0]-1][pos[1]-1] if wanted is not None else ''
                _require(cell['text']==wanted and not cell['placed_shape_ids'],'initial cell content differs')
                if 'font_size_pt' in op:_require(_close(text['text_style']['Size'],op['font_size_pt']) and
                    all(_close(r['Size'],op['font_size_pt']) for r in text['text_runs']),'initial font size differs')
                _require(op.get('allow_overflow',False) or not text.get('text_overflow'),'initial text overflow')
            created.update(_parts(current,root));continue
        _require(root in previous,'edit target was replaced')
        target=op.get('shape_id') or op.get('target')
        _require(target==root or target==previous[root].get('name') and
                 sum(s.get('name')==target for s in previous.values())==1,'request refers to another target')
        old,prior,old_origin=_grid(previous,root)
        _require(row['table_before']==old,'before proof differs from actual table')
        preflight_table(op,old);_measurements(old,new,op)
        changing={'rows_count','columns_count','cells_count','row_heights_mm','column_widths_mm','cells'}
        _require({k:v for k,v in old.items() if k not in changing}==
                 {k:v for k,v in new.items() if k not in changing},'unrequested table metadata changed')
        _require(origin==old_origin and old['separated_borders']==new['separated_borders'] and
                 old['cell_spacing_mm']==new['cell_spacing_mm'],'unrequested table origin/borders changed')
        expected_bounds={**previous[root]['bounds'],
            'width':previous[root]['bounds']['width']+sum(new['column_widths_mm'])-sum(old['column_widths_mm']),
            'height':previous[root]['bounds']['height']+sum(new['row_heights_mm'])-sum(old['row_heights_mm'])}
        _bounds(new_root['bounds'],expected_bounds)
        expected_cells=set();merged=[]
        if kind=='table.merge_cells':
            merged=[c for (r,col),c in prior.items() if op['row_start']<=r<=op['row_end'] and op['column_start']<=col<=op['column_end']]
        for pos,cell in prior.items():
            if cell in merged:continue
            mapped=_mapped(cell,op)
            if mapped is None:continue
            r,c,rs,cs=mapped;after=visible.get((r,c));expected_cells.add((r,c))
            _require(after is not None and (after['row_span'],after['column_span'])==(rs,cs),'cell identity/span mapping differs')
            selected=pos==(op.get('row'),op.get('column'))
            for key in ('cell_shape_id','text_shape_id','placed_shape_ids','margins_mm','equal_margins','text',
                        'horizontal_alignment','vertical_alignment'):
                if key not in cell and key not in after:continue
                if key=='text' and kind=='table.set_cell_text' and pos==(op['row'],op['column']):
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
            sid,tid=cell['cell_shape_id'],cell['text_shape_id']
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
            changed=kind=='table.set_cell_text' and pos==(op['row'],op['column'])
            expected_text=deepcopy(previous[tid])
            if selected and kind=='table.set_cell_alignment':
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
            # Placed artwork is preserved in full. Unsupported native relocation
            # fails rather than dropping its style/curve fields from protection.
            for pid in cell['placed_shape_ids']:
                for key in _parts(previous,pid):_require(key in current and previous[key]==current[key],'placed artwork changed')
        if merged:
            pos=(op['row_start'],op['column_start']);expected_cells.add(pos);anchor=visible.get(pos)
            _require(anchor is not None and (anchor['row_span'],anchor['column_span'])==
                (op['row_end']-op['row_start']+1,op['column_end']-op['column_start']+1),'merged span differs')
            texts=[c for c in merged if c['text']];wanted='\r'.join(c['text'] for c in texts)
            _require(anchor['text']==wanted,'merge lost text')
            target=current[anchor['text_shape_id']];offset=0
            for cell in texts:
                length=len(cell['text'].encode('utf-16-le'))//2
                _require(same_rich_text(previous[cell['text_shape_id']]['text_runs'],slice_runs(target['text_runs'],offset,offset+length)),'merge reset character formatting')
                offset+=length+1
            first=merged[0]
            _merged_cell(previous[first['cell_shape_id']],current[anchor['cell_shape_id']])
            _same_shape(previous[first['text_shape_id']],target,{'shape_id','parent_path','bounds','text','text_runs','text_flow','text_overflow'})
            _flow(previous[first['text_shape_id']]['text_flow'],target['text_flow'])
            _require(not target.get('text_overflow') or any(previous[c['text_shape_id']].get('text_overflow') for c in merged),'merge introduced overflow')
            _require(anchor['margins_mm']==first['margins_mm'] and anchor['equal_margins']==first['equal_margins'],'merge changed margins')
            placed=[pid for c in merged for pid in c['placed_shape_ids']]
            _require(anchor['placed_shape_ids']==placed,'merge lost placed artwork')
            for cell in merged:
                prefix=[root,cell['cell_shape_id']]
                for pid in cell['placed_shape_ids']:
                    for key in _parts(previous,pid):
                        wanted_shape=deepcopy(previous[key]);wanted_shape['parent_path']=[root,anchor['cell_shape_id'],*wanted_shape['parent_path'][len(prefix):]]
                        _require(current.get(key)==wanted_shape,'merge changed placed artwork');permissions[key]={'parent_path'}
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
        old_ids,new_ids=_parts(previous,root),_parts(current,root)
        created.update(new_ids-old_ids);deleted.update(old_ids-new_ids)
    return permissions,created,deleted
