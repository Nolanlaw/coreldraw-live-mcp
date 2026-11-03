"""Complete native snapshots must protect named definitions and their associations."""
import json
from types import SimpleNamespace as NS
from core import sessions,operations
from test_sessions import Document
from test_named_style_readback import style


def setup_document(monkeypatch):
    doc=Document();properties={'type':'1','primaryColor':'red'}
    definition=style('Header fill','fill',properties)
    doc.StyleSheet=NS(AllStyles=[definition],AllStyleSets=[],ObjectDefaults=[],AllColorStyles=[])
    doc.ActivePage.Shapes(1).Style=style('','style',{'fill':{'inherits':'Header fill'}})
    monkeypatch.setattr(operations,'read_native_styles',lambda *args,**kwargs:{'fill':{'inherits':'Header fill'}})
    return doc,properties


def test_complete_snapshot_includes_stylesheet_and_exact_known_inheritance_path(monkeypatch):
    doc,properties=setup_document(monkeypatch)
    state=sessions.semantic_document(doc)
    assert state['readback_contract_version']==4
    assert state['style_sheet']['styles'][0]['properties']==properties
    assert state['pages'][0]['shapes'][0]['style_links']==[{'path':['fill'],'name':'Header fill'}]
    assert not doc.Modified


def test_unused_definition_edit_and_association_edit_change_document_fingerprint(monkeypatch):
    doc,properties=setup_document(monkeypatch)
    before=sessions._document_fingerprint(doc)
    properties['primaryColor']='blue'
    assert sessions._document_fingerprint(doc)!=before
    updated=sessions._document_fingerprint(doc)
    doc.ActivePage.Shapes(1).Style.ToString=lambda:'{}'
    assert sessions._document_fingerprint(doc)!=updated


def test_explicit_legacy_reader_retains_old_storage_coverage_for_saved_checkpoints(monkeypatch):
    doc,properties=setup_document(monkeypatch)
    current=sessions.semantic_document(doc)
    legacy=sessions.semantic_document(doc,reader_contract_version=2)
    assert 'style_sheet' in current and 'style_sheet' not in legacy
    assert 'style_links' in current['pages'][0]['shapes'][0]
    assert 'style_links' not in legacy['pages'][0]['shapes'][0]
    assert current['pages'][0]['shapes'][0]['native_styles']==legacy['pages'][0]['shapes'][0]['native_styles']


def test_current_symbol_library_and_legacy_library_receive_their_matching_style_context(monkeypatch):
    from core import symbols
    doc,_=setup_document(monkeypatch);doc.SymbolLibrary=NS();seen=[]
    def library(document,*,include_geometry,style_names=None):
        assert document is doc and include_geometry
        seen.append(style_names);return []
    monkeypatch.setattr(symbols,'read_symbol_library',library)
    sessions.semantic_document(doc);sessions.semantic_document(doc,reader_contract_version=2)
    assert seen==[{'Header fill'},None]


def test_legacy_v3_keeps_named_styles_and_current_v4_is_explicit(monkeypatch):
    doc,_=setup_document(monkeypatch)
    current=sessions.semantic_document(doc);legacy=sessions.semantic_document(doc,reader_contract_version=3)
    assert current['readback_contract_version']==4 and legacy['readback_contract_version']==3
    assert current['style_sheet']==legacy['style_sheet']
    assert current['pages']==legacy['pages']
