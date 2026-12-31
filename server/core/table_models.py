"""Native operation and cell contracts."""
import math
from typing import Literal
from pydantic import Field, model_validator
from core.contract_base import Bounds, Model, Target, ParagraphText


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
