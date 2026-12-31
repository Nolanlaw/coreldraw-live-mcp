"""Read v21 hidden-layer geometry from a disposable complete document copy.

After a CDR is reopened, CorelDRAW 2019 can refuse both GetCurveInfo and native
nodes on hidden/non-editable layers. The source remains untouched; one owned
duplicate is reused for the duration of a complete document readback.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import math

_context=ContextVar('corel_hidden_geometry_context',default=None)


@contextmanager
def hidden_geometry_context():
    existing=_context.get()
    if existing is not None:
        yield existing
        return
    state={'scratch':None}
    token=_context.set(state)
    try:
        yield state
    finally:
        try:
            scratch=state.get('scratch')
            if scratch is not None:
                scratch.Dirty=False
                scratch.Close()
            restore=state.get('restore')
            if restore is not None:restore()
        finally:
            _context.reset(token)


def is_hidden_layer(shape):
    try:return hasattr(shape,'_oleobj_') and (not bool(shape.Layer.Visible) or not bool(shape.Layer.Editable))
    except Exception:return False


def _prepare(shape,state):
    from core.native_identity import _same_native
    doc=shape.Page.Parent.Parent
    if state.get('scratch') is not None:
        if not _same_native(doc,state['source']):raise RuntimeError('HIDDEN_GEOMETRY_FAILED: multiple source documents')
        return doc,state['scratch']
    app=doc.Application
    active_doc=app.ActiveDocument
    active_page=active_doc.ActivePage
    active_tool=str(app.ActiveToolStateGuid)
    selected=list(doc.SelectionRange)
    source_dirty=bool(doc.Dirty)
    def restore():
        # Source selection can be affected by switching documents in v21.
        current=[str(s.StaticID) for s in doc.SelectionRange]
        wanted=[str(s.StaticID) for s in selected]
        if current!=wanted:
            doc.Activate();doc.ClearSelection()
            if selected:
                selection=app.CreateShapeRange()
                for item in selected:selection.Add(item)
                selection.CreateSelection()
        active_doc.Activate();active_page.Activate()
        if str(app.ActiveToolStateGuid)!=active_tool:app.ActiveToolStateGuid=active_tool
        if bool(doc.Dirty)!=source_dirty:
            raise RuntimeError('HIDDEN_GEOMETRY_FAILED: source dirty state changed')
    state.update(source=doc,restore=restore)
    scratch=doc.Duplicate()
    state['scratch']=scratch
    restore()
    return doc,scratch


def _read(shape,detail,state):
    from core.ops.index import ShapeIndex
    from core.ops.curve_native import _curve_readback, _curve_signature
    from core.coordinates import PageGeometry
    doc,scratch=_prepare(shape,state)
    page=shape.Page;number=int(page.Index)
    if number<1:raise RuntimeError('HIDDEN_GEOMETRY_FAILED: hidden master-page geometry needs explicit support')
    original=ShapeIndex(page)
    source_rows=list(original.by_id.values())
    sid=str(shape.StaticID)
    indices=[i for i,item in enumerate(source_rows) if str(item.StaticID)==sid]
    if len(indices)!=1:raise RuntimeError('HIDDEN_GEOMETRY_FAILED: source object is ambiguous')
    try:
        scratch.Activate();copy_page=scratch.Pages.Item(number);copy_page.Activate()
        duplicate=ShapeIndex(copy_page);copy_rows=list(duplicate.by_id.values())
        def signature(index,rows):
            positions={str(item.StaticID):i for i,item in enumerate(rows)}
            return [(int(item.Type),str(item.Name),str(item.Layer.Name),
                     tuple(positions[parent] for parent in index.parent_paths[str(item.StaticID)]))
                    for item in rows]
        if signature(original,source_rows)!=signature(duplicate,copy_rows):
            raise RuntimeError('HIDDEN_GEOMETRY_FAILED: copied page object correspondence changed')
        copied=copy_rows[indices[0]]
        layer=copied.Layer
        if not bool(layer.Visible):layer.Visible=True
        if not bool(layer.Editable):layer.Editable=True
        if bool(copied.Locked):copied.Locked=False
        old_geo=PageGeometry.read(doc,page);new_geo=PageGeometry.read(scratch,copy_page)
        old=old_geo.read_bounds(shape);new=new_geo.read_bounds(copied)
        if any(not math.isclose(getattr(old,k),getattr(new,k),abs_tol=.00002,rel_tol=0)
               for k in ('x','y','width','height')) or not math.isclose(float(shape.RotationAngle),float(copied.RotationAngle),abs_tol=.00001,rel_tol=0):
            raise RuntimeError('HIDDEN_GEOMETRY_FAILED: copied object placement changed')
        curve=copied.Curve if int(copied.Type)==3 else copied.DisplayCurve
        return (_curve_readback(copied,new_geo,curve) if detail else _curve_signature(copied,new_geo,curve))
    finally:
        state['restore']()


def read_hidden_geometry(shape,*,detail=False):
    state=_context.get()
    if state is not None:return _read(shape,detail,state)
    with hidden_geometry_context() as state:
        return _read(shape,detail,state)
