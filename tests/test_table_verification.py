"""Guard request intent and complete non-target cell content, beyond receipts."""
from copy import deepcopy
import pytest
from core.table_verification import table_patch_permissions


def fixture():
    shapes={};cells=[]
    for r in (1,2):
        for c in (1,2):
            sid=f'cell{r}{c}';tid=f'text{r}{c}';text=chr(65+(r-1)*2+c-1)
            box=dict(x=10+(c-1)*30,y=20+(r-1)*20,width=30,height=20)
            cells.append(dict(row=r,column=c,visible=True,merged=False,row_span=1,column_span=1,
                width_mm=30,height_mm=20,content_scope='cell_shape',cell_shape_id=sid,
                text_shape_id=tid,text=text,placed_shape_ids=[],equal_margins=True,
                margins_mm=dict(left=2,right=2,top=2,bottom=2)))
            shapes[sid]=dict(shape_id=sid,native_type=21,parent_path=['root'],bounds=box,
                native_styles={'fill':{'primaryColor':'white'}},name='')
            shapes[tid]=dict(shape_id=tid,native_type=6,parent_path=['root',sid],text=text,
                bounds={**box,'x':box['x']+2,'y':box['y']+2,'width':26,'height':16},
                native_styles={'character':{'font':'Arial'}},text_style={'Font':'Arial','Size':9},
                text_overflow=False,text_runs=[dict(Start=0,Length=1,Text=text,Font='Arial',Size=9)],
                text_flow={'shape_id':tid,'chain_shape_ids':[tid],'overflow':False,'frame_text':text,
                    'frame_interval_utf16':{'start':0,'count':1},
                    'frame_properties':{'column_widths_mm':[26],'style':{'columns':'63500,0'}}})
    shapes['root']=dict(shape_id='root',name='table',native_type=21,parent_path=[],
        bounds=dict(x=9.9,y=19.9,width=60.2,height=40.2),
        table=dict(format='native_table_v1',rows_count=2,columns_count=2,cells_count=4,
            row_heights_mm=[20,20],column_widths_mm=[30,30],separated_borders=False,
            cell_spacing_mm=[1,1],cells=cells))
    return shapes


def text_edit():
    old=fixture();new=deepcopy(old);new['text11']['text']='Aa'
    new['text11']['text_runs'][0].update(Text='Aa',Length=2)
    new['text11']['text_flow'].update(frame_text='Aa',frame_interval_utf16={'start':0,'count':2})
    new['root']['table']['cells'][0]['text']='Aa'
    op=dict(op='table.set_cell_text',target='table',row=1,column=1,text='Aa')
    result=dict(shape_id='root',table_before=old['root']['table'],table_after=new['root']['table'])
    return old,new,op,result


def test_existing_text_replacement_preserves_other_cells_and_grants_no_style_reset():
    old,new,op,result=text_edit();permissions,created,deleted=table_patch_permissions(old,new,[op],[result])
    assert not created and not deleted
    assert permissions['root']=={'table','bounds'}
    assert 'text' in permissions['text11'] and 'text_style' not in permissions['text11']


def test_overflow_is_reported_before_its_secondary_frame_changes():
    old,new,op,result=text_edit()
    new['text11']['text_overflow']=True
    new['text11']['text_flow']['overflow']=True
    new['text11']['text_flow']['frame_properties']['style']['reflow']='different'
    with pytest.raises(RuntimeError,match='text overflow'):
        table_patch_permissions(old,new,[op],[result])


def test_table_permissions_are_used_by_the_production_transaction_checker():
    from core.verification import check_patch
    old,new,op,result=text_edit()
    page=lambda rows:dict(shapes=list(rows.values()),canvas={},layers=[])
    check_patch(page(old),page(new),[op],[result])


