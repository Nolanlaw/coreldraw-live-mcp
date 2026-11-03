"""Logical native TableShape metadata, alongside the existing full shape tree.

Native v21 exposes each visible cell as a custom child shape. The ordinary
inspector already reads those cells' complete styles, text and placed graphics.
This reader binds them to logical coordinates without duplicating paint readers.
"""
import math
from functools import lru_cache
from typing import Literal
from pydantic import Field,model_validator
from core.contract_base import Bounds,Model,Target,ParagraphText


class CreateTable(Model):
    op: Literal['table.create'] = 'table.create'
    bounds: Bounds
    rows: int = Field(ge=1,le=1000)
    columns: int = Field(ge=1,le=1000)
    name: str = ''
    layer: str = ''
    initial_texts: list[list[ParagraphText]] | None = None
    row_heights_mm: list[float] | None = None
    column_widths_mm: list[float] | None = None
    font_size_pt: float | None = Field(default=None,gt=0,le=1000)
    allow_overflow: bool = False

    @model_validator(mode='after')
    def grid(self):
        if self.rows*self.columns>100000:
            raise ValueError('Table exceeds complete cell inspection scope')
        if self.initial_texts is not None and (len(self.initial_texts)!=self.rows or
                any(len(row)!=self.columns for row in self.initial_texts)):
            raise ValueError('Initial text must be a complete rectangular rows-by-columns grid')
        for values,count,total in ((self.row_heights_mm,self.rows,self.bounds.height),
                                   (self.column_widths_mm,self.columns,self.bounds.width)):
            if values is not None and (len(values)!=count or any(value<=0 for value in values) or
                    not math.isclose(sum(values),total,rel_tol=0,abs_tol=0.00001)):
                raise ValueError('Positive row/column measurements must match the requested frame')
        return self


class CellTarget(Target):
    row: int = Field(ge=1)
    column: int = Field(ge=1)


class SetTableCellText(CellTarget):
    op: Literal['table.set_cell_text'] = 'table.set_cell_text'
    text: ParagraphText
    font_size_pt: float | None = Field(default=None,gt=0,le=1000)
    allow_overflow: bool = False


class InsertTableRow(Target):
    op: Literal['table.insert_row'] = 'table.insert_row'
    row_index: int = Field(default=0,ge=0)
    height_mm: float | None = Field(default=None,gt=0)


class DeleteTableRow(Target):
    op: Literal['table.delete_row'] = 'table.delete_row'
    row_index: int = Field(ge=1)


class SetTableRowHeight(Target):
    op: Literal['table.set_row_height'] = 'table.set_row_height'
    row_index: int = Field(ge=1)
    height_mm: float = Field(gt=0)
    resize_table: bool = True


class InsertTableColumn(Target):
    op: Literal['table.insert_column'] = 'table.insert_column'
    column_index: int = Field(default=0,ge=0)
    width_mm: float | None = Field(default=None,gt=0)


class DeleteTableColumn(Target):
    op: Literal['table.delete_column'] = 'table.delete_column'
    column_index: int = Field(ge=1)


class SetTableColumnWidth(Target):
    op: Literal['table.set_column_width'] = 'table.set_column_width'
    column_index: int = Field(ge=1)
    width_mm: float = Field(gt=0)
    resize_table: bool = True


class MergeTableCells(Target):
    op: Literal['table.merge_cells'] = 'table.merge_cells'
    column_start: int = Field(ge=1)
    row_start: int = Field(ge=1)
    column_end: int = Field(ge=1)
    row_end: int = Field(ge=1)

    @model_validator(mode='after')
    def rectangle(self):
        if (self.column_end<self.column_start or self.row_end<self.row_start or
                (self.column_end,self.row_end)==(self.column_start,self.row_start)):
            raise ValueError('Merge requires a nonempty rectangle containing multiple cells')
        return self


class UnmergeTableCells(CellTarget):
    op: Literal['table.unmerge_cells'] = 'table.unmerge_cells'


