"""Native table metadata must protect the complete logical grid and child graph."""
from types import SimpleNamespace
from pathlib import Path
import pytest

from core import tables
from core.coordinates import PageGeometry
from pydantic import ValidationError
from core.contracts import validate_batch


class Collection:
    def __init__(self, values): self.values = values
    @property
    def Count(self): return len(self.values)
    def Item(self, index): return self.values[index - 1]
    def __iter__(self): return iter(self.values)


def fixture(factor=1):
    records = {}
    containers = []
    for row in (1, 2):
        for column in (1, 2, 3):
            sid = f'{row}-{column}'
            text = SimpleNamespace(StaticID='text-'+sid, Text=SimpleNamespace(Story=SimpleNamespace(Text='cell '+sid)))
            placed = SimpleNamespace(StaticID='placed')
            children = [text, placed] if sid == '1-2' else [text]
            containers.append(SimpleNamespace(StaticID='cell-'+sid, Shapes=Collection(children)))
            records[column, row] = SimpleNamespace(RowIndex=row, ColumnIndex=column,
                Width=30/factor, Height=12/factor, Visible=True, Merged=False,
                RowSpan=1, ColumnSpan=1, TextShape=text,
                Shapes=Collection([placed] if sid == '1-2' else []),
                LeftMargin=1/factor, RightMargin=2/factor, TopMargin=3/factor,
                BottomMargin=4/factor, EqualMargins=False)
    custom = SimpleNamespace(TypeID='Table',
        Rows=Collection([SimpleNamespace(Height=12/factor) for _ in (1, 2)]),
        Columns=Collection([SimpleNamespace(Width=30/factor) for _ in (1, 2, 3)]),
        Cells=SimpleNamespace(Count=6), Cell=lambda c, r: records[c, r],
        SeparatedBorders=False, CellSpacingX=0.3/factor, CellSpacingY=0.4/factor)
    return SimpleNamespace(Type=21, StaticID=100, Custom=custom, Shapes=Collection(containers)), records


@pytest.mark.parametrize('factor', [1, 25.4, 25.4/72])
def test_grid_readback_binds_native_cells_to_complete_child_shapes_in_mm(factor):
    shape, cells = fixture(factor)
    result = tables.read_table(shape, PageGeometry(12, 200, factor))
    assert result['rows_count'] == 2 and result['columns_count'] == 3
    assert result['cells_count'] == 6
    assert result['row_heights_mm'] == [12, 12]
    assert result['column_widths_mm'] == [30, 30, 30]
    assert result['cell_spacing_mm'] == [0.3, 0.4]
    cell = result['cells'][1]
    assert (cell['row'], cell['column']) == (1, 2)
    assert cell['cell_shape_id'] == 'cell-1-2'
    assert cell['text_shape_id'] == 'text-1-2'
    assert cell['text'] == 'cell 1-2' and cell['placed_shape_ids'] == ['placed']
    assert cell['margins_mm'] == {'left': 1, 'top': 3, 'right': 2, 'bottom': 4}


def test_covered_cells_use_native_anchor_without_requesting_inapplicable_content():
    shape, cells = fixture()
    class Covered:
        RowIndex=2; ColumnIndex=2; Width=0; Height=0
        Visible=False; Merged=True; RowSpan=0; ColumnSpan=0
        SpanningCell=SimpleNamespace(RowIndex=1, ColumnIndex=1)
        @property
        def Shapes(self): pytest.fail('Native covered Shapes getter faults')
        @property
        def TextShape(self): pytest.fail('Covered cell has no independent content container')
    cells[2, 2] = Covered()
    shape.Custom.Cells.Count = 5
    shape.Shapes.values = [s for s in shape.Shapes if s.StaticID != 'cell-2-2']
    result = tables.read_table(shape, PageGeometry(0, 100, 1))
    covered = result['cells'][4]
    assert covered['spanning_cell_anchor'] == [1, 1]
    assert covered['content_scope'] == 'merged_anchor'
    assert 'text_shape_id' not in covered and 'placed_shape_ids' not in covered


