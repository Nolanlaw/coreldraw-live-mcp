"""CDR reload may reassign IDs; table structure and contents must stay strict."""
from copy import deepcopy

from core.verification import reopened_content, differences


def snapshot(ids):
    root, cell, text, graphic = ids
    table = {'rows_count': 1, 'columns_count': 1, 'cells_count': 1,
             'row_heights_mm': [20], 'column_widths_mm': [50],
             'cells': [{'row': 1, 'column': 1, 'visible': True,
                        'row_span': 1, 'column_span': 1,
                        'cell_shape_id': cell, 'text_shape_id': text,
                        'placed_shape_ids': [graphic], 'text': '砂岩',
                        'margins_mm': {'left': 2, 'right': 2, 'top': 2, 'bottom': 2}}]}
    return {'origin': [0, 0], 'unit': 3, 'pages': [{
        'canvas': {'native_units_to_mm': 1}, 'shapes': [
            {'shape_id': root, 'parent_path': [], 'table': table},
            {'shape_id': cell, 'parent_path': [root]},
            {'shape_id': text, 'parent_path': [root, cell], 'text': '砂岩'},
            {'shape_id': graphic, 'parent_path': [root, cell], 'fill': {'color': 'blue'}}]}]}


def test_table_cell_and_placed_graphic_references_follow_reopened_native_ids():
    before = snapshot(['10', '11', '12', '13'])
    after = snapshot(['60', '61', '62', '63'])
    assert differences(reopened_content(before), reopened_content(after)) == []
    assert before['pages'][0]['shapes'][0]['table']['cells'][0]['text_shape_id'] == '12'


def test_reopen_still_detects_lost_text_graphics_and_changed_grid_or_style():
    original = snapshot(['10', '11', '12', '13'])
    changed = snapshot(['60', '61', '62', '63'])
    variants = []
    for key, value in [('text', '丢失'), ('row_span', 2), ('placed_shape_ids', []),
                       ('text_shape_id', 'missing')]:
        version = deepcopy(changed)
        version['pages'][0]['shapes'][0]['table']['cells'][0][key] = value
        variants.append(version)
    version = deepcopy(changed)
    version['pages'][0]['shapes'][3]['fill']['color'] = 'red'
    variants.append(version)
    assert all(differences(reopened_content(original), reopened_content(v)) for v in variants)