class SplitTableCell(CellTarget):
    op: Literal['table.split_cell'] = 'table.split_cell'
    columns: int = Field(ge=1,le=1000)
    rows: int = Field(ge=1,le=1000)

    @model_validator(mode='after')
    def subdivisions(self):
        if self.columns*self.rows<2:
            raise ValueError('Split needs at least two subdivisions')
        return self


class SetTableCellMargins(CellTarget):
    op: Literal['table.set_cell_margins'] = 'table.set_cell_margins'
    left_mm: float = Field(ge=0)
    top_mm: float = Field(ge=0)
    right_mm: float = Field(ge=0)
    bottom_mm: float = Field(ge=0)
    allow_overflow: bool = False


class SetTableCellFill(CellTarget):
    op: Literal['table.set_cell_fill'] = 'table.set_cell_fill'
    rgb: tuple[int,int,int]

    @model_validator(mode='after')
    def color(self):
        if any(not 0<=v<=255 for v in self.rgb):raise ValueError('RGB channels must be0..255')
        return self


class SetTableCellAlignment(CellTarget):
    op: Literal['table.set_cell_alignment'] = 'table.set_cell_alignment'
    horizontal: Literal['left','center','right','justify'] | None = None
    vertical: Literal['top','center','bottom'] | None = None
    allow_overflow: bool = False

    @model_validator(mode='after')
    def requested(self):
        if self.horizontal is None and self.vertical is None:raise ValueError('Request an alignment')
        return self


class DistributeTableRows(Target):
    op: Literal['table.distribute_rows'] = 'table.distribute_rows'
    allow_overflow: bool = False


class DistributeTableColumns(Target):
    op: Literal['table.distribute_columns'] = 'table.distribute_columns'
    allow_overflow: bool = False


TABLE_MODELS = {model.model_fields['op'].default:model for model in
    (CreateTable,SetTableCellText,InsertTableRow,DeleteTableRow,SetTableRowHeight,
     InsertTableColumn,DeleteTableColumn,SetTableColumnWidth,MergeTableCells,
     UnmergeTableCells,SplitTableCell,SetTableCellMargins,SetTableCellFill,
     SetTableCellAlignment,DistributeTableRows,DistributeTableColumns)}
TABLE_OP_NAMES = frozenset(TABLE_MODELS)


def preflight_table(operation,state=None):
    values=operation.model_dump(exclude_none=True) if isinstance(operation,Model) else dict(operation)
    if values.get('op') not in TABLE_MODELS:
        raise ValueError('Unknown table operation')
    model=TABLE_MODELS[values['op']].model_validate(values)
    op=model.model_dump(exclude_none=True);name=op['op']
    if name=='table.create':return op
    if state is None:raise ValueError('Inspect a native table before editing it')
    rows,columns=state['rows_count'],state['columns_count']
    for axis,count in (('row',rows),('column',columns)):
        key=axis+'_index'
        if key in op:
            insertion=name=='table.insert_'+axis
            if not (0 if insertion else 1)<=op[key]<=count+(1 if insertion else 0):
                raise ValueError('Table index is outside the native grid')
            if name=='table.delete_'+axis and count==1:
                raise ValueError('Cannot delete the final row or column')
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
    if name in {'table.insert_row','table.insert_column'}:
        if (rows+(name=='table.insert_row'))*(columns+(name=='table.insert_column'))>100000:
            raise ValueError('Insertion exceeds complete cell inspection scope')
    if name=='table.merge_cells':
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
    return op


@lru_cache(maxsize=1)
def _table_class():
    """Generate the installed SDK binding in this project's output, not global gen_py."""
    import hashlib
    import importlib.util
    import os
    import sys
    from pathlib import Path
    import pythoncom
    import pywintypes
    from win32com.client import genpy, makepy

    library_id = pywintypes.IID('{D3BDB528-11F5-4B19-A632-544B47C6E000}')
    source = Path(pythoncom.QueryPathOfRegTypeLib(library_id, 1, 0, 0))
    stamp = hashlib.sha256(source.read_bytes() + sys.implementation.cache_tag.encode()
                           + str(genpy.makepy_version).encode()).hexdigest()[:20]
    root = Path(__file__).resolve().parents[2] / 'output' / '.table-binding'
    root.mkdir(parents=True, exist_ok=True)
    generated = root / ('TableToolOM_' + stamp + '.py')
    if not generated.is_file():
        temporary = generated.with_suffix('.' + str(os.getpid()) + '.tmp')
        try:
            with temporary.open('w', encoding='utf-8') as output:
                makepy.GenerateFromTypeLibSpec(pythoncom.LoadTypeLib(str(source)),
                                              file=output, bForDemand=False)
            temporary.replace(generated)
        finally:
            temporary.unlink(missing_ok=True)
    spec = importlib.util.spec_from_file_location('_corel_table_' + stamp, generated)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(spec.name, None)
        raise
    return module.ITableShape