@pytest.mark.parametrize('fault',['wrong_root','forged_proof','missing_grid','other_text','other_style','overflow','forged_runs','frame_link'])
def test_consistent_receipt_cannot_authorize_wrong_content_or_scope(fault):
    old,new,op,result=deepcopy(text_edit())
    if fault=='wrong_root':op['shape_id']='text22';op.pop('target')
    elif fault=='forged_proof':result['table_after']=deepcopy(result['table_after']);result['table_after']['cells'][0]['text']='forged'
    elif fault=='missing_grid':new['root']['table']['cells'].pop()
    elif fault=='other_text':new['text22']['text']='lost';new['root']['table']['cells'][3]['text']='lost'
    elif fault=='other_style':new['text22']['native_styles']['character']['font']='Another Font'
    elif fault=='overflow':new['text11']['text_overflow']=True
    elif fault=='forged_runs':new['text11']['text_runs'][0]['Text']='BB'
    else:new['text11']['text_flow']['chain_shape_ids'].append('outside')
    with pytest.raises(RuntimeError):table_patch_permissions(old,new,[op],[result])


def test_placed_graphic_cannot_disappear_even_if_receipt_is_rewritten_to_match():
    old,new,op,result=deepcopy(text_edit())
    old['graphic']=dict(shape_id='graphic',native_type=2,parent_path=['root','cell22'],
                        bounds=dict(x=45,y=45,width=2,height=3),fill={'color':'blue'})
    old['root']['table']['cells'][3]['placed_shape_ids']=['graphic']
    with pytest.raises(RuntimeError):table_patch_permissions(old,new,[op],[result])


def sized_text_edit():
    old,new,op,result=deepcopy(text_edit())
    style={'character':{name:{'font':'Arial','size':'31750','weight':'64'}
                         for name in ('latin','farEast','RTL')}}
    for page in (old,new):
        page['text11']['native_styles']=deepcopy(style)
        page['text11']['text_runs'][0]['native_styles']=deepcopy(style)
    op['font_size_pt']=12
    new['text11']['text_style']['Size']=12
    new['text11']['text_runs'][0]['Size']=12
    for native in (new['text11']['native_styles'],new['text11']['text_runs'][0]['native_styles']):
        for value in native['character'].values():value['size']='42333'
    return old,new,op,result


def test_requested_cell_font_size_preserves_all_other_native_script_attributes():
    from core.verification import check_patch
    old,new,op,result=sized_text_edit()
    page=lambda rows:dict(shapes=list(rows.values()),canvas={},layers=[])
    check_patch(page(old),page(new),[op],[result])


@pytest.mark.parametrize('fault',['size','font','weight','public_font','other_cell'])
def test_requested_size_does_not_grant_arbitrary_character_or_neighbor_style_changes(fault):
    old,new,op,result=sized_text_edit()
    if fault=='size':new['text11']['native_styles']['character']['farEast']['size']='31750'
    elif fault=='font':new['text11']['text_runs'][0]['native_styles']['character']['latin']['font']='Another Font'
    elif fault=='weight':new['text11']['text_runs'][0]['native_styles']['character']['RTL']['weight']='128'
    elif fault=='public_font':new['text11']['text_style']['Font']='Another Font'
    else:new['text22']['text_style']['Size']=12
    with pytest.raises(RuntimeError):table_patch_permissions(old,new,[op],[result])


def rich_text_insertion():
    old,new,op,result=deepcopy(text_edit())
    old_text='ABCD';new_text='AB中CD';op['text']=new_text
    for page,text in ((old,old_text),(new,new_text)):
        item=page['text11'];item['text']=text
        page['root']['table']['cells'][0]['text']=text
        count=len(text.encode('utf-16-le'))//2
        item['text_flow'].update(frame_text=text,frame_interval_utf16={'start':0,'count':count})
        plain=text[:-2];item['text_runs']=[
            dict(Start=0,Length=count-2,Text=plain,Font='Arial',Size=9,Bold=False),
            dict(Start=count-2,Length=2,Text='CD',Font='Arial',Size=9,Bold=True)]
    return old,new,op,result


def test_table_insertion_preserves_distinct_formats_on_equal_text_and_inherits_caret_format():
    old,new,op,result=rich_text_insertion()
    table_patch_permissions(old,new,[op],[result])


def test_table_insertion_rejects_an_unrequested_style_reset_on_unchanged_characters():
    old,new,op,result=rich_text_insertion()
    new['text11']['text_runs'][1]['Bold']=False
    with pytest.raises(RuntimeError):table_patch_permissions(old,new,[op],[result])
