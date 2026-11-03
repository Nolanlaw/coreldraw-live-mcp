"""An empty preview must preserve the source and use native color management."""
from types import SimpleNamespace as NS
from pathlib import Path
import pytest
from core.blank_preview import render_empty_page


class Color:
    def __init__(self,value=None):self.value=value
    def CopyAssign(self,other):self.value=other.value


class Context:
    def GetCopy(self):return self
    def IsSame(self,other):return self is other


def fixture():
    source=NS(Unit=1,ColorContext=Context())
    page=NS(AllLayers=[NS(Shapes=NS(Count=0))],Background=1,PrintExportBackground=True,
        Color=Color('native-cmyk-background'),SizeWidth=4,SizeHeight=3,LeftX=2,TopY=5)
    source.ActivePage=page
    app=NS(ActiveDocument=source,ActiveToolStateGuid='source-tool',created=[])
    source.Application=app
    app.ConvertUnits=lambda value,a,b:value*25.4
    app.CreateColor=Color
    app.CreateRGBColor=lambda *rgb:Color(tuple(rgb))
    app.CreateStructCreateOptions=lambda:NS()
    def create(options):
        scratch=NS(Unit=3,Application=app,ColorContext=options.ColorContext,Dirty=True,closed=False)
        scratch.ActivePage=NS(SizeWidth=options.PageWidth,SizeHeight=options.PageHeight,LeftX=0,TopY=options.PageHeight)
        def rectangle(*bounds):
            result=NS(bounds=bounds,outline=True,color=None)
            result.Outline=NS(SetNoOutline=lambda:setattr(result,'outline',False))
            result.Fill=NS(ApplyUniformFill=lambda color:setattr(result,'color',color.value))
            scratch.rectangle=result
            return result
        scratch.ActiveLayer=NS(CreateRectangle=rectangle)
        scratch.Close=lambda:setattr(scratch,'closed',True)
        app.ActiveDocument=scratch;app.ActiveToolStateGuid='scratch-tool';app.created.append((options,scratch))
        return scratch
    app.CreateDocumentEx=create
    source.Activate=lambda:setattr(app,'ActiveDocument',source)
    return source,app


@pytest.mark.parametrize('mode,printable,color',[(1,True,'native-cmyk-background'),(1,False,(255,255,255)),(0,True,(255,255,255))])
def test_empty_native_preview_copies_profiles_units_and_uses_the_exportable_background(mode,printable,color):
    source,app=fixture();source.ActivePage.Background=mode;source.ActivePage.PrintExportBackground=printable
    # Canonical page coordinates are converted without changing source Unit.
    def checked_render():
        scratch=app.ActiveDocument
        assert scratch is not source and scratch.rectangle.color==color and not scratch.rectangle.outline
        assert scratch.rectangle.bounds==pytest.approx((0,76.2,101.6,0))
        return NS(success=True,data={'actual_width_px':1000,'actual_height_px':750,'shapes_count':1})
    result=render_empty_page(source,checked_render)
    options,scratch=app.created[0]
    assert (options.Units,options.PageWidth,options.PageHeight)==pytest.approx((3,101.6,76.2))
    assert result['shapes_count']==0 and result['blank_page'] and result['native_renderer']=='isolated_color_context_canvas'
    assert scratch.closed and scratch.Dirty is False and app.ActiveDocument is source
    assert source.Unit==1 and app.ActiveToolStateGuid=='source-tool'


@pytest.mark.parametrize('case',['master_object','local_object','bitmap_background'])
def test_unproven_or_nonempty_pages_keep_the_normal_export_path(case):
    source,app=fixture()
    if case=='bitmap_background':source.ActivePage.Background=2
    else:source.ActivePage.AllLayers.append(NS(Shapes=NS(Count=1)))
    assert render_empty_page(source,lambda:pytest.fail('must not render a blank substitute')) is None
    assert app.created==[] and app.ActiveDocument is source


def test_native_export_failure_closes_only_the_scratch_and_restores_source_context():
    source,app=fixture()
    with pytest.raises(RuntimeError,match='fixture export failed'):
        render_empty_page(source,lambda:NS(success=False,error='fixture export failed'))
    assert app.created[0][1].closed and app.ActiveDocument is source and app.ActiveToolStateGuid=='source-tool'


def test_color_context_mismatch_is_rejected_before_rendering():
    source,app=fixture();create=app.CreateDocumentEx
    def mismatch(options):
        scratch=create(options);scratch.ColorContext=Context();return scratch
    app.CreateDocumentEx=mismatch
    with pytest.raises(RuntimeError,match='BLANK_PREVIEW_COLOR_CONTEXT_FAILED'):
        render_empty_page(source,lambda:pytest.fail('mismatched native profiles'))
    assert app.created[0][1].closed and app.ActiveDocument is source


@pytest.mark.parametrize('region',[None,{'x':5,'y':10,'width':20,'height':15}])
def test_production_png_export_uses_native_scratch_for_an_empty_page_and_preserves_region(monkeypatch,tmp_path,region):
    from tools import export as exports
    source,app=fixture();source.ActivePage.Shapes=NS(Count=0)
    app.CreateRect=lambda *args:args
    def empty_export(*args):raise RuntimeError('native v21 cannot export an empty page')
    source.ExportBitmap=empty_export
    source.Export=lambda *args:pytest.fail('must not retry an empty source export')
    create=app.CreateDocumentEx;exports_seen=[]
    def scratch_with_native_export(options):
        scratch=create(options)
        def export(path,*args):
            exports_seen.append(args)
            return NS(Finish=lambda:Path(path).write_bytes(b'\x89PNG\r\n\x1a\nnative-scratch-fixture'))
        scratch.ExportBitmap=export
        return scratch
    app.CreateDocumentEx=scratch_with_native_export
    def safe_call(action,**kwargs):
        try:return {'success':True,'result':action()}
        except Exception as exc:return {'success':False,'error':str(exc)}
    monkeypatch.setattr(exports,'get_connection',lambda:NS(status=NS(connected=True),app=app,safe_call=safe_call))
    result=exports.export_preview_png(str(tmp_path/'blank.png'),width_px=800,region_mm=region)
    assert result.success and result.data['blank_page'] and result.data['region_mm']==region
    assert len(exports_seen)==1 and app.ActiveDocument is source and app.created[0][1].closed
    if region is not None:
        assert exports_seen[0][-1]==pytest.approx((5,51.2,20,15))
