# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Page, style, table, clone, symbol and editable text operations."""
from __future__ import annotations

from core.fonts import font_plan, apply_font_plan, preserve_text_format
from core.appearance import read_native_styles, read_text_runs, apply_text_style
from core.artistic_media import create_calligraphic
from core.artistic_media_edit import edit_calligraphic
from core.text_flow import apply_link_frames, apply_unlink_frame
from core.clones import apply_clone
from core.symbols import apply_symbol
from core.symbol_readback import read_symbol_content
from core.named_styles import apply_named_style
from core.master_conversion import apply_master_conversion
from core.paragraph_formatting import apply_paragraph_change
from core.tables import apply_table
from core.pages import apply_page_change
from core.text_path import apply_fit_to_path, apply_path_options, apply_detach_from_path, read_text_path_state
from core.text_edits import _set_text_bold, _set_text_content, _set_text_font, _set_text_size
from core.ops.index import _walk_shapes, ShapeIndex
from core.ops.context import _layer, _position, Step


def page_change(step: Step):
    doc, page_plan = step.run.doc, step.run.page_plan
    op = step.op
    page_info=apply_page_change(doc,op,page_plan)
    step.item.update(page_info)


def master_conversion(step: Step):
    doc, master_plan = step.run.doc, step.run.master_plan
    op = step.op
    master_info=apply_master_conversion(doc,op,master_plan)
    step.item.update(master_info)


def paragraph(step: Step):
    doc, paragraph_plan = step.run.doc, step.run.paragraph_plan
    op, shape = step.op, step.shape
    paragraph_info=apply_paragraph_change(doc,op,paragraph_plan,shape)
    step.item.update(paragraph_info)
    return shape


def named_style(step: Step):
    doc, style_plan = step.run.doc, step.run.style_plan
    op, shape = step.op, step.shape
    style_info=apply_named_style(doc,op,shape)
    style_info['affected_shape_ids']=style_plan['affected_ids']
    step.item.update(style_info)
    return shape


def create_stroke(step: Step):
    doc, page, index = step.run.doc, step.run.page, step.run.index
    op, shape = step.op, step.shape
    shape,artistic_info=create_calligraphic(doc,_layer(page,op.get('layer','')),op)
    created=[(s,p) for s,p in _walk_shapes(page.Shapes) if str(s.StaticID) not in index.by_id]
    artistic_info['created_ids']=[str(s.StaticID) for s,_ in created]
    for s,p in created:index.add(s,p)
    step.item.update(artistic_info)
    return shape


def edit_stroke(step: Step):
    doc, page, index = step.run.doc, step.run.page, step.run.index
    op, shape = step.op, step.shape
    old_ids=set(index.by_id)
    shape,artistic_info=edit_calligraphic(doc,shape,op)
    index.refresh(ShapeIndex(page))
    artistic_info.update(created_ids=sorted(set(index.by_id)-old_ids),
                         deleted_ids=sorted(old_ids-set(index.by_id)))
    step.item.update(artistic_info)
    return shape


def table(step: Step):
    doc, page, geo = step.run.doc, step.run.page, step.run.geo
    index = step.run.index
    op, shape = step.op, step.shape
    name = op["op"]
    shape,table_info=apply_table(shape,op,doc,geo)
    if name=='table.create':
        shape.Name=op.get('name') or f'agent_{shape.StaticID}'
    # Structural edits create/remove cell and text descendants.
    # Rebuild the index from the actual page, never infer their IDs.
    index.refresh(ShapeIndex(page))
    step.item.update(table_info)
    return shape


def clone(step: Step):
    doc, geo = step.run.doc, step.run.geo
    op, shape = step.op, step.shape
    name = op["op"]
    source=shape
    before_clone_styles=read_native_styles(source,native_clone=True) if name=='shape.create_clone' else None
    shape,clone_info=apply_clone(shape,op,doc,geo)
    if name=='shape.create_clone':
        clone_info.update(source_native_styles_before=before_clone_styles,created_ids=[str(shape.StaticID)])
    step.item.update(clone_info)
    return shape


