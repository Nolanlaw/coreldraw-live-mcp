"""Grid invariants, identities and merges."""
from copy import deepcopy
from collections import defaultdict
from itertools import accumulate
import math
from core.flow_runs import _utf16_slice


def _require(condition,message):
    if not condition:raise RuntimeError('PRESERVATION_FAILED: table '+message)


def _close(a,b):
    return isinstance(a,(int,float)) and isinstance(b,(int,float)) and math.isfinite(a) and math.isfinite(b) and abs(a-b)<=.00011


def _bounds(actual,wanted):
    _require(actual.keys()==wanted.keys() and all(_close(actual[k],v) for k,v in wanted.items()),'cell/frame geometry differs from the grid')


def _utf16_length(text):
    return len(text) if text.isascii() else len(text.encode('utf-16-le')) // 2


def _shape_index(shapes, root):
    """Index direct children and placed artwork in one pass through the parent paths."""
    children = defaultdict(set)
    parts = defaultdict(set)
    parts[root].add(root)
    for sid, shape in shapes.items():
        path = tuple(shape.get('parent_path', ()))
        if root not in path:
            continue
        children[path].add(sid)
        parts[root].add(sid)
        # Placed objects are direct children of a cell. Keep their entire subtrees.
        if len(path) >= 2 and path[0] == root:
            parts[path[2] if len(path) > 2 else sid].add(sid)
    return children, parts


def _logical_grid(shape):
    table = shape['table']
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
    return table, cells, visible


def _grid_origin(shapes, root, anchor):
    sid = anchor.get("cell_shape_id")
    cell = shapes.get(sid) if isinstance(sid, (str, int)) else None
    _require(cell is not None and cell.get("shape_id", sid) == sid
             and cell.get("parent_path") == [root] and cell.get("native_type") == 21,
             "cell/text identity missing or aliased at first cell")
    box = cell.get("bounds")
    _require(isinstance(box, dict) and all(_close(box.get(k), box.get(k)) for k in ("x", "y", "width", "height")),
             "cell/frame geometry missing or nonfinite at first cell")
    return box["x"], box["y"]


def _claim_span(owners, pos, cell, rows, cols):
    r,c=pos
    rs,cs=cell['row_span'],cell['column_span']
    _require(isinstance(rs,int) and isinstance(cs,int) and rs>0 and cs>0 and r+rs-1<=rows and c+cs-1<=cols,'span is outside grid')
    _require(cell['merged']==(rs>1 or cs>1),'visible merge flag differs from span')
    if rs == cs == 1:
        _require(pos not in owners, 'overlapping cell spans')
        owners[pos] = pos
    else:
        for rr in range(r,r+rs):
            for cc in range(c,c+cs):
                _require((rr,cc) not in owners,'overlapping cell spans');owners[rr,cc]=pos


class _TableFrameError(RuntimeError, UnicodeDecodeError):
    """A preservation error retaining the original codec fields for legacy callers."""

    def __str__(self):
        return "PRESERVATION_FAILED: table allocated frame text splits a Unicode scalar"


def _check_story(text, tid):
    position = 0
    runs = text['text_runs']
    for run in runs:
        count = _utf16_length(run['Text'])
        _require(run['Start']==position and run['Length']==count and count>0,'incomplete rich text interval')
        position+=count
    story = runs[0]['Text'] if len(runs) == 1 else ''.join(run['Text'] for run in runs)
    _require(story == text['text'], 'rich text differs from story')
    flow=text['text_flow']
    _require(flow['shape_id']==tid and flow['chain_shape_ids']==[tid] and
             not flow.get('has_next') and not flow.get('has_previous'),'cell text has an unaccounted frame link')
    interval=flow.get('frame_interval_utf16')
    if interval is not None:
        # position is the verified UTF-16 length, including astral pairs.
        count = interval.get('count')
        _require(interval.get('start') == 0 and type(count) is int and 0 <= count <= position,
                 'allocated frame text differs')
        try:
            prefix = story if count == position else _utf16_slice(story, 0, count)
        except UnicodeDecodeError as exc:
            raise _TableFrameError(*exc.args) from exc
        _require(prefix == flow['frame_text'], 'allocated frame text differs')
    _require(isinstance(flow.get('overflow'),bool) and flow['overflow'] is text.get('text_overflow'),
             'overflow readbacks disagree or are unknown')


