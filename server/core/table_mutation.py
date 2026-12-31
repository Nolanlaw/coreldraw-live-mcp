"""Preflight dispatch and native edits."""
from core.contract_base import Bounds, Model
from core.constants import SOURCE
from core.fonts import validate_native_text
from core.text_edits import _set_text_content, _set_text_size
from core.table_models import TABLE_MODELS
from core.table_binding import table_api, _items, _mm
from core.table_readback import read_table


def _check_indices(op, state, rows, columns):
    name = op["op"]
    for axis,count in (('row',rows),('column',columns)):
        key=axis+'_index'
        if key in op:
            insertion=name=='table.insert_'+axis
            if not (0 if insertion else 1)<=op[key]<=count+(1 if insertion else 0):
                raise ValueError('Table index is outside the native grid')
            if name=='table.delete_'+axis and count==1:
                raise ValueError('Cannot delete the final row or column')
            if name=='table.delete_'+axis:
                for cell in state['cells']:
                    if not cell.get('visible', True):
                        continue
                    merged = cell.get('merged') or cell.get('row_span', 1)>1 or cell.get('column_span', 1)>1
                    if merged and cell[axis] <= op[key] < cell[axis] + cell.get(axis+'_span', 1):
                        raise ValueError('Cannot delete across a merged cell. Unmerge it first.')


def _check_cell(op, state, rows, columns):
    name = op["op"]
    if 'row' in op:
        row,column=op['row'],op['column']
        if row>rows or column>columns:raise ValueError('Cell is outside the table')
        cell=state['cells'][(row-1)*columns+column-1]
        if not cell['visible']:raise ValueError('Use the spanning anchor for a covered cell')
        if name=='table.set_cell_margins' and (op['left_mm']+op['right_mm']>=cell['width_mm'] or
                op['top_mm']+op['bottom_mm']>=cell['height_mm']):
            raise ValueError('Margins must leave a positive editable cell frame')
        if name=='table.unmerge_cells' and not cell['merged']:
            raise ValueError('The selected cell is not merged')
        if name=='table.split_cell' and (rows+op['rows']-1)*(columns+op['columns']-1)>100000:
            raise ValueError('Split exceeds complete cell inspection scope')


def _check_merge(op, state, rows, columns):
    cs,rs,ce,re=(op[k] for k in ('column_start','row_start','column_end','row_end'))
    if ce>columns or re>rows:raise ValueError('Merge rectangle is outside the table')
    visible=0
    for cell in state['cells']:
        c,r=cell['column'],cell['row']
        if cs<=c<=ce and rs<=r<=re:
            if cell['visible']:
                if c+cell['column_span']-1>ce or r+cell['row_span']-1>re:
                    raise ValueError('Merge rectangle cuts across an existing span')
                visible+=1
            else:
                ac,ar=cell['spanning_cell_anchor']
                if not (cs<=ac<=ce and rs<=ar<=re):
                    raise ValueError('Merge rectangle excludes an existing spanning anchor')
    if visible<2:raise ValueError('Merge rectangle already has a single anchor')


def preflight_table(operation,state=None):
    values=operation.model_dump(exclude_none=True) if isinstance(operation,Model) else dict(operation)
    if values.get('op') not in TABLE_MODELS:
        raise ValueError('Unknown table operation')
    model=TABLE_MODELS[values['op']].model_validate(values)
    op=model.model_dump(exclude_none=True);name=op['op']
    # Offline reference snapshots target v21 even before a type library is loaded.
    major = SOURCE.get("major", 21)
    if name=='table.create':
        for row in op.get('initial_texts', ()):
            for text in row:
                validate_native_text(text, major)
        return op
    if name=='table.set_cell_text':
        validate_native_text(op['text'], major)
    if state is None:raise ValueError('Inspect a native table before editing it')
    rows,columns=state['rows_count'],state['columns_count']
    _check_indices(op, state, rows, columns)
    _check_cell(op, state, rows, columns)
    if name in {'table.insert_row','table.insert_column'}:
        if (rows+(name=='table.insert_row'))*(columns+(name=='table.insert_column'))>100000:
            raise ValueError('Insertion exceeds complete cell inspection scope')
    if name=='table.merge_cells':
        _check_merge(op, state, rows, columns)
    return op