def table_api(shape, *, typed=False):
    """Use the existing custom IDispatch; no class activation or registration."""
    if int(shape.Type) != 21:
        return None
    custom = shape.Custom
    if str(custom.TypeID) != 'Table':
        return None
    if hasattr(custom, '_oleobj_'):
        if typed:
            binding = _table_class()
            for name in ('TypeID', 'Rows', 'Columns', 'Cells', 'CellSpacingX', 'SeparatedBorders'):
                if custom._oleobj_.GetIDsOfNames(name) != binding._prop_map_get_[name][0]:
                    raise RuntimeError('TABLE_BINDING_MISMATCH: installed interface ' + name)
            return binding(custom._oleobj_)
        from win32com.client.dynamic import DumbDispatch
        return DumbDispatch(custom._oleobj_)
    return custom


def _items(collection):
    return [collection.Item(i) for i in range(1, int(collection.Count) + 1)]


def _mm(value, geo):
    result = float(value) * geo.factor
    if not math.isfinite(result):
        raise RuntimeError('TABLE_READ_FAILED: nonfinite native measurement')
    return round(result, 5)


def read_table(shape, geo):
    table = table_api(shape, typed=True)
    if table is None:
        return None
    rows, columns = int(table.Rows.Count), int(table.Columns.Count)
    if rows < 1 or columns < 1 or rows * columns > 100000:
        raise RuntimeError('TABLE_READ_FAILED: grid outside complete inspection scope')
    # Native table children are cell containers. TextShape is distinct from
    # Cell.Shapes, which holds only graphics placed inside that cell.
    containers = _items(shape.Shapes)
    text_parents = {}
    for container in containers:
        for child in _items(container.Shapes):
            sid = str(child.StaticID)
            if sid in text_parents:
                raise RuntimeError('TABLE_READ_FAILED: ambiguous cell child identity')
            text_parents[sid] = str(container.StaticID)
    result = {'format': 'native_table_v1', 'rows_count': rows, 'columns_count': columns,
              'cells_count': int(table.Cells.Count),
              'row_heights_mm': [_mm(row.Height, geo) for row in _items(table.Rows)],
              'column_widths_mm': [_mm(column.Width, geo) for column in _items(table.Columns)],
              'separated_borders': bool(table.SeparatedBorders),
              'cell_spacing_mm': [_mm(table.CellSpacingX, geo), _mm(table.CellSpacingY, geo)],
              'cells': []}
    visible_ids = set()
    for row in range(1, rows + 1):
        for column in range(1, columns + 1):
            cell = table.Cell(column, row)
            if cell is None or (int(cell.ColumnIndex), int(cell.RowIndex)) != (column, row):
                raise RuntimeError('TABLE_READ_FAILED: missing or misindexed native cell')
            visible = bool(cell.Visible)
            entry = {'row': row, 'column': column, 'visible': visible,
                     'merged': bool(cell.Merged), 'row_span': int(cell.RowSpan),
                     'column_span': int(cell.ColumnSpan),
                     'width_mm': _mm(cell.Width, geo), 'height_mm': _mm(cell.Height, geo)}
            if not visible:
                # v21 raises RPC_E_SERVERFAULT for covered Cell.Shapes. Its
                # content belongs to the spanning anchor's native child tree.
                anchor = cell.SpanningCell
                ac, ar = int(anchor.ColumnIndex), int(anchor.RowIndex)
                if not (1 <= ac <= columns and 1 <= ar <= rows) or (ac, ar) == (column, row):
                    raise RuntimeError('TABLE_READ_FAILED: invalid merged anchor')
                entry.update(content_scope='merged_anchor', spanning_cell_anchor=[ac, ar])
            else:
                text = cell.TextShape
                text_id = str(text.StaticID)
                parent = text_parents.get(text_id)
                if parent is None or parent in visible_ids:
                    raise RuntimeError('TABLE_READ_FAILED: cell content is missing or aliased')
                visible_ids.add(parent)
                entry.update(content_scope='cell_shape', cell_shape_id=parent,
                             text_shape_id=text_id, text=str(text.Text.Story.Text),
                             placed_shape_ids=[str(s.StaticID) for s in _items(cell.Shapes)],
                             margins_mm={key: _mm(getattr(cell, key.title()+'Margin'), geo)
                                         for key in ('left', 'top', 'right', 'bottom')},
                             equal_margins=bool(cell.EqualMargins))
                from core.text_style_boundaries import complete_styles_enabled
                if complete_styles_enabled() and hasattr(shape,'_oleobj_'):
                    entry.update(horizontal_alignment=int(text.Text.Story.Alignment),
                                 vertical_alignment=int(text.Text.Frame.VerticalAlignment))
                if any(text_parents.get(sid) != parent for sid in entry['placed_shape_ids']):
                    raise RuntimeError('TABLE_READ_FAILED: placed content has a different parent')
            result['cells'].append(entry)
    if len(visible_ids) != result['cells_count'] or visible_ids != {str(s.StaticID) for s in containers}:
        raise RuntimeError('TABLE_READ_FAILED: incomplete native cell graph')
    return result