def symbol(step: Step):
    doc, geo, source_content = step.run.doc, step.run.geo, step.run.source_content
    defer_content_proofs = step.run.defer_content_proofs
    op, shape = step.op, step.shape
    name = op["op"]
    before_roots=([shape] if name=='symbol.define' else list(shape.Shapes)) if shape is not None else None
    symbol_before=(source_content if source_content is not None else
        read_symbol_content(doc,before_roots,page_proof=True)) if before_roots is not None else None
    native,symbol_info=apply_symbol(shape,op,doc,geo)
    if name=='symbol.detach':
        roots=[native.Item(i) for i in range(1,int(native.Count)+1)]
        shape=None
    else:
        shape=native
        shape.Name=op.get('name') or f'agent_{shape.StaticID}'
        roots=list(shape.Shapes)
    symbol_info.update(symbol_before=symbol_before,content_root_ids=[str(s.StaticID) for s in roots])
    if not defer_content_proofs:symbol_info['symbol_after']=read_symbol_content(doc,roots,page_proof=True)
    step.item.update(symbol_info)
    return shape


def text_content(step: Step):
    geo = step.run.geo
    op, shape = step.op, step.shape
    anchor=geo.read_bounds(shape)
    _set_text_content(shape.Text, op["value"])
    left,top=geo.point(anchor.x,anchor.y)
    step.recheck()
    _position(shape,left,top-shape.SizeHeight)
    return shape


def text_path(step: Step):
    doc, geo, index = step.run.doc, step.run.geo, step.run.index
    op, shape = step.op, step.shape
    name = op["op"]
    before_path=read_text_path_state(shape,doc,geo)
    other=index.resolve(op['path_shape_id']) if name=='text.fit_to_path' else index.resolve(before_path['path_shape_id'])
    index.require_live(other)
    if name=='text.fit_to_path':apply_fit_to_path(shape,other,op,doc,geo)
    elif name=='text.path_options':apply_path_options(shape,op,doc,geo)
    else:apply_detach_from_path(shape,op,doc,geo)
    after_path=read_text_path_state(shape,doc,geo)
    text_path_info={'text_path_before':before_path,'text_path_after':after_path,
        'path_shape_id':str(other.StaticID),'text_path_participant_ids':[str(shape.StaticID),str(other.StaticID)],
        'native_text_type':int(shape.Text.Type)}
    step.item.update(text_path_info)
    return shape


def text_flow(step: Step):
    page, index = step.run.page, step.run.index
    op, shape = step.op, step.shape
    name = op["op"]
    old_ids=set(index.by_id)
    # Do not create/activate scratch documents inside Corel's
    # command group. Empty control paints use native CompareWith
    # here and complete resource/style readback after EndGroup.
    def transaction_runs(item):
        return read_text_runs(item, defer_control_paints=True)
    flow_info=(apply_link_frames(shape,index.resolve(op['target_shape_id']),op=op,read_runs=transaction_runs)
        if name=='text.link_frames' else apply_unlink_frame(shape,op=op,read_runs=transaction_runs))
    fresh=ShapeIndex(page)
    if set(fresh.by_id)-old_ids!=set(flow_info.get('created_ids',[])) or old_ids-set(fresh.by_id)!=set(flow_info.get('deleted_ids',[])):
        raise RuntimeError('PRESERVATION_FAILED: text flow changed unrelated object identities')
    if 'replaced_source_id'in flow_info:
        index.replacements[flow_info['replaced_source_id']]=flow_info['shape_id']
        shape=fresh.by_id[flow_info['shape_id']]
    index.refresh(fresh)
    step.item.update(flow_info)
    return shape


def text_style(step: Step):
    geo = step.run.geo
    op, shape = step.op, step.shape
    anchor=geo.read_bounds(shape)
    if any(key in op for key in ('italic','underline','strikethrough','position','horizontal_shift','vertical_shift',
                                'alignment','character_spacing','word_spacing','line_spacing','start')):
        apply_text_style(shape,op)
        left,top=geo.point(anchor.x,anchor.y)
        step.recheck()
        _position(shape,left,top-shape.SizeHeight)
        step.item.update(shape_id=str(shape.StaticID), name=str(shape.Name))
        return None
    changed=[]
    if 'font_size_pt' in op:changed.append('Size')
    if 'bold' in op:changed.append('Bold')
    with preserve_text_format(shape.Text.Story,changed):
        if op.get("font_family"):
            _set_text_font(shape.Text, op["font_family"])
        if op.get("font_size_pt"):
            step.recheck()
            _set_text_size(shape.Text, op["font_size_pt"])
        if "bold" in op:
            step.recheck()
            _set_text_bold(shape.Text, op["bold"])
        if op.get("fallback_font_family"):
            step.recheck()
            apply_font_plan(shape.Text, font_plan(op["font_family"], str(shape.Text.Story.Text), op["fallback_font_family"]))
    left,top=geo.point(anchor.x,anchor.y)
    step.recheck()
    _position(shape,left,top-shape.SizeHeight)
    return shape
