"""Regressions for hidden native appearance changes and typed advanced tools."""
import json
import sys
from pathlib import Path
import pytest
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from core.contracts import validate_batch
from core.operations import inspect_document_raw
from core.verification import check_patch
from test_operations import Document,Shape


class NativeStyle:
    def __init__(self):
        self.properties={'fill':{'type':'2','angle':'45','primaryColor':'red','secondaryColor':'blue'}}
    def GetOverridePropertyNames(self):return tuple(self.properties)
    def GetPropertyAsString(self,name):return json.dumps(self.properties.get(name))


def test_foreign_gradient_change_is_detected_even_when_color_and_bounds_match():
    doc=Document()
    first=Shape(1,1,10,20,30,40);second=Shape(2,1,50,20,30,40)
    second.Style=NativeStyle();doc.ActivePage.Shapes.values.extend([first,second])
    before=inspect_document_raw(doc)
    second.Style.properties['fill']['angle']='90'
    after=inspect_document_raw(doc)
    with pytest.raises(RuntimeError,match='PRESERVATION_FAILED'):
        check_patch(before,after,[{'op':'shape.move','shape_id':'1','x':10,'y':20}],[{'shape_id':'1'}])


def test_new_gradient_contract_rejects_unsorted_stops_before_native_writes():
    with pytest.raises(ValueError,match='stop'):
        validate_batch([{'op':'fill.set_gradient','shape_id':'1','stops':[
            {'position':100,'rgb':[0,0,255]},{'position':0,'rgb':[255,0,0]}]}])


def test_text_character_paint_is_stable_when_undo_materializes_redundant_object_paint():
    from core.appearance import read_native_styles
    shape=Shape(1,6,10,20,30,10);shape.Style=NativeStyle()
    shape.Style.properties={'character':{'latin':{'font':'Arial','italic':'0'},'fill':{'type':'1','primaryColor':'black'},'outline':{'width':'0'}}}
    before=read_native_styles(shape)
    shape.Style.properties.update(fill={'type':'1','primaryColor':'black','overprint':'0'},outline={'width':'0','angle':'0'},transparency={})
    assert read_native_styles(shape)==before
    shape.Style.properties['character']['fill']['primaryColor']='red'
    assert read_native_styles(shape)!=before


def test_typed_dash_caps_and_join_are_exposed_with_existing_outline_operation():
    result=validate_batch([{'op':'outline.set','shape_id':'1','width_mm':0.3,
        'line_caps':'round','line_join':'bevel','dash_pattern':[4,2],
        'start_arrow':0,'end_arrow':2}])
    assert result[0]['dash_pattern']==[4,2]
    with pytest.raises(ValueError):
        validate_batch([{'op':'outline.set','shape_id':'1','width_mm':0.3,'dash_pattern':[4,-2]}])


def test_new_families_validate_without_accepting_arbitrary_native_commands():
    operations=[{'op':'transparency.set_uniform','shape_id':'1','percent':40},
        {'op':'shape.duplicate','shape_id':'1','name':'copy','offset_x_mm':12,'offset_y_mm':5},
        {'op':'layer.set_flags','layer':'working','visible':False},
        {'op':'shape.flip','shape_id':'1','axis':'horizontal'},
        {'op':'text.set_style','shape_id':'2','italic':True,'underline':'single'}]
    assert len(validate_batch(operations))==5
    with pytest.raises(ValueError):validate_batch([{'op':'shape.execute_com','method':'Quit'}])


def test_artistic_text_auto_column_width_is_derived_but_paragraph_columns_are_protected():
    from core.appearance import read_native_styles
    shape=Shape(1,6,10,20,30,10);shape.Style=NativeStyle()
    shape.Text=SimpleNamespace(Type=0)
    shape.Style.properties={'frame':{'equalWidthColumns':'1','columns':'548789,0','rtlColumns':'0'}}
    before=read_native_styles(shape)
    shape.Style.properties['frame']['columns']='550853,0'
    assert read_native_styles(shape)==before
    shape.Style.properties['frame']['rtlColumns']='1'
    assert read_native_styles(shape)!=before
    shape.Text.Type=1
    paragraph=read_native_styles(shape)
    shape.Style.properties['frame']['columns']='560000,0'
    assert read_native_styles(shape)!=paragraph


def test_native_z_order_noop_is_not_reported_as_success():
    doc=Document();doc.ActivePage.Shapes.values.extend([Shape(1,1,10,20,30,40),Shape(2,1,50,20,30,40)])
    before=inspect_document_raw(doc)
    with pytest.raises(RuntimeError,match='READBACK_FAILED.*order'):
        check_patch(before,before,[{'op':'shape.order','shape_id':'2','position':'front'}],[{'shape_id':'2'}])


def test_close_rejects_dirty_document_and_closes_only_the_bound_identity(monkeypatch):
    from core import sessions
    from test_sessions import SessionTests
    document,connection,manager,session=SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:connection)
    other=type(document)();other.FileName='other.cdr';connection.app.Documents.values.append(other)
    document.Dirty=True
    document.Close=lambda:connection.app.Documents.values.remove(document)
    with pytest.raises(RuntimeError,match='UNSAVED_CHANGES'):
        manager.close(session.session_id,expected_revision=0)
    assert document in connection.app.Documents.values
    with pytest.raises(RuntimeError,match='Revision conflict'):
        manager.close(session.session_id,expected_revision=3)
    document.Dirty=False
    receipt=manager.close(session.session_id,expected_revision=0)
    assert receipt['closed'] is True
    assert connection.app.Documents.values==[other]
    with pytest.raises(KeyError):manager.get(session.session_id)