@pytest.mark.parametrize('problem', ['missing_child', 'wrong_index', 'missing_cell', 'count_mismatch', 'read_failure'])
def test_incomplete_or_failed_native_reads_cannot_become_a_protection_snapshot(problem):
    shape, cells = fixture()
    if problem == 'missing_child': shape.Shapes.values.pop()
    if problem == 'wrong_index': cells[3, 2].RowIndex = 1
    if problem == 'missing_cell': cells[3, 2] = None
    if problem == 'count_mismatch': shape.Custom.Cells.Count = 7
    if problem == 'read_failure':
        class Broken:
            @property
            def Height(self): raise RuntimeError('native row read failed')
        shape.Custom.Rows.values[0] = Broken()
    with pytest.raises((RuntimeError, ValueError)):
        tables.read_table(shape, PageGeometry(0, 100, 1))


def test_only_actual_table_roots_enter_the_table_reader():
    class Rectangle:
        Type=1
        @property
        def Custom(self): pytest.fail('Non-custom shapes must not be queried')
    assert tables.read_table(Rectangle(), PageGeometry(0, 100, 1)) is None
    assert tables.read_table(SimpleNamespace(Type=21, Custom=SimpleNamespace(TypeID='TableCell')),
                             PageGeometry(0, 100, 1)) is None


def test_native_generic_custom_wrapper_uses_existing_dynamic_dispatch(monkeypatch):
    shape, _ = fixture()
    pointer = object()
    shape.Custom = SimpleNamespace(TypeID='Table', _oleobj_=pointer)
    calls = []
    import win32com.client.dynamic
    raw = object()
    monkeypatch.setattr(win32com.client.dynamic, 'DumbDispatch', lambda value: calls.append(value) or raw)
    assert tables.table_api(shape) is raw and calls == [pointer]


def test_typed_table_read_binds_only_existing_dispatch_without_factory_activation(monkeypatch):
    shape, _ = fixture()
    ids = {'TypeID': 1, 'Rows': 2, 'Columns': 3, 'Cells': 4,
           'CellSpacingX': 5, 'SeparatedBorders': 6}
    class Pointer:
        def GetIDsOfNames(self, name): return ids[name]
    pointer = Pointer()
    shape.Custom = SimpleNamespace(TypeID='Table', _oleobj_=pointer)
    calls = []
    class Binding:
        _prop_map_get_ = {name: (value,) for name, value in ids.items()}
        def __init__(self, existing): calls.append(existing)
    monkeypatch.setattr(tables, '_table_class', lambda: Binding, raising=False)
    import win32com.client
    monkeypatch.setattr(win32com.client, 'Dispatch', lambda *a, **k: pytest.fail('No factory activation'))
    assert isinstance(tables.table_api(shape, typed=True), Binding)
    assert calls == [pointer]


def test_typed_table_read_rejects_mismatched_interface_before_invoking_getters(monkeypatch):
    shape, _ = fixture()
    shape.Custom = SimpleNamespace(TypeID='Table',
        _oleobj_=SimpleNamespace(GetIDsOfNames=lambda name: 999))
    class WrongBinding:
        _prop_map_get_ = {'TypeID': (1,)}
        def __init__(self, existing): pytest.fail('Never invoke the mismatched interface')
    monkeypatch.setattr(tables, '_table_class', lambda: WrongBinding, raising=False)
    with pytest.raises(RuntimeError, match='TABLE_BINDING_MISMATCH'):
        tables.table_api(shape, typed=True)


