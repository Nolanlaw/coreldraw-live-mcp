"""Accept common text line endings, retaining native Corel paragraph coordinates."""
import pytest

from core.contracts import validate_batch
from core.data_merge import plan_csv_merge
from core.fonts import utf16_boundaries
from tools.data_merge_live import _verify_values


@pytest.mark.parametrize('text,expected',[
    ('first\nsecond','first\rsecond'),('first\r\nsecond','first\rsecond'),
    ('first\rsecond','first\rsecond'),('A\n\nB\n','A\r\rB\r'),
    ('',''),('A\tB\u2028C','A\tB\u2028C')])
@pytest.mark.parametrize('kind',['text.create_artistic','text.create_frame','text.set_content',
    'table.set_cell_text','table.create'])
def test_text_creation_edit_and_table_paragraphs_normalize_once(text,expected,kind):
    op={'op':kind}
    if kind.startswith('text.create_'):
        op.update(text=text,bounds={'x':1,'y':2,'width':40,'height':30})
    elif kind=='text.set_content':op.update(target='label',value=text)
    elif kind=='table.set_cell_text':op.update(target='table',row=1,column=1,text=text)
    else:op.update(rows=1,columns=1,initial_texts=[[text]],bounds={'x':1,'y':2,'width':40,'height':30})
    normalized=validate_batch([op]);assert validate_batch(normalized)==normalized
    got=normalized[0].get('value',normalized[0].get('text',normalized[0].get('initial_texts')))
    assert got==([[expected]] if kind=='table.create' else expected)


def test_paragraph_normalization_keeps_native_utf16_range_boundaries():
    value=validate_batch([{'op':'text.set_content','target':'label','value':'A\r\n𠀀\nB'}])[0]['value']
    assert value=='A\r𠀀\rB'
    assert utf16_boundaries(value)==[0,1,2,4,5,6]


def test_merge_keeps_raw_csv_cell_but_verifies_the_equivalent_native_paragraphs():
    plan=plan_csv_merge('value,file\n"first\nsecond",001\n',{'value':[{'page_index':1,'target':'label'}]},'file')
    record=plan['records'][0]
    assert record['values']['value']=='first\nsecond'
    assert record['pages'][0]['operations'][0]['value']=='first\nsecond'
    _verify_values({'pages':[{'shapes':[{'name':'label','native_type':6,
        'editable_text':True,'text':'first\rsecond'}]}]},record)