def _create_table(doc, geo, op):
    bounds=Bounds.model_validate(op['bounds'])
    left,bottom,right,top=geo.rectangle(bounds)
    layer=doc.ActivePage.Layers(op['layer']) if op.get('layer') else doc.ActiveLayer
    # The pywin32 generated ParamArray wrapper takes expanded positional
    # values. Installed v21 uses left, top, right, bottom, columns, rows.
    shape=layer.CreateCustomShape('Table',left,top,right,bottom,op['columns'],op['rows'])
    if op.get('name'):shape.Name=op['name']
    table=table_api(shape)
    if table is None:raise RuntimeError('TABLE_CREATE_FAILED: native result is not a table')
    for i,value in enumerate(op.get('row_heights_mm') or (),1):
        table.Rows.Item(i).SetHeight(value/geo.factor,True)
    for i,value in enumerate(op.get('column_widths_mm') or (),1):
        table.Columns.Item(i).SetWidth(value/geo.factor,True)
    texts=op.get('initial_texts')
    if texts is not None or op.get('font_size_pt') is not None:
        for row in range(1,op['rows']+1):
            for column in range(1,op['columns']+1):
                text=table.Cell(column,row).TextShape.Text
                if texts is not None:_set_text_content(text,texts[row-1][column-1])
                if op.get('font_size_pt') is not None:_set_text_size(text,op['font_size_pt'])
    return shape


def _edit_cells(table, doc, geo, op):
    name = op["op"]
    if name=='table.set_cell_text':
        text=table.Cell(op['column'],op['row']).TextShape.Text
        _set_text_content(text,op['text'])
        if op.get('font_size_pt') is not None:_set_text_size(text,op['font_size_pt'])
    elif name=='table.merge_cells':
        table.CellRange(op['column_start'],op['row_start'],op['column_end'],op['row_end']).Merge()
    elif name=='table.unmerge_cells':table.Cell(op['column'],op['row']).Unmerge()
    elif name=='table.split_cell':table.Cell(op['column'],op['row']).Split(op['columns'],op['rows'])
    elif name=='table.set_cell_margins':
        table.Cell(op['column'],op['row']).SetMargins(*(op[key+'_mm']/geo.factor for key in ('left','top','right','bottom')))
    elif name=='table.set_cell_fill':
        color=doc.Application.CreateRGBColor(*op['rgb'])
        table.Cell(op['column'],op['row']).Fill.ApplyUniformFill(color)
    elif name=='table.set_cell_alignment':
        text=table.Cell(op['column'],op['row']).TextShape.Text
        if 'horizontal' in op:
            from core.appearance import ALIGNMENTS
            text.Story.Alignment=ALIGNMENTS[op['horizontal']]
        if 'vertical' in op:text.Frame.VerticalAlignment={'top':0,'center':1,'bottom':2}[op['vertical']]


def _edit_table(table, before, doc, geo, op):
    name = op["op"]
    if name=='table.insert_row':
        index=op['row_index'];native_index=0 if index==before['rows_count']+1 else index
        table.AddRow(native_index)
        if op.get('height_mm') is not None:
            table.Rows.Item(index or int(table.Rows.Count)).SetHeight(op['height_mm']/geo.factor,True)
    elif name=='table.delete_row':table.Rows.Item(op['row_index']).Delete()
    elif name=='table.set_row_height':
        table.Rows.Item(op['row_index']).SetHeight(op['height_mm']/geo.factor,op['resize_table'])
    elif name=='table.insert_column':
        index=op['column_index'];native_index=0 if index==before['columns_count']+1 else index
        table.AddColumn(native_index)
        if op.get('width_mm') is not None:
            table.Columns.Item(index or int(table.Columns.Count)).SetWidth(op['width_mm']/geo.factor,True)
    elif name=='table.delete_column':table.Columns.Item(op['column_index']).Delete()
    elif name=='table.set_column_width':
        table.Columns.Item(op['column_index']).SetWidth(op['width_mm']/geo.factor,op['resize_table'])
    elif name in {'table.distribute_rows','table.distribute_columns'}:
        rows=name=='table.distribute_rows';collection=table.Rows if rows else table.Columns
        values=before['row_heights_mm' if rows else 'column_widths_mm']
        wanted=sum(values)/len(values)/geo.factor
        for item in _items(collection):
            if rows:item.SetHeight(wanted,True)
            else:item.SetWidth(wanted,True)
    else:
        _edit_cells(table, doc, geo, op)


def apply_table(shape,operation,doc,geo):
    """Apply one prevalidated native table edit; the transaction verifies proofs."""
    before=read_table(shape,geo) if shape is not None else None
    op=preflight_table(operation,before);name=op['op']
    if name=='table.create':
        shape = _create_table(doc, geo, op)
    else:
        _edit_table(table_api(shape), before, doc, geo, op)
    return shape,{'table_before':before,'table_after':read_table(shape,geo)}
