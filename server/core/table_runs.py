"""Story slices, font resolution and coordinate maps."""
from bisect import bisect_left, bisect_right
from copy import deepcopy
from core.flow_runs import (
    _contiguous_extent, _interval_row, _paired_intervals, rich_text_difference, slice_runs,
)
from core.table_grid import _require, _close, _utf16_length, _grid, _same_except, _same_shape


def _flow(before,after):
    derived = {'shape_id', 'chain_shape_ids', 'overflow', 'frame_text', 'frame_interval_utf16', 'frame_properties'}
    _require(_same_except(before, after, derived) and
             _same_except(before['frame_properties'], after['frame_properties'], {'column_widths_mm'}),
             'unrequested text layout properties changed')


def _sized_native_style(styles,size):
    expected=deepcopy(styles)
    # v21 stores script font sizes in 1/10000 mm; TextRange.Size is points.
    native_size=str(round(size*254000/72))
    for script in ('latin','farEast','RTL'):
        values=expected.get('character',{}).get(script)
        if isinstance(values,dict) and 'size' in values:values['size']=native_size
    return expected


def _story_slicer(runs):
    """Slice repeatedly from a story whose run order was checked by _grid."""
    starts = [row['Start'] for row in runs]
    encoded = {}

    def take(start, end):
        first = max(0, bisect_right(starts, start) - 1)
        stop = bisect_left(starts, end)
        if stop == first + 1 and end <= starts[first] + runs[first]['Length']:
            return [_interval_row(runs[first], start, end, encoded)]
        return slice_runs(runs[first:stop], start, end)

    return take


def _replacement_runs(old,new_text,*,include_insertions=False):
    """Match the existing native span editor's equal ranges and caret inheritance."""
    from difflib import SequenceMatcher
    from core.fonts import utf16_boundaries
    boundaries = range(len(old['text']) + 1) if old['text'].isascii() else utf16_boundaries(old['text'])
    take = _story_slicer(old['text_runs'])
    result=[];offset=0;insertions=[]
    for kind,first,last,start,end in SequenceMatcher(None,old['text'],new_text,autojunk=False).get_opcodes():
        if kind=='delete':continue
        text=new_text[start:end];count=_utf16_length(text)
        if kind=='equal':rows=take(boundaries[first],boundaries[last])
        else:
            index=first if kind=='replace' else max(0,first-1)
            index=min(index,len(boundaries)-2)
            rows=take(boundaries[index],boundaries[index+1])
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
    extent = _contiguous_extent(wanted)
    if extent is None or extent != _contiguous_extent(actual):
        return wanted
    # _replacement_runs emits a separate wanted row for every insertion.
    # The paired sweep therefore also visits both ends of each insertion.
    encoded = {}
    insertion = 0
    result=[]
    for start, end, original, observed in _paired_intervals(wanted, actual, extent):
        row = _interval_row(original, start, end, encoded)
        while insertion < len(insertions) and start >= insertions[insertion][1]:
            insertion += 1
        if insertion < len(insertions) and insertions[insertion][0] <= start < end <= insertions[insertion][1]:
            source=row.get('native_styles',{}).get('character',{})
            target=observed.get('native_styles',{}).get('character',{})
            east=source.get('farEast',{});latin=source.get('latin',{});new_latin=target.get('latin',{})
            identity=('font','technology','version')
            if (str(row.get('CharSet'))=='134' and east.get('font')==row.get('Font')
                    and all(key in east and key in latin and key in new_latin for key in identity)
                    and all(new_latin[key]==east[key] for key in identity)):
                row = deepcopy(row)
                for key in identity:
                    row['native_styles']['character']['latin'][key] = east[key]
        row['Start']=start;result.append(row)
    return result


def _text(old,new,*,changed=False,size=None,allow_overflow=False):
    # Overflow can also change frame allocation and other derived layout
    # fields. Report the direct failure before comparing those consequences.
    _require(allow_overflow or not new.get('text_overflow') or old.get('text_overflow'),'edit introduced text overflow')
    allowed={'shape_id','parent_path','bounds','text_flow','text_overflow','text_runs'}
    if changed:allowed.add('text')
    expected=old
    if size is not None:
        expected = {**old, 'text_style': {**old['text_style'], 'Size': size},
                    'native_styles': _sized_native_style(old['native_styles'], size)}
    _same_shape(expected,new,allowed)
    _flow(old['text_flow'],new['text_flow'])
    if old['text_runs'] or not changed:
        if changed:wanted,insertions=_replacement_runs(old,new['text'],include_insertions=True)
        else:wanted,insertions=old['text_runs'],[]
        if size is not None:
            wanted = [row.copy() for row in wanted]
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
            original = expected[axis]
            total = sum(original)
            _require(len(actual)==len(original) and _close(sum(actual),total) and
                     _close(actual[index],value),'fixed-size table measurement differs')
            # Preserve the proportions of all non-target bands within the remaining extent.
            if len(original) > 1:
                _require(0 < value < total, 'fixed-size table has no remaining space')
                factor = (total-value)/(total-original[index])
                expected[axis] = [value if i==index else v*factor for i,v in enumerate(original)]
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
