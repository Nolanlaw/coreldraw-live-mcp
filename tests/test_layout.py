"""Layer ownership, explicit deletion and native background setter ordering."""
from types import SimpleNamespace
import pytest
from core.contracts import validate_batch
from core.layout import preflight_layout, apply_layout, resolve_layer


class Layer:
    def __init__(self, name, *, master=False, special=False, count=0):
        self.Name=name;self.Master=master;self.IsSpecialLayer=special
        self.Visible=self.Editable=self.Printable=True
        self.Shapes=SimpleNamespace(Count=count)
    def Delete(self):
        self.owner.remove(self)
    def MoveAbove(self, other):
        self.owner.remove(self);self.owner.insert(self.owner.index(other),self)
    def MoveBelow(self, other):
        self.owner.remove(self);self.owner.insert(self.owner.index(other)+1,self)


class Color:
    def __init__(self, text):self.text=text
    def ToString(self):return self.text


class Page:
    def __init__(self, layers, master):
        self.Layers=layers;self.master=master;self.Index=1
        for layer in layers:layer.owner=layers
        self.events=[];self._background=0;self._color=Color('CMYK white')
        self._print_export=False
    @property
    def PrintExportBackground(self):return self._print_export
    @PrintExportBackground.setter
    def PrintExportBackground(self,value):
        self.events.append(('print',value));self._print_export=value
    @property
    def AllLayers(self):return [*self.Layers,*self.master]
    @property
    def Background(self):return self._background
    @Background.setter
    def Background(self, value):
        self.events.append(('mode',value));self._background=value;self._color=Color('reset white')
    @property
    def Color(self):return self._color
    @Color.setter
    def Color(self, value):self.events.append(('color',value.text));self._color=value


def document():
    masters=[Layer('主辅助线',master=True,special=True),Layer('页眉',master=True)]
    for layer in masters:layer.owner=masters
    page=Page([Layer('本页辅助线',special=True),Layer('地层'),Layer('文字')],masters)
    other=Page([Layer('第二页专有层')],masters)
    doc=SimpleNamespace(Pages=[page,other],MasterPage=SimpleNamespace(Layers=masters),
        Application=SimpleNamespace(CreateRGBColor=lambda *rgb:Color('RGB '+str(rgb))))
    return doc,page


def op(**kwargs):return validate_batch([kwargs])[0]


@pytest.mark.parametrize('value', [[True,2,3],[1.0,2,3],[-1,2,3],[256,2,3],[1,2],[1,2,3,4]])
def test_rgb_background_rejects_ambiguous_or_out_of_range_values(value):
    with pytest.raises(ValueError):op(op='document.set_background',mode='solid',color_rgb=value)


@pytest.mark.parametrize('args',[{'mode':'solid'},{'mode':'none','color_rgb':[1,2,3]},
    {'mode':'bitmap'},{'mode':'none','page_index':1}])
def test_background_contract_is_explicitly_document_wide(args):
    with pytest.raises(ValueError):op(op='document.set_background',**args)


def test_native_background_sets_mode_then_color_and_preserves_omitted_print_flag():
    doc,page=document()
    change=op(op='document.set_background',mode='solid',color_rgb=[232,243,235])
    preflight_layout(doc,page,change)
    assert not page.events
    result=apply_layout(doc,page,change)
    assert page.events==[('mode',1),('color','RGB (232, 243, 235)')]
    assert result['background_after']=={'mode':1,'color':'RGB (232, 243, 235)','print_export':False}
    result=apply_layout(doc,page,op(op='document.set_background',mode='none',print_export=True))
    assert result['background_after']['mode']==0 and page.PrintExportBackground


@pytest.mark.parametrize('initial_mode,initial_flag,flag,events',[
    (1,True,False,[('mode',0),('print',False),('mode',1),('mode',0)]),
    (0,True,False,[('mode',1),('print',False),('mode',0)]),
    (0,False,True,[('mode',1),('print',True),('mode',0)]),
    (0,False,None,[('mode',0)]),
    (0,True,None,[('mode',0)])])
def test_no_background_print_flag_is_recorded_while_native_background_is_solid(
        initial_mode,initial_flag,flag,events):
    doc,page=document();page._background=initial_mode;page._print_export=initial_flag
    change=op(op='document.set_background',mode='none',**({'print_export':flag} if flag is not None else {}))
    result=apply_layout(doc,page,change)
    assert page.events==events
    assert result['background_after']['print_export']==(initial_flag if flag is None else flag)


@pytest.mark.parametrize('initial_mode,events',[
    (1,[('mode',0),('print',True),('mode',1),('color','RGB (1, 2, 3)')]),
    (0,[('mode',1),('print',True),('mode',0),('mode',1),('color','RGB (1, 2, 3)')])])
