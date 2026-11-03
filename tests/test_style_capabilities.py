"""Models can discover the same style operations that the typed tool accepts."""
from types import SimpleNamespace as NS
from tools import live
from core.named_styles import NAMED_STYLE_OPS
from core.contracts import BATCH


def test_capabilities_expose_registered_style_operations_and_their_actual_scope(monkeypatch):
    monkeypatch.setattr(live,'get_connection',lambda:NS(status=NS(version='21.0.0.593',instance_id='fixture')))
    result=live.corel_capabilities()
    assert result.success
    styles=result.data['style_transactions']
    assert set(styles['operations'])==NAMED_STYLE_OPS
    assert NAMED_STYLE_OPS<=BATCH.json_schema()['items']['discriminator']['mapping'].keys()
    assert 'one style operation' in styles['batch'] and 'detach_references=true' in styles['deletion']
    assert 'page_master' in result.data['layer_stacking']
    ownership=result.data['layer_ownership']
    assert ownership['operation']=='layer.set_master'
    assert ownership['operation'] in BATCH.json_schema()['items']['discriminator']['mapping']
    assert 'one ownership operation' in ownership['batch']
    paragraph=result.data['paragraph_formatting']
    assert paragraph['operation']=='text.set_paragraph'
    assert paragraph['operation'] in BATCH.json_schema()['items']['discriminator']['mapping']
    assert 'one paragraph operation' in paragraph['batch']
    assert 'existing native drop cap' in paragraph['drop_cap']
    assert 'paragraph_markers' in paragraph['markers']
    creation=result.data['paragraph_effect_creation']
    assert creation['operation']=='text.create_frame' and creation['field']=='paragraph_effects'
    page=result.data['page_lifecycle']
    assert set(page['operations'])=={'page.duplicate','page.delete','page.move','page.reorder'}
    assert set(page['operations']) <= BATCH.json_schema()['items']['discriminator']['mapping'].keys()
    assert 'table.set_cell_alignment' in result.data['table_formatting']['operations']
    assert result.data['geology_planning']['tool']=='plan_geological_diagram'
