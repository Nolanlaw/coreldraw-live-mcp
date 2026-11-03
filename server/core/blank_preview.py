"""Render a proven empty v21 page using an isolated native color context.

CorelDRAW 2019 refuses bitmap exports without exportable objects. A native
rectangle in an owned scratch document supplies the blank paper/background;
the source document and its native undo history are never edited.
"""
from core.coordinates import Bounds,PageGeometry


def render_empty_page(doc,render):
    """Return native render metadata, or None when the page is not proven empty."""
    page=doc.ActivePage
    try:
        if any(int(layer.Shapes.Count) for layer in page.AllLayers):return None
        mode=int(page.Background)
    except AttributeError:
        return None
    if mode not in {0,1}:return None
    app=doc.Application;geometry=PageGeometry.read(doc,page)
    width=float(page.SizeWidth)*geometry.factor;height=float(page.SizeHeight)*geometry.factor
    context=doc.ColorContext.GetCopy()
    use_background=mode==1 and bool(page.PrintExportBackground)
    color=app.CreateColor();color.CopyAssign(page.Color)
    previous_tool=getattr(app,'ActiveToolStateGuid',None)
    scratch=None
    try:
        options=app.CreateStructCreateOptions()
        options.Units=3;options.PageWidth=width;options.PageHeight=height
        options.ColorContext=context
        scratch=app.CreateDocumentEx(options)
        if not bool(scratch.ColorContext.IsSame(context)):
            raise RuntimeError('BLANK_PREVIEW_COLOR_CONTEXT_FAILED: native scratch profiles differ')
        target=PageGeometry.read(scratch,scratch.ActivePage)
        left,bottom,right,top=target.rectangle(Bounds(0,0,width,height))
        rectangle=scratch.ActiveLayer.CreateRectangle(left,top,right,bottom)
        rectangle.Outline.SetNoOutline()
        rectangle.Fill.ApplyUniformFill(color if use_background else app.CreateRGBColor(255,255,255))
        result=render()
        if not result.success:raise RuntimeError(result.error or 'Native blank canvas export failed')
        return {**result.data,'shapes_count':0,'blank_page':True,
                'native_renderer':'isolated_color_context_canvas'}
    finally:
        try:
            if scratch is not None:
                scratch.Dirty=False
                scratch.Close()
        finally:
            doc.Activate()
            if previous_tool is not None and str(app.ActiveToolStateGuid)!=str(previous_tool):
                app.ActiveToolStateGuid=previous_tool