def _check_geometry(shapes, cell, origin, row_prefix, col_prefix):
    r, c = cell['row'], cell['column']
    rs, cs = cell['row_span'], cell['column_span']
    sid, tid = cell['cell_shape_id'], cell['text_shape_id']
    wanted={'x':origin[0]+col_prefix[c-1],'y':origin[1]+row_prefix[r-1],
            'width':col_prefix[c+cs-1]-col_prefix[c-1],'height':row_prefix[r+rs-1]-row_prefix[r-1]}
    _require(_close(cell['width_mm'],wanted['width']) and _close(cell['height_mm'],wanted['height']),'logical cell size differs')
    _bounds(shapes[sid]['bounds'],wanted)
    margins=cell['margins_mm'];text_box={'x':wanted['x']+margins['left'],'y':wanted['y']+margins['top'],
        'width':wanted['width']-margins['left']-margins['right'],'height':wanted['height']-margins['top']-margins['bottom']}
    _require(text_box['width']>0 and text_box['height']>0,'margins leave no editable text frame')
    _bounds(shapes[tid]['bounds'],text_box)
    columns=shapes[tid]['text_flow']['frame_properties']['column_widths_mm']
    _require(len(columns)==1 and _close(columns[0],text_box['width']),'text frame width differs')


def _check_coverage(cells, owners):
    _require(len(owners) == len(cells), 'uncovered logical cells')
    for pos,cell in cells.items():
        if cell['visible']:_require(owners[pos]==pos,'visible cell is covered')
        else:
            anchor=cell['spanning_cell_anchor']
            _require(cell['content_scope']=='merged_anchor' and list(reversed(owners[pos]))==anchor and
                     cell['row_span']==cell['column_span']==0,'covered cell has a different spanning anchor')


def _grid(shapes,root,index=None):
    table, cells, visible = _logical_grid(shapes[root])
    rows, cols = table['rows_count'], table['columns_count']
    heights, widths = table['row_heights_mm'], table['column_widths_mm']
    origin = _grid_origin(shapes, root, visible[1, 1])
    children, parts = index if index is not None else _shape_index(shapes, root)
    row_prefix = list(accumulate(heights, initial=0))
    col_prefix = list(accumulate(widths, initial=0))
    owners={};expected={root};containers=set()
    for pos,cell in visible.items():
        _claim_span(owners, pos, cell, rows, cols)
        sid,tid=cell['cell_shape_id'],cell['text_shape_id']
        _require(sid not in containers and sid in shapes and tid in shapes,'cell/text identity missing or aliased')
        containers.add(sid);expected.update((sid,tid))
        _require(shapes[sid]['parent_path']==[root] and shapes[sid]['native_type']==21 and
                 shapes[tid]['parent_path']==[root,sid] and shapes[tid]['native_type']==6,'cell/text parent graph differs')
        _require(cell['content_scope']=='cell_shape' and cell['text']==shapes[tid]['text'],'cell text differs from actual story')
        _check_story(shapes[tid], tid)
        _check_geometry(shapes, cell, origin, row_prefix, col_prefix)
        placed=cell['placed_shape_ids']
        _require(not placed or len(placed)==len(set(placed)) and tid not in placed,'placed graphics are aliased')
        direct=children[root,sid]
        _require(direct=={tid,*placed},'cell has unaccounted content')
        for pid in placed:
            _require(pid in shapes,'placed artwork missing')
            expected.update(parts[pid])
    _check_coverage(cells, owners)
    _require(parts[root]==expected,'unexpected table descendant')
    return table,visible,origin


def _same_except(before, after, allowed):
    if before == after:
        return True
    # Test membership in both directions. A missing field differs from null.
    return (all(k in allowed or (k in after and v == after[k]) for k, v in before.items())
            and all(k in before or k in allowed for k in after))


def _same_shape(before,after,allowed):
    _require(_same_except(before, after, allowed), 'unrequested object content or style changed')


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