def test_solid_background_print_change_is_bracketed_before_final_native_color(initial_mode,events):
    doc,page=document();page._background=initial_mode
    result=apply_layout(doc,page,op(op='document.set_background',mode='solid',color_rgb=[1,2,3],print_export=True))
    assert page.events==events
    assert result['background_after']['color']=='RGB (1, 2, 3)'
    assert result['background_after']['print_export'] is True


@pytest.mark.parametrize('kind,args',[
    ('layer.rename',{'name':'new'}),('layer.delete',{}),('layer.order',{'position':'front'})])
def test_localized_system_identity_is_protected_without_english_name_lists(kind,args):
    doc,page=document()
    with pytest.raises(ValueError,match='system'):
        preflight_layout(doc,page,op(op=kind,layer='本页辅助线',**args))
    assert page.Layers[0].Name=='本页辅助线'


def test_master_rename_checks_all_real_pages_and_page_rename_checks_master_names():
    doc,page=document()
    for change in [op(op='layer.rename',layer='地层',name='页眉'),
        op(op='layer.rename',scope='master',layer='页眉',name='第二页专有层')]:
        with pytest.raises(ValueError,match='already exists'):preflight_layout(doc,page,change)
    assert [layer.Name for layer in page.Layers]==['本页辅助线','地层','文字']


def test_nonempty_layer_deletion_requires_explicit_content_intent_and_captured_identities():
    doc,page=document();page.Layers[1].Shapes.Count=2
    with pytest.raises(ValueError,match='delete_contents'):
        preflight_layout(doc,page,op(op='layer.delete',layer='地层'))
    change=op(op='layer.delete',layer='地层',delete_contents=True)
    preflight_layout(doc,page,change)
    with pytest.raises(ValueError,match='identities'):apply_layout(doc,page,change)
    result=apply_layout(doc,page,change,content_ids=['10','11','12'])
    assert result['deleted_ids']==['10','11','12']
    assert [layer.Name for layer in page.Layers]==['本页辅助线','文字']


def test_retain_last_local_layer_and_master_resolver_does_not_select_same_named_local():
    doc,page=document();page.Layers.pop()
    with pytest.raises(ValueError,match='at least one'):
        preflight_layout(doc,page,op(op='layer.delete',layer='地层'))
    page.Layers.append(Layer('页眉'))
    assert resolve_layer(doc,page,'页眉','master') is doc.MasterPage.Layers[-1]
    with pytest.raises(ValueError,match='ambiguous'):
        resolve_layer(doc,page,'页眉',allow_master_proxy=True)


def test_layer_order_preserves_other_layer_order_and_requires_same_scope_reference():
    doc,page=document()
    change=op(op='layer.order',layer='文字',position='above',reference_layer='地层')
    preflight_layout(doc,page,change);result=apply_layout(doc,page,change)
    assert result['layer_order_after']==['本页辅助线','文字','地层']
    with pytest.raises(ValueError):
        preflight_layout(doc,page,op(op='layer.order',layer='文字',position='above',reference_layer='页眉'))
    with pytest.raises(ValueError):op(op='layer.order',layer='文字',position='above',reference_layer='文字')
    with pytest.raises(ValueError):op(op='layer.order',layer='文字',position='front',reference_layer='地层')


def test_page_master_order_resolves_the_local_reference_on_the_bound_page():
    doc,page=document();master=resolve_layer(doc,page,'页眉','page_master');calls=[]
    master.MoveAbove=lambda other:calls.append(other)
    change=op(op='layer.order',scope='page_master',layer='页眉',position='above',
        reference_layer='地层',reference_scope='page')
    preflight_layout(doc,page,change);apply_layout(doc,page,change)
    assert calls==[resolve_layer(doc,page,'地层')]


@pytest.mark.parametrize('scope,reference_scope',[('master','page'),('page','page_master'),('page_master','master')])
def test_cross_page_layer_order_cannot_accidentally_change_global_scope(scope,reference_scope):
    with pytest.raises(ValueError):
        op(op='layer.order',scope=scope,layer='one',position='above',reference_layer='two',reference_scope=reference_scope)


@pytest.mark.parametrize('layer,position,reference',[
    ('地层','above','文字'),('文字','below','地层'),
    ('地层','front',None),('文字','back',None)])
def test_satisfied_layer_order_does_not_create_a_native_undo_step(layer,position,reference):
    doc,page=document()
    target=resolve_layer(doc,page,layer)
    def unexpected_move(other):
        raise AssertionError('A satisfied order must not call native MoveAbove/MoveBelow')
    target.MoveAbove=target.MoveBelow=unexpected_move
    change=op(op='layer.order',layer=layer,position=position,
        **({'reference_layer':reference} if reference else {}))
    result=apply_layout(doc,page,change)
    assert result['unchanged'] is True
    assert result['layer_order_after']==['本页辅助线','地层','文字']