def read_table_graph(walker, geo):
    """Identify roots through their proven cell containers, in native preorder.

    In v21 both roots and cell containers report Custom.TypeID='Table', while
    a cell's Rows interface raises 'referenced object no longer exists'. A
    root's complete logical grid establishes the exact cell IDs to skip. A
    separate nested table remains eligible because it is not a cell container.
    """
    result = {}
    cell_ids = set()
    for shape, _parent, values in walker:
        cached = isinstance(values, (tuple, list)) and len(values) >= 3
        kind = int(values[2]) if cached else int(shape.Type)
        if kind != 21:
            continue
        sid = str(values[0]) if cached else str(shape.StaticID)
        if sid in cell_ids:
            continue
        table = read_table(shape, geo)
        if table is not None:
            result[sid] = table
            cell_ids.update(cell['cell_shape_id'] for cell in table['cells'] if cell['visible'])
    return result


def apply_table(shape,operation,doc,geo):
    """Apply one prevalidated native table edit; the transaction verifies proofs."""
    before=read_table(shape,geo) if shape is not None else None
    op=preflight_table(operation,before);name=op['op']
    if name=='table.create':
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
            from tools.text import _set_text_content,_set_text_size
            for row in range(1,op['rows']+1):
                for column in range(1,op['columns']+1):
                    text=table.Cell(column,row).TextShape.Text
                    if texts is not None:_set_text_content(text,texts[row-1][column-1])
                    if op.get('font_size_pt') is not None:_set_text_size(text,op['font_size_pt'])
    else:
        table=table_api(shape)
        if name=='table.set_cell_text':
            from tools.text import _set_text_content,_set_text_size
            text=table.Cell(op['column'],op['row']).TextShape.Text
            _set_text_content(text,op['text'])
            if op.get('font_size_pt') is not None:_set_text_size(text,op['font_size_pt'])
        elif name=='table.insert_row':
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
        elif name in {'table.distribute_rows','table.distribute_columns'}:
            rows=name=='table.distribute_rows';collection=table.Rows if rows else table.Columns
            values=before['row_heights_mm' if rows else 'column_widths_mm']
            wanted=sum(values)/len(values)/geo.factor
            for item in _items(collection):
                if rows:item.SetHeight(wanted,True)
                else:item.SetWidth(wanted,True)
    return shape,{'table_before':before,'table_after':read_table(shape,geo)}
