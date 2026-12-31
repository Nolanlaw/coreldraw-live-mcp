# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Protected native undo/redo with whole-document restoration checks."""
from core.connection import get_connection
from core.session_snapshot import _state_fingerprint, semantic_document
from core.session_transaction import _CommandGroup


class SessionHistory:
    def undo(self, session_id, redo=False):
        session = self.get(session_id)
        source = self._redo[session_id] if redo else self._undo[session_id]
        destination = self._undo[session_id] if redo else self._redo[session_id]

        intent={"native_issued":False}
        def undo(doc,before_state):
            if not source:
                raise RuntimeError("There is no verified Agent batch to redo" if redo else "There is no verified Agent batch to undo")
            batch = source[-1]
            expected, wanted = (batch["before"], batch["after"]) if redo else (batch["after"], batch["before"])
            if _state_fingerprint(before_state) != expected:
                raise RuntimeError("Document changed outside this MCP session; cannot undo a human edit")
            intent.update(native_issued=True,batch=batch,wanted=wanted,doc=doc)
            if redo:
                doc.Redo()
                order=batch.get('page_replay_order')
                if order and _state_fingerprint(semantic_document(doc)) == expected:
                    # v21 loses the native page-move redo when binding the
                    # original page after Undo switches the active page. Only
                    # replay after native Redo has demonstrably left the whole
                    # verified preimage unchanged. The new command group is
                    # checked against the original complete after-state below.
                    app=get_connection().app
                    def replay():
                        original = list(doc.Pages)
                        for position, old_index in enumerate(order, 1):
                            page = original[old_index-1]
                            if int(page.Index) != position:
                                page.MoveTo(position)
                    _CommandGroup().run(doc, app, "Redo " + batch["label"], replay)
                    intent['page_redo_replayed']=True
            else:
                doc.Undo()
            binding=batch.get(('after' if redo else 'before')+'_binding')
            if binding is not None:self._transaction_page(session,doc,binding)
            return {'page_redo_replayed':True} if intent.get('page_redo_replayed') else None
        def verify(doc,before_state,after_state,value):
            actual=_state_fingerprint(after_state)
            if actual != intent['wanted']:
                from core.verification import dimension_restoration_differences,differences
                side='after' if redo else 'before'
                wanted_state=intent['batch'].get(side+'_state')
                if wanted_state is None or dimension_restoration_differences(wanted_state,after_state):
                    session.recovery_required = True
                    if 'before_binding' in intent['batch']:
                        raise RuntimeError('RECOVERY_REQUIRED: native page history differs: '+
                            str(differences(wanted_state,after_state)[:8]))
                    raise RuntimeError("RECOVERY_REQUIRED: native undo did not restore the verified Agent state")
                value={'restoration':'verified_with_native_dimension_precision',
                       'dimension_precision_mm':0.0001,'observed_differences':differences(wanted_state,after_state)}
                # Rebind the now-verified boundary to the actual native state.
                # The next tool still uses an exact fingerprint to detect human
                # edits; a tolerance is never applied to external changes.
                intent['batch'][side]=actual
                intent['batch'][side+'_state']=after_state
                adjacent_side='before' if redo else 'after'
                if len(source)>1 and source[-2][adjacent_side]==intent['wanted']:
                    source[-2][adjacent_side]=actual
                    if adjacent_side+'_state'in source[-2]:source[-2][adjacent_side+'_state']=after_state
            return value

        def complete(payload):
            source.pop()
            destination.append(intent['batch'])
            session.revision += 1
            payload["revision"] = payload["session"]["revision"] = session.revision

        def failed(exc):
            if intent["native_issued"]:
                self._mark_recovery(session, intent["doc"])

        return self.execute(session_id, undo, mode="history", refresh_fingerprint=True,
                            with_before_snapshot=True, postflight=verify, on_error=failed, on_complete=complete)
