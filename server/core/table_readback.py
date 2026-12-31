"""Grid and native graph."""
from core.table_binding import table_api, _items, _mm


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
