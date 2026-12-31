# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Native document and page lookup, explicit rebinding, close and pause."""
import uuid

from core.connection import get_connection
from core.native_identity import _same_native
from core.session_snapshot import _document_fingerprint, _full_path, _safe_attr


class SessionPages:
    def get(self, session_id):
        with self._lock:
            if session_id in self._stale_sessions:
                raise RuntimeError("STALE_SESSION: CorelDRAW instance changed; attach the document again")
            session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Unknown or expired session: {session_id}")
        if session.instance_generation is not None or session.host_pid is not None:
            self._check_host(session, get_connection())
        return session

    def detach(self, session_id):
        session = self.get(session_id)

        self._call(lambda: self._expire(session), idempotent=False)

    def close(self,session_id,*,expected_revision):
        """Close the exact clean native document and expire its bound sessions.

        Saving is explicit through the existing save tools; no discard path is
        exposed. A timeout requires document discovery before another action.
        """
        session=self.get(session_id)
        def close_native():
            self._snapshot_cache.invalidate(session_id)
            if expected_revision!=session.revision:
                raise RuntimeError(f'Revision conflict: expected {expected_revision}, current {session.revision}')
            doc=self._resolve_document(session)
            self._invalidate_document(session, doc)
            self._guard(session, doc, "close")
            if _document_fingerprint(doc)!=session.fingerprint:
                raise RuntimeError('Document changed outside this MCP session. Inspect it again before closing.')
            if bool(_safe_attr(doc,'Dirty',_safe_attr(doc,'Modified',True))):
                raise RuntimeError('UNSAVED_CHANGES: save_current_document or save_document_as explicitly before closing')
            related=[s for s in self._sessions.values() if s is session or _same_native(self._documents.get(s.identity_token),doc)]
            result={'closed':False,'path':_full_path(doc),'document_name':session.document_name,
                    'expired_sessions':[s.session_id for s in related]}
            doc.Close()
            if any(_same_native(doc,d) for d in get_connection().app.Documents):
                raise RuntimeError('CLOSE_NOT_CONFIRMED: native document remains open')
            for item in related:
                self._expire(item)
            result['closed']=True
            return result
        return self._call(close_native,idempotent=False)

    def _resolve_document(self, session):
        conn = get_connection()
        if hasattr(conn, "verify_instance"):
            conn.verify_instance()
        self._check_host(session, conn)
        live = [conn.app.Documents(i) for i in range(1, int(conn.app.Documents.Count) + 1)]
        if session.identity_token:
            bound = self._documents.get(session.identity_token)
            for doc in live:
                if _same_native(bound, doc):
                    return doc
            raise RuntimeError("The document bound to this session is no longer open; attach explicitly")
        # Compatibility with non-COM test fixtures only. Production metadata
        # always contains an identity token and never takes this branch.
        if any(hasattr(doc, "_oleobj_") for doc in live):
            raise RuntimeError("Production document identity token is missing")
        matches = [doc for doc in live if _full_path(doc) == session.file_path]
        if len(matches) != 1:
            raise RuntimeError("The document bound to this session is no longer open")
        return matches[0]

    def _resolve_page(self, session, doc):
        if session.page_id:
            bound = self._pages.get(session.page_id)
            for page in doc.Pages:
                if _same_native(page, bound):
                    session.page_index = int(page.Index)
                    return page
            raise RuntimeError("The page bound to this session is no longer open")
        return doc.Pages(session.page_index)

    def bind_page(self, session_id, page_index):
        session = self.get(session_id)

        def bind():
            self._snapshot_cache.invalidate(session_id)
            doc = self._resolve_document(session)
            page = doc.Pages(page_index)
            doc.Activate()
            page.Activate()
            fingerprint = _document_fingerprint(doc)
            session.page_id = uuid.uuid4().hex
            session.binding_generation += 1
            self._pages[session.page_id] = page
            session.page_index = int(page.Index)
            session.fingerprint = fingerprint
            self._prune_pages()
            return session.public()
        return self._call(bind, idempotent=False)

    def _transaction_page(self,session,doc,binding):
        """Rebind only within an owned page transaction or its verified history.

        Arbitrary external page replacement still fails _resolve_page. This
        ordinal is from this transaction's recorded, completely checked state.
        """
        self._snapshot_cache.invalidate(session.session_id)
        page=doc.Pages.Item(binding['page_index'])
        token=binding['page_id'] or uuid.uuid4().hex
        self._pages[token]=page
        session.binding_generation += 1
        session.page_id=token
        session.page_index=int(page.Index)
        doc.Activate()
        page.Activate()

    def set_paused(self, session_id, paused):
        session = self.get(session_id)

        def transition():
            self._snapshot_cache.invalidate(session_id)
            doc = self._resolve_document(session)
            if paused:
                self._pause_fingerprints.setdefault(session_id, session.fingerprint)
            else:
                self._resolve_page(session, doc)
                current = _document_fingerprint(doc)
                previous = self._pause_fingerprints.pop(session_id, session.fingerprint)
                if current != previous:
                    self._invalidate_document(session, doc)
                    session.revision += 1
                session.fingerprint = current
            session.paused = paused
            return session.public()
        return self._call(transition)

    def _verify_binding(self, session, doc, page):
        """Recheck the live collection after calls which can pump host messages."""
        if self._sessions.get(session.session_id) is not session:
            raise RuntimeError("STALE_SESSION: session detached during execution")
        current = self._resolve_document(session)
        if not _same_native(current, doc):
            raise RuntimeError("Document identity changed during execution")
        if page is not None and not _same_native(page, self._resolve_page(session, current)):
            raise RuntimeError("Page identity changed during execution")
        self._check_host(session, get_connection())