def test_container_and_alignment_contracts_are_bounded():
    batch=[{'op':'powerclip.add','target':'photo','container_id':'frame'},
           {'op':'powerclip.extract','target':'frame'},
           {'op':'shape.ungroup','target':'group'},
           {'op':'shape.align','target':'label','horizontal':'center','vertical':'top','reference':'page'}]
    assert len(validate_batch(batch))==4
    with pytest.raises(ValueError):validate_batch([{'op':'shape.align','target':'label','reference':'shape','horizontal':'left'}])


def test_bind_page_activates_native_page_before_capturing_its_fingerprint(monkeypatch):
    from core import sessions
    from test_sessions import SessionTests,Page
    document,connection,manager,session=SessionTests().manager_for_document()
    monkeypatch.setattr(sessions,'get_connection',lambda:connection)
    second=Page();second.Index=2
    second.Activate=lambda:setattr(document,'ActivePage',second)
    document.Pages.values.append(second)
    monkeypatch.setattr(sessions,'_document_fingerprint',lambda doc:str(doc.ActivePage.Index))
    manager.bind_page(session.session_id,2)
    assert document.ActivePage is second
    assert session.fingerprint=='2'


def test_text_range_final_readback_detects_a_setter_that_changes_neighboring_characters():
    from core.appearance import apply_text_style
    class Char:
        def __init__(self,story):
            object.__setattr__(self,'story',story)
            object.__setattr__(self,'values',dict(Font='Arial',Size=12.0,Italic=False,Underline=0,
                Strikethru=0,Position=0,HorizShift=0,VertShift=0,CharSpacing=20.0))
        def __getattr__(self,key):return self.story.bold if key=='Bold' else self.values[key]
        def __setattr__(self,key,value):
            if key=='Bold':self.story.bold=value
            else:self.values[key]=value
    class Story:
        Text='AB'
        bold=False
        def __init__(self):self.chars=[Char(self),Char(self)]
        def Characters(self,start,count):return self.chars[start-1]
    shape=SimpleNamespace(Text=SimpleNamespace(Story=Story()))
    with pytest.raises(RuntimeError,match='READBACK_FAILED'):
        apply_text_style(shape,{'start':0,'count':1,'bold':True})


def test_paint_readback_protects_inherited_values_for_each_independent_glyph_style():
    from core.appearance import read_native_styles
    class Paint:
        def __init__(self,overprint='0',parent=None):
            self.BasedOn=parent;self.calls=0
            self.values={'type':'1','primaryColor':'black','overprint':overprint}
        def ToString(self):return '{"type":"1","primaryColor":"black"}'
        def GetAllPropertyNames(self):return tuple(self.values)
        def GetPropertyAsString(self,key):self.calls+=1;return json.dumps(self.values[key])
    class RootStyle(NativeStyle):
        def __init__(self,paint):
            self.paint=paint
            self.BasedOn=paint.BasedOn
            self.properties={'character':{'fill':{'type':'1','primaryColor':'black'}}}
        def GetProperty(self,key):return self
        # A generic nested Style object exposes GetProperty for fill too.
    class Character:
        def __init__(self,paint):self.paint=paint
        def GetProperty(self,key):return self.paint
    def shape(paint):
        s=Shape(1,6,0,0,20,10);s._oleobj_=object();s.Style=RootStyle(paint)
        s.Outline=SimpleNamespace(Type=0)
        s.Style.GetProperty=lambda key:Character(paint)
        s.Text=SimpleNamespace(Type=0,Story=SimpleNamespace(Text='A',
            Characters=lambda *_:SimpleNamespace(Text='A',ObjectStyle=s.Style)))
        return s
    first,second=Paint(),Paint();cache={}
    before=read_native_styles(shape(first),paint_cache=cache)
    assert first.calls>0
    assert read_native_styles(shape(second),paint_cache=cache)==before
    assert second.calls>0
    parent=SimpleNamespace(BasedOn=None,ToString=lambda:'{"overprint":"1"}')
    inherited=Paint('1',parent)
    assert read_native_styles(shape(inherited),paint_cache=cache)['fill']['overprint']=='1'
    assert inherited.calls>0
    read_native_styles(shape(second),paint_cache={})
    assert second.calls>0  # no reuse across independently observed snapshots


def test_text_run_batch_must_match_the_native_range_before_it_is_trusted():
    from core.appearance import read_text_runs,TEXT_RUN_FIELDS
    values=dict(Start=0,Length=3,Text='ABC',Font='Arial',Size=12.0,Bold=False,Italic=False,
                Underline=0,Strikethru=0,Position=0,HorizShift=0,VertShift=0,CharSpacing=20.0)
    span=SimpleNamespace(**values)
    story=SimpleNamespace(Text='ABC',EnumRanges=lambda:[span])
    wrong=[values[k] for k in TEXT_RUN_FIELDS];wrong[0]=2;wrong[1]=1;wrong[2]='C';wrong[3]='WrongFont'
    shape=SimpleNamespace(Type=6,Text=SimpleNamespace(Story=story),Evaluate=lambda query:wrong)
    assert read_text_runs(shape)==[values]
    correct=[values[k] for k in TEXT_RUN_FIELDS]
    shape.Evaluate=lambda query:correct
    assert read_text_runs(shape)==[values]
