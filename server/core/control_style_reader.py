"""Read v21 control styles whose following bullet exposes an invalid wrapper."""
from copy import deepcopy
import json


def read_controls_before_bullets(shape,positions):
    if not positions:return {}
    from core.style_values import TEXT_RUN_FIELDS,TEXT_ROUTING_FIELDS,resolved_native_style
    from core.ops.index import ShapeIndex
    fields=TEXT_RUN_FIELDS[3:]+TEXT_ROUTING_FIELDS
    doc=shape.Page.Parent.Parent;app=doc.Application
    active_page=doc.ActivePage;tool=str(app.ActiveToolStateGuid);selected=list(doc.SelectionRange)
    dirty=bool(doc.Dirty);scratch=None;result={}
    source_rows=list(ShapeIndex(shape.Page).by_id.values())
    indices=[i for i,s in enumerate(source_rows) if str(s.StaticID)==str(shape.StaticID)]
    if len(indices)!=1:raise RuntimeError('CONTROL_STYLE_READBACK_FAILED: source frame has no unique page position')
    paragraphs=shape.Text.Story.Paragraphs;owners={}
    for position in positions:
        found=[i for i in range(1,int(paragraphs.Count)) if
            int(paragraphs.Item(i).Start)+int(paragraphs.Item(i).Length)-1==position
            and int(paragraphs.Item(i+1).Effect)==1]
        if len(found)!=1:raise RuntimeError('CONTROL_STYLE_READBACK_FAILED: control is not before a native bullet')
        owners[position]=found[0]
    try:
        # Duplicate the complete document so fonts, named defaults and color
        # context retain their original owners. A one-shape document can bind
        # inactive script fonts to the new document's defaults.
        scratch=doc.Duplicate();scratch.Activate();page=scratch.Pages.Item(int(shape.Page.Index));page.Activate()
        copied_rows=list(ShapeIndex(page).by_id.values())
        signature=lambda rows:[(int(s.Type),str(s.Name)) for s in rows]
        if signature(source_rows)!=signature(copied_rows):
            raise RuntimeError('CONTROL_STYLE_READBACK_FAILED: document copy changed page object correspondence')
        copied=copied_rows[indices[0]]
        if str(copied.Text.Story.Text)!=str(shape.Text.Story.Text):
            raise RuntimeError('CONTROL_STYLE_READBACK_FAILED: document copy changed the story')
        # v21's separator wrapper immediately before a bullet is invalid.
        # Removing only that following paragraph's effect in this disposable
        # document makes the same preceding control range readable. Paragraph
        # count, all direct character properties and actual paint are checked.
        for index in sorted({i+1 for i in owners.values()},reverse=True):
            copied.Text.Story.Paragraphs.Item(index).ApplyNoEffect()
        if int(copied.Text.Story.Paragraphs.Count)!=int(paragraphs.Count):
            raise RuntimeError('CONTROL_STYLE_READBACK_FAILED: copy paragraph membership changed')
        for position,index in owners.items():
            source=shape.Text.Story.Characters(position+1,1)
            paragraph=copied.Text.Story.Paragraphs.Item(index)
            start=int(paragraph.Start)+int(paragraph.Length)-1
            control=copied.Text.Story.Characters(start+1,1)
            if str(source.Text) not in {'\r','\n'} or str(control.Text)!=str(source.Text):
                raise RuntimeError('CONTROL_STYLE_READBACK_FAILED: copied control text differs')
            if ({key:getattr(source,key) for key in fields}!={key:getattr(control,key) for key in fields}
                    or not bool(source.Fill.CompareWith(control.Fill)) or not bool(source.Outline.CompareWith(control.Outline))):
                raise RuntimeError('CONTROL_STYLE_READBACK_FAILED: control formatting or actual paint changed in copy')
            style=control.ObjectStyle;value=json.loads(str(style.ToString()));value.pop('frame',None)
            value['character']=resolved_native_style(style.GetProperty('character'))
            result[position]=deepcopy(value)
        if bool(doc.Dirty)!=dirty:raise RuntimeError('CONTROL_STYLE_READBACK_FAILED: source dirty state changed')
        return result
    finally:
        if scratch is not None:scratch.Dirty=False;scratch.Close()
        doc.Activate();active_page.Activate()
        if str(app.ActiveToolStateGuid)!=tool:app.ActiveToolStateGuid=tool
        if [str(s.StaticID) for s in doc.SelectionRange]!=[str(s.StaticID) for s in selected]:
            doc.ClearSelection()
            if selected:
                restored=app.CreateShapeRange()
                for s in selected:restored.Add(s)
                restored.CreateSelection()