def test_sdk_codegen_gets_encoded_project_stream_without_changing_global_com_cache(monkeypatch, tmp_path):
    import pythoncom
    import win32com
    import win32com.gen_py
    from win32com.client import makepy

    source = tmp_path / 'installed.tlb'
    source.write_bytes(b'installed SDK bytes stay unchanged')
    monkeypatch.setattr(tables, '__file__', str(tmp_path / 'server/core/tables.py'))
    monkeypatch.setattr(pythoncom, 'QueryPathOfRegTypeLib', lambda *args: str(source))
    library = object()
    monkeypatch.setattr(pythoncom, 'LoadTypeLib', lambda path: library)
    cache_before = (win32com.__gen_path__, list(win32com.gen_py.__path__))
    streams = []
    def generate(actual_library, *, file, bForDemand):
        assert actual_library is library and bForDemand is False
        assert file.encoding, 'pywin32 makepy requires a real encoded text stream'
        streams.append(file.name)
        file.write('class ITableShape:\n    pass\n')
    monkeypatch.setattr(makepy, 'GenerateFromTypeLibSpec', generate)
    tables._table_class.cache_clear()
    try:
        binding = tables._table_class()
        assert binding.__name__ == 'ITableShape'
        assert len(streams) == 1
        assert (tmp_path / 'output/.table-binding') in Path(streams[0]).parents
        assert tables._table_class() is binding and len(streams) == 1
        assert cache_before == (win32com.__gen_path__, list(win32com.gen_py.__path__))
        assert source.read_bytes() == b'installed SDK bytes stay unchanged'
    finally:
        tables._table_class.cache_clear()


def test_v21_cell_typeid_alias_does_not_query_the_invalid_table_root_interface():
    root, _ = fixture()
    class CellCustom:
        TypeID = 'Table'  # Actual v21 cell containers share this misleading ID.
        @property
        def Rows(self): pytest.fail('A cell is not a table root; native Rows faults')
    walker = [(root, [], None)]
    for container in root.Shapes:
        container.Type = 21
        container.Custom = CellCustom()
        walker.append((container, ['100'], None))
    result = tables.read_table_graph(walker, PageGeometry(0, 100, 1))
    assert set(result) == {'100'}
    assert result['100']['cells_count'] == 6


def create_values(**changes):
    values = dict(bounds=dict(x=10, y=20, width=90, height=24), rows=2, columns=3,
                  initial_texts=[['a', 'b', 'c'], ['d', 'e', 'f']])
    values.update(changes)
    return values


def test_all_table_operations_are_part_of_the_agent_typed_contract():
    operations = [dict(op='table.create', **create_values()),
        dict(op='table.set_cell_text', target='table', row=1, column=1, text='地层'),
        dict(op='table.insert_row', target='table'),
        dict(op='table.delete_row', target='table', row_index=1),
        dict(op='table.set_row_height', target='table', row_index=1, height_mm=20),
        dict(op='table.insert_column', target='table'),
        dict(op='table.delete_column', target='table', column_index=1),
        dict(op='table.set_column_width', target='table', column_index=1, width_mm=30),
        dict(op='table.merge_cells', target='table', row_start=1, row_end=1,
             column_start=1, column_end=2),
        dict(op='table.unmerge_cells', target='table', row=1, column=1),
            dict(op='table.split_cell', target='table', row=1, column=1, rows=1, columns=2),
            dict(op='table.set_cell_margins', target='table', row=1, column=1,
                 left_mm=1,top_mm=1,right_mm=1,bottom_mm=1),
            dict(op='table.set_cell_fill', target='table', row=1, column=1,rgb=[20,90,100]),
            dict(op='table.set_cell_alignment', target='table', row=1,column=1,horizontal='center'),
            dict(op='table.distribute_rows', target='table'),
            dict(op='table.distribute_columns', target='table')]
    assert {validate_batch([op])[0]['op'] for op in operations} == tables.TABLE_OP_NAMES


