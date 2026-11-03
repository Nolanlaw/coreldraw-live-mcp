import pytest
from core.contracts import validate_batch
from core.tables import preflight_table


def test_new_table_formats_are_typed_native_operations():
    ops=[{'op':'table.set_cell_margins','target':'legend','row':1,'column':1,
          'left_mm':2,'top_mm':1,'right_mm':3,'bottom_mm':1},
         {'op':'table.set_cell_fill','target':'legend','row':1,'column':1,'rgb':[36,76,92]},
         {'op':'table.set_cell_alignment','target':'legend','row':1,'column':1,'horizontal':'center','vertical':'center'},
         {'op':'table.distribute_rows','target':'legend'},
         {'op':'table.distribute_columns','target':'legend'}]
    assert len(validate_batch(ops))==5


def test_margins_cannot_destroy_the_editable_frame():
    state={'rows_count':1,'columns_count':1,'cells':[{'visible':True,'width_mm':20,'height_mm':8}]}
    op={'op':'table.set_cell_margins','target':'legend','row':1,'column':1,
        'left_mm':11,'right_mm':9,'top_mm':0,'bottom_mm':0}
    with pytest.raises(ValueError,match='positive editable'):
        preflight_table(op,state)


@pytest.mark.parametrize('rgb',[[256,0,0],[-1,0,0],[0,0]])
def test_invalid_native_cell_color_is_rejected(rgb):
    with pytest.raises(ValueError):validate_batch([{'op':'table.set_cell_fill','target':'legend','row':1,'column':1,'rgb':rgb}])
