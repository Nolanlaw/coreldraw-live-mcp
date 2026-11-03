"""Read v21's synthetic paragraph characters without losing drop-cap text.

Corel's native RTF exporter retains the letter omitted by Story.Text. RTF
decoding reuses striprtf (BSD-3-Clause); native ranges and styles remain the
authority for positions, fonts and paragraph effects.
"""
from pathlib import Path
import tempfile


def reconcile_marker_text(paragraphs, exported):
    """Match every exported paragraph against its independently read body."""
    if not exported.endswith('\n'):
        raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: missing RTF terminal paragraph')
    rich=exported[:-1].split('\n')
    if len(rich)!=len(paragraphs):
        raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: RTF paragraph count differs')
    result={}
    for paragraph,text in zip(paragraphs,rich):
        body=paragraph['text'].removesuffix('\r')
        effect=paragraph['effect']
        if effect==2:
            if not text or text[1:]!=body or len(text[0].encode('utf-16-le'))!=2:
                raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: drop-cap letter does not reconcile with native body')
            result[paragraph['start']]={'kind':'drop_cap','text':text[0]}
        else:
            if text!=body:
                raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: RTF body differs from native text')
            if effect==1:result[paragraph['start']]={'kind':'bullet','symbol':paragraph['symbol'],'font':paragraph['font']}
    return result


def read_marker_texts(shape, paragraphs):
    """Read symbols directly; recover hidden letters through an owned native copy."""
    if not any(int(p.Effect) in {1,2} for _,_,p in paragraphs):return {}
    if int(shape.Text.Frames.Count)!=1:
        raise RuntimeError('PARAGRAPH_MARKER_READBACK_UNSUPPORTED: linked paragraph effects need a story-wide export')
    from striprtf.striprtf import rtf_to_text
    from core.selection import selection_scope
    native=[{'start':lo,'text':str(p.Text),'effect':int(p.Effect),
             'symbol':str(p.BulletSymbol) if int(p.Effect)==1 else '',
             'font':str(p.BulletFont) if int(p.Effect)==1 else ''} for lo,_,p in paragraphs]
    if not any(p['effect']==2 for p in native):
        return {p['start']:{'kind':'bullet','symbol':p['symbol'],'font':p['font']} for p in native if p['effect']==1}
    root=Path(__file__).resolve().parents[2]/'output'/'.paragraph-reader'
    root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='rtf-',dir=root) as directory:
        path=Path(directory)/'paragraph.rtf'
        doc=shape.Page.Parent.Parent;app=doc.Application
        source_body=str(shape.Text.Story.Text);source_length=int(shape.Text.Story.Length)
        previous_tool=getattr(app,'ActiveToolStateGuid',None);scratch=None;copied=None
        from contextlib import contextmanager
        @contextmanager
        def preserve_source_selection():
            previous=list(doc.SelectionRange)
            try:yield
            finally:
                current=[str(s.StaticID) for s in doc.SelectionRange]
                if current!=[str(s.StaticID) for s in previous]:
                    doc.ClearSelection()
                    if previous:
                        restored=app.CreateShapeRange()
                        for selected in previous:restored.Add(selected)
                        restored.CreateSelection()
        with preserve_source_selection():
            try:
                # CreateDocumentFrom does not activate the returned document.
                # Materialize the source's lazy drop-cap child through a bound
                # native selection render before reading its ObjectStyle. This
                # reads the real source fonts/paints; fitted-copy styles are
                # never substituted. Export does not edit text or add history.
                previous_page=doc.ActivePage
                allocated=shape.Text.Frame.Range
                renderable=(bool(shape.Layer.Visible) and bool(shape.Layer.Printable)
                    and allocated is not None and int(allocated.Length)>0)
                try:
                    if renderable:
                        shape.Page.Activate()
                        preview=Path(directory)/'native-cache.png'
                        # A locked object/noneditable layer cannot enter the
                        # native selection. A bound page render still reads it.
                        selected=not bool(shape.Locked) and bool(shape.Layer.Editable)
                        with selection_scope(doc,shape) if selected else selection_scope(doc):
                            export=doc.ExportBitmap(str(preview),802,2 if selected else 1,4,128,128,72,72,
                            1,False,False,True,False,0,None,None)
                            if export is not None:export.Finish()
                            if not preview.is_file() or not preview.stat().st_size:
                                raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: native source did not render')
                finally:previous_page.Activate()
                scratch=shape.CreateDocumentFrom(True)
                copies=[s for s in scratch.ActivePage.Shapes if int(s.Type)==6 and str(s.Name)==str(shape.Name)]
                if len(copies)!=1:raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: ambiguous native text copy')
                copied=copies[0]
                if not renderable:
                    # Hidden/nonprinting or wholly overflowed text is read without
                    # making its layer visible or editable. Confirm that its
                    # complete nonpaint child style is already materialized
                    # against the unfitted native copy, rather than reporting
                    # a default-font placeholder as the source glyph.
                    from core.appearance import resolved_native_style
                    def character(candidate,start):
                        value=resolved_native_style(candidate.Text.Story.Characters(start+1,1).ObjectStyle.GetProperty('character'))
                        for key in ('fill','outline'):value.pop(key,None)
                        for script in ('latin','farEast','RTL'):value.get(script,{}).pop('fontdoc',None)
                        return value
                    for item in native:
                        if item['effect']==2 and character(shape,item['start'])!=character(copied,item['start']):
                            raise RuntimeError('PARAGRAPH_MARKER_READBACK_UNSUPPORTED: unrendered drop-cap child style is not materialized')
                # The copy retains source layer locks/visibility. Make only
                # this disposable copy selectable/exportable; source flags
                # remain protected by the complete document readback.
                copied.Locked=False
                copied.Layer.Visible=True;copied.Layer.Printable=True;copied.Layer.Editable=True
                # The RTF filter exports only allocated frame text. Fit just
                # this disposable copy so overflow letters are included; none
                # of its changed sizes or layout are used as source styles.
                if bool(copied.Text.Overflow):copied.Text.FitTextToFrame()
                if (bool(copied.Text.Overflow) or str(copied.Text.Story.Text)!=source_body
                        or int(copied.Text.Story.Length)!=source_length):
                    raise RuntimeError('PARAGRAPH_MARKER_READBACK_FAILED: native copy does not expose the complete story')
                with selection_scope(scratch,copied):scratch.Export(str(path),2053,2,None,None)
            finally:
                copied=None
                if scratch is not None:scratch.Dirty=False;scratch.Close()
                doc.Activate()
                if previous_tool is not None and str(app.ActiveToolStateGuid)!=str(previous_tool):app.ActiveToolStateGuid=previous_tool
        raw=path.read_text(encoding='utf8')
        text=rtf_to_text(raw)
    return reconcile_marker_text(native,text)


def marker_shape_metadata(runs):
    markers=[{'start_utf16':row['Start'],'count_utf16':row['Length'],**row['inline_marker']}
             for row in runs if 'inline_marker' in row]
    if not markers:return {}
    return {'paragraph_markers':markers,
            'display_text':''.join(row['inline_marker'].get('text','') if 'inline_marker' in row else row['Text'] for row in runs)}


def has_inline_markers(shape):
    if int(shape.Type)!=6:return False
    try:
        if int(shape.Text.Type) not in {1,3}:return False
        paragraphs=shape.Text.Story.Paragraphs
    except AttributeError:
        if hasattr(shape,'_oleobj_'):raise
        return False
    return any(int(paragraphs.Item(i).Effect) in {1,2} for i in range(1,int(paragraphs.Count)+1))