def test_table_structure_is_preflighted_before_any_batch_write():
    from core.operations import prepare_operations
    page = SimpleNamespace(Layers=[])
    doc = SimpleNamespace(ActivePage=page)
    with pytest.raises(ValueError, match='own batch'):
        prepare_operations(doc, [dict(op='table.create', **create_values()),
                                dict(op='shape.move', target='other', x=1, y=2)],
                           index=SimpleNamespace())


@pytest.mark.parametrize('changes', [dict(rows=0), dict(columns=0), dict(rows=1001),
    dict(columns=600, rows=600, initial_texts=None), dict(initial_texts=[['ragged'], ['x', 'y']]),
    dict(row_heights_mm=[12, float('nan')]), dict(column_widths_mm=[30, float('inf'), 30]),
    dict(row_heights_mm=[12, 14]), dict(column_widths_mm=[30, 30])])
def test_invalid_table_geometry_never_enters_a_native_command(changes):
    with pytest.raises(ValidationError): tables.CreateTable(**create_values(**changes))


@pytest.mark.parametrize('operation', [
    dict(op='table.delete_row', target='table', row_index=3),
    dict(op='table.delete_column', target='table', column_index=4),
    dict(op='table.insert_row', target='table', row_index=4),
    dict(op='table.set_cell_text', target='table', row=3, column=1, text='x'),
    dict(op='table.unmerge_cells', target='table', row=1, column=1),
])
def test_contextual_table_failures_are_rejected_before_native_mutation(operation):
    shape, _ = fixture()
    state = tables.read_table(shape, PageGeometry(0, 100, 1))
    with pytest.raises(ValueError): tables.preflight_table(operation, state)


def test_cannot_delete_the_last_row_or_column():
    shape, _ = fixture()
    state = tables.read_table(shape, PageGeometry(0, 100, 1))
    state['rows_count'] = 1
    state['columns_count'] = 1
    for op, field in [('table.delete_row', 'row_index'), ('table.delete_column', 'column_index')]:
        with pytest.raises(ValueError): tables.preflight_table(dict(op=op, target='table', **{field: 1}), state)


def test_merge_rejects_a_rectangle_cutting_across_an_existing_spanning_cell():
    shape, _ = fixture()
    state = tables.read_table(shape, PageGeometry(0, 100, 1))
    state['cells'][0]['column_span'] = 2
    state['cells'][1].update(visible=False, spanning_cell_anchor=[1, 1])
    with pytest.raises(ValueError):
        tables.preflight_table(dict(op='table.merge_cells', target='table', column_start=2,
            row_start=1, column_end=3, row_end=2), state)


@pytest.mark.parametrize('factor', [1,25.4])
def test_native_table_constructor_expands_ltrb_columns_rows_in_actual_units(monkeypatch,factor):
    shape, _ = fixture(factor)
    calls=[]
    layer=SimpleNamespace(CreateCustomShape=lambda *args:calls.append(args) or shape)
    doc=SimpleNamespace(ActiveLayer=layer)
    geo=PageGeometry(12,200,factor)
    op=tables.CreateTable(**create_values(initial_texts=None),name='editable-table').model_dump(exclude_none=True)
    native,proof=tables.apply_table(None,op,doc,geo)
    assert native is shape and shape.Name=='editable-table'
    assert calls==[('Table',12+10/factor,200-20/factor,12+100/factor,200-44/factor,3,2)]
    assert proof['table_before'] is None and proof['table_after']['cells_count']==6


def test_append_index_is_normalized_without_calling_an_invalid_native_position(monkeypatch):
    shape, _ = fixture()
    native_calls=[]
    shape.Custom.AddRow=lambda index:native_calls.append(index)
    state=tables.read_table(shape,PageGeometry(0,100,1))
    monkeypatch.setattr(tables,'read_table',lambda *_:state)
    tables.apply_table(shape,dict(op='table.insert_row',target='table',row_index=3),
                       SimpleNamespace(),PageGeometry(0,100,1))
    assert native_calls==[0]
