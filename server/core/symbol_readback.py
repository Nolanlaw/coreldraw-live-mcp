"""Read symbol masters in an owned document duplicate, preserving source history.

Corel v21's EnterEditMode/LeaveEditMode changes IDs and history even without an
edit. The public Document.Duplicate and ActiveLayer.Shapes APIs expose unused
masters without clipboard use or changes to the original document.
"""
from core.coordinates import PageGeometry


def canonical_definition_shapes(shapes):
    """Master edit objects have temporary IDs; retain their complete content."""
    ids = {shape['shape_id']: f'definition:object:{i}' for i, shape in enumerate(shapes)}
    def visit(value, key=''):
        if isinstance(value, dict):
            return {name: visit(part, name) for name, part in value.items()}
        if isinstance(value, (list, tuple)):
            return [visit(part, key) for part in value]
        if isinstance(value, str) and (key.endswith(('_id', '_ids')) or key in {'parent_path', 'instances'}):
            return ids.get(value, value)
        return value
    result = visit(shapes)
    for shape in result:
        shape['page'] = None  # A definition belongs to the document, not a page.
    return result


def read_symbol_content(doc, roots, *, page_proof=False,style_names=None):
    """Read full master-relative geometry and optionally bind it to page state."""
    from core.ops.snapshot import inspect_document_raw
    roots = list(roots)
    if not roots:
        raise RuntimeError('SYMBOL_READBACK_FAILED: master editing layer is empty')
    factor = PageGeometry.read(doc, doc.ActivePage).factor
    frame = PageGeometry(min(float(s.LeftX) for s in roots),
                         max(float(s.TopY) for s in roots), factor)
    state = inspect_document_raw(doc, curve_detail=True, max_shapes=100000,
                                 _geometry=frame, _shapes=roots,
                                 **({'_style_names':style_names} if style_names is not None else {}))
    if state['truncated']:
        raise RuntimeError('SYMBOL_READBACK_FAILED: master geometry exceeds inspection scope')
    result = {'local_shapes': canonical_definition_shapes(state['shapes'])}
    if page_proof:
        page = inspect_document_raw(doc, curve_detail=False, max_shapes=100000, _shapes=roots,
                                    **({'_style_names':style_names} if style_names is not None else {}))
        if page['truncated']:
            raise RuntimeError('SYMBOL_READBACK_FAILED: page proof exceeds inspection scope')
        result['page_shapes'] = page['shapes']
    return result


def complete_content_proofs(doc, operations, results,*,style_names=None):
    """Materialize resource-backed proof only after EndCommandGroup.

    Pattern and opaque text paints can need an owned scratch document. Creating
    or activating it inside a native command group corrupts v21 undo history.
    """
    if not any(op['op'].startswith('symbol.') or op['op']=='shape.step_repeat' for op in operations):return
    from core.ops.index import ShapeIndex
    index=ShapeIndex(doc.ActivePage)
    for op,row in zip(operations,results):
        if op['op'].startswith('symbol.'):
            row['symbol_after']=read_symbol_content(doc,[index.resolve(sid) for sid in row['content_root_ids']],page_proof=True,
                **({'style_names':style_names} if style_names is not None else {}))
        elif op['op']=='shape.step_repeat':
            for item in row['array_instances']:
                item['content']=read_symbol_content(doc,[index.resolve(item['shape_id'])],page_proof=True,
                    **({'style_names':style_names} if style_names is not None else {}))


def add_definition_geometry(doc, definitions,*,style_names=None):
    """Populate every master, including unused ones; never enter source edit mode."""
    if not definitions:
        return definitions
    app = doc.Application
    previous = app.ActiveDocument
    scratch = doc.Duplicate()
    if scratch is None or scratch is doc or (
            hasattr(doc, '_oleobj_') and hasattr(scratch, '_oleobj_') and
            scratch._oleobj_ == doc._oleobj_):
        raise RuntimeError('SYMBOL_READBACK_FAILED: Duplicate did not return an independent document')
    editing = None
    try:
        scratch.Unit = doc.Unit
        scratch.Pages(int(doc.ActivePage.Index)).Activate()
        for definition in definitions:
            native = scratch.SymbolLibrary.Symbols.Item(definition['name'])
            native.EnterEditMode()
            editing = native
            # The editor centers masters on its page. Use the master bounding
            # box as the local frame; instance placement stays in the page read.
            content = read_symbol_content(scratch, app.ActiveLayer.Shapes,
                **({'style_names':style_names} if style_names is not None else {}))
            definition['definition_shapes'] = content['local_shapes']
            definition['definition_geometry'] = 'symbol_local_top_left_mm_v1'
            native.LeaveEditMode()
            editing = None
    finally:
        try:
            if editing is not None:
                editing.LeaveEditMode()
        finally:
            try:
                scratch.Dirty = False
                scratch.Close()
            finally:
                previous.Activate()
    return definitions
