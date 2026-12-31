# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Freeze the compiled batch and prepare the native proofs before opening a group."""
from __future__ import annotations

from core.batch_compiler import compile_batch
from core.operations import ShapeIndex, font_reports, inspect_document_raw, prepare_operations


class _ReviewedSlice(list):
    """Keep the file tool's list delegation contract and its validated IR."""

    def __init__(self, operations):
        self.batch = compile_batch(operations)
        super().__init__(self.batch.operations)



class PreparedEdit:
    def __init__(self, session, page_id, generation, compiled):
        self.session = session
        self.page_id = page_id
        self.generation = generation
        self.compiled = compiled
        self.progress = {"phase": "queued"}
        self.index = self.content = self.mesh = self.style = None
        self.master = self.paragraph = self.page = None
        self.fonts = []

    def preflight(self, doc, before_document):
        session, compiled = self.session, self.compiled
        operations, allowed_changes = compiled.operations, compiled.allowed_changes
        self.progress["phase"] = "preflight"
        if self.page_id != session.page_id or self.generation != getattr(session, "binding_generation", 0):
            raise RuntimeError("PAGE_CONFLICT: the request targets a different bound page")
        self.index=ShapeIndex(doc.ActivePage)
        from core.pages import PAGE_OP_NAMES,prepare_page_change
        if operations[0]['op'] in PAGE_OP_NAMES:
            if len(operations)!=1 or allowed_changes is not None:
                raise ValueError('Page lifecycle uses one complete document intent; omit allowed_changes')
            self.page=prepare_page_change(doc,before_document,operations[0],session.page_index)
        if operations[0]['op']=='text.set_paragraph':
            if allowed_changes is not None:raise ValueError('Paragraph formatting uses complete intent; omit allowed_changes')
            from core.paragraph_formatting import prepare_paragraph_change
            op=operations[0]
            self.paragraph=prepare_paragraph_change(doc,before_document,op,self.index.resolve_op_target(op))
        from core.named_styles import NAMED_STYLE_OPS
        if operations[0]['op']=='layer.set_master':
            if allowed_changes is not None:raise ValueError('Layer ownership uses complete cross-page intent; omit allowed_changes')
            from core.master_conversion import prepare_master_conversion
            self.master=prepare_master_conversion(doc,before_document,operations[0])
        if operations[0]['op'] in NAMED_STYLE_OPS:
            if allowed_changes is not None:raise ValueError('Named-style transactions use complete resource and reference intent; omit allowed_changes')
            from core.style_object_verification import prepare_style_change
            op=operations[0]
            self.style=prepare_style_change(doc,before_document,op,self.index.resolve_op_target(op))
        prepare_operations(doc, operations,index=self.index,compiled=compiled,
                           **({'style_plan':self.style} if self.style is not None else {}),
                           **({'master_plan':self.master} if self.master is not None else {}),
                           **({'paragraph_plan':self.paragraph} if self.paragraph is not None else {}),
                           **({'page_plan':self.page} if self.page is not None else {}))
        if "text" in compiled.op_families:
            self.fonts.extend(font_reports(doc, operations, index=self.index))
        self._content_proofs(doc, before_document)

    def _content_proofs(self, doc, before_document):
        operations = self.compiled.operations
        # Full copy proofs may export embedded paints in a scratch CDR.
        # Read source proof before BeginCommandGroup, never inside it.
        op=operations[0]
        if op['op'] == 'fill.set_mesh_nodes':
            from core.mesh_node_native import prepare_mesh_node_plan
            source=self.index.resolve_op_target(op)
            self.mesh=prepare_mesh_node_plan(source,op,doc)
        if op['op'] in {'symbol.define','symbol.detach','shape.step_repeat'}:
            from core.symbol_readback import read_symbol_content
            source=self.index.resolve_op_target(op)
            roots=list(source.Shapes) if op['op']=='symbol.detach' else [source]
            sheet=before_document.get('style_sheet')
            names=({row['name'] for key in ('styles','style_sets','object_defaults') for row in sheet[key]} if sheet is not None else None)
            self.content=read_symbol_content(doc,roots,page_proof=True,
                **({'style_names':names} if names is not None else {}))
