# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Document-bound sessions and verified command groups.

Adapted from CubicDev1/corel-mcp (Apache-2.0). Native references stay on the
single COM apartment. Names/ordinals never rebind a closed production session.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from core.connection import get_connection,operation_timeout
from core.constants import cdr

SessionMode = Literal["edit_active", "edit_file", "create_new", "duplicate_then_edit"]


@dataclass
class DocumentSession:
    session_id: str
    mode: SessionMode
    document_name: str
    file_path: str
    document_ordinal: int
    revision: int = 0
    fingerprint: str = ""
    created_at: str = ""
    identity_token: str = ""
    page_id: str = ""
    page_index: int = 1
    paused: bool = False
    display_mode: str = 'quick'
    recovery_required: bool = False

    def public(self):
        return {**asdict(self), "coordinate_space": "page_top_left", "unit": "mm",
                "instance_id": getattr(get_connection().status, "instance_id", None)}


def _safe_attr(obj, name, default=""):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _full_path(doc):
    folder = str(_safe_attr(doc, "FilePath", "") or "")
    name = str(_safe_attr(doc, "FileName", "") or _safe_attr(doc, "Name", "") or "Untitled")
    return os.path.normcase(os.path.abspath(os.path.join(folder, name))) if folder else ""


def semantic_document(doc,*,reader_contract_version=None):
    from core.text_style_boundaries import native_text_readback
    from core.hidden_geometry import hidden_geometry_context
    with native_text_readback(complete=reader_contract_version not in (2,3)), hidden_geometry_context():
        return _semantic_document(doc,reader_contract_version=reader_contract_version)


def _semantic_document(doc,*,reader_contract_version=None):
    from core.operations import inspect_document_raw
    from core.named_style_readback import read_stylesheet
    if reader_contract_version not in (None,2,3,4) or isinstance(reader_contract_version,bool):
        raise ValueError('Unsupported native snapshot reader contract')
    # Old saved CSV checkpoints require the old native storage representation,
    # including v21's inherited child serialization. Current sessions use the
    # complete v4 character boundaries, v3 style graph and effective paints.
    sheet=read_stylesheet(doc) if reader_contract_version!=2 else None
    style_names=({row['name'] for key in ('styles','style_sets','object_defaults') for row in sheet[key]}
                 if sheet is not None else None)
    def read_page(document,*args,**kwargs):
        if style_names is not None:kwargs['_style_names']=style_names
        return inspect_document_raw(document,*args,**kwargs)
    pages = []
    first_page=None
    for page in doc.Pages:
        state = read_page(doc, int(page.Index), max_shapes=100000, curve_detail=False)
        if state["truncated"]:
            raise RuntimeError("Document exceeds the verified inspection scope")
        if first_page is None:first_page=state
        pages.append({key: state[key] for key in ("canvas", "layers", "shapes")})
        if reader_contract_version not in (2,3) and hasattr(doc,'_oleobj_'):
            pages[-1]['name']=str(_safe_attr(page,'Name',''))
        for key in ("color_context", "background", "master_layers", "all_layers"):
            if key in state:pages[-1][key]=state[key]
    result = {"unit": int(_safe_attr(doc, "Unit", 3)),
            "reference_point": _safe_attr(doc, "ReferencePoint", None),
            "origin": [_safe_attr(doc, "DrawingOriginX", 0), _safe_attr(doc, "DrawingOriginY", 0)],
            "rulers": {"horizontal": _safe_attr(_safe_attr(doc, "Rulers", None), "HUnits", None),
                       "vertical": _safe_attr(_safe_attr(doc, "Rulers", None), "VUnits", None)},
            "pages": pages}
    from core.layout_readback import master_snapshot
    master = master_snapshot(doc, read_page,first_page=first_page)
    if master is not None:
        result.update(readback_contract_version=2, master_page=master)
        master_ids={shape['shape_id'] for shape in master['shapes']}
        for page in pages:
            page['master_shape_ids']=[s['shape_id'] for s in page['shapes'] if s['shape_id'] in master_ids]
            source={s['shape_id']:s for s in master['shapes']}
            offsets=[(round(s['bounds']['x']-source[s['shape_id']]['bounds']['x'],5)+0.0,
                      round(s['bounds']['y']-source[s['shape_id']]['bounds']['y'],5)+0.0)
                     for s in page['shapes'] if s['shape_id'] in master_ids]
            if offsets and any(abs(dx-offsets[0][0])>.00002 or abs(dy-offsets[0][1])>.00002 for dx,dy in offsets):
                raise RuntimeError('MASTER_PROJECTION_INCONSISTENT: shared objects do not have one native page placement')
            page['master_projection_offset_mm']=list(offsets[0]) if offsets else None
    if hasattr(doc, '_oleobj_') or hasattr(doc, 'SymbolLibrary'):
        from core.symbols import read_symbol_library
        result['symbol_library'] = read_symbol_library(doc, include_geometry=True,
            **({'style_names':style_names} if style_names is not None else {}))
    if sheet is not None:result.update(readback_contract_version=3 if reader_contract_version==3 else 4,style_sheet=sheet)
    return result


def _document_fingerprint(doc):
    return _state_fingerprint(semantic_document(doc))


def _state_fingerprint(state):
    from core.verification import canonical_dimension_parts
    return hashlib.sha256(json.dumps(canonical_dimension_parts(state), sort_keys=True,
                                    ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def _same_native(left, right):
    if left is right:
        return True
    if hasattr(left, "_oleobj_") and hasattr(right, "_oleobj_"):
        if left._oleobj_ == right._oleobj_:
            return True
        # Corel 2019 returns a fresh COM identity for the same Page on each
        # query. Its native object-manager tree handle is stable while alive.
        try:
            return int(left.TreeNode.Handle) == int(right.TreeNode.Handle)
        except Exception:
            return False
    return False


class SessionManager:
    def __init__(self):
        self._sessions = {}
        self._documents = {}
        self._pages = {}
        self._undo = {}
        self._redo = {}
        self._lock = threading.RLock()

    def list_sessions(self):
        with self._lock:
            return [{**session.public(), 'can_undo': bool(self._undo.get(key)),
                     'can_redo': bool(self._redo.get(key))}
                    for key, session in self._sessions.items()]

    def _ensure_connected(self):
        conn = get_connection()
        if conn.status.connected and conn.is_alive():
            return
        with self._lock:
            if not conn.connect():
                raise RuntimeError(conn.status.last_error or "CorelDRAW is not connected")

    def _metadata(self, doc, ordinal):
        token, page_id = uuid.uuid4().hex, uuid.uuid4().hex
        self._documents[token] = doc
        self._pages[page_id] = doc.ActivePage
        return {"name": str(_safe_attr(doc, "FileName") or _safe_attr(doc, "Name", "Untitled")),
                "path": _full_path(doc), "ordinal": ordinal,
                "fingerprint": _document_fingerprint(doc), "identity_token": token,
                "page_id": page_id, "page_index": int(doc.ActivePage.Index)}

    def list_documents(self):
        self._ensure_connected()
        conn = get_connection()

        def read():
            from core.coordinates import PageGeometry
            active = conn.app.ActiveDocument if int(conn.app.Documents.Count) else None
            result = []
            for ordinal in range(1, int(conn.app.Documents.Count) + 1):
                doc = conn.app.Documents(ordinal)
                page = doc.ActivePage
                geo = PageGeometry.read(doc, page)
                result.append({"ordinal": ordinal, "name": str(doc.FileName or doc.Name),
                               "path": _full_path(doc), "active": active is not None and _same_native(doc, active),
                               "modified": bool(_safe_attr(doc, "Dirty", _safe_attr(doc, "Modified", False))), "pages": int(doc.Pages.Count),
                               "current_page": int(page.Index), "native_unit": int(doc.Unit),
                               "width_mm": round(page.SizeWidth * geo.factor, 5),
                               "height_mm": round(page.SizeHeight * geo.factor, 5)})
            return result
        return self._call(read)

    def _call(self, function, **kwargs):
        kwargs['timeout']=operation_timeout(kwargs.get('timeout'))
        result = get_connection().safe_call(function, **kwargs)
        if not result["success"]:
            raise RuntimeError(result.get("error") or "CorelDRAW operation failed")
        return result["result"]

    def _register(self, metadata, mode):
        session = DocumentSession(
            session_id=f"sess_{uuid.uuid4().hex[:16]}", mode=mode,
            document_name=str(metadata["name"]), file_path=str(metadata["path"]),
            document_ordinal=int(metadata["ordinal"]), fingerprint=str(metadata.get("fingerprint", "")),
            created_at=datetime.now(timezone.utc).isoformat(),
            identity_token=metadata.get("identity_token", ""), page_id=metadata.get("page_id", ""),
            page_index=metadata.get("page_index", 1),
        )
        with self._lock:
            self._sessions[session.session_id] = session
            self._undo[session.session_id] = []
            self._redo[session.session_id] = []
        return session

    def attach_active(self, mode="edit_active"):
        self._ensure_connected()
        conn = get_connection()

        def attach():
            if not int(conn.app.Documents.Count):
                raise RuntimeError("No document is open in CorelDRAW")
            active = conn.app.ActiveDocument
            for ordinal in range(1, int(conn.app.Documents.Count) + 1):
                doc = conn.app.Documents(ordinal)
                if _same_native(active, doc):
                    return self._metadata(doc, ordinal)
            raise RuntimeError("Active document identity could not be verified")
        return self._register(self._call(attach), mode)

    def attach_by_name(self, name_or_path, mode="edit_file"):
        self._ensure_connected()
        conn = get_connection()
        target_path = os.path.normcase(os.path.abspath(name_or_path)) if os.path.isabs(name_or_path) else ""
        target_name = os.path.normcase(name_or_path)

        def attach():
            matches = []
            for ordinal in range(1, int(conn.app.Documents.Count) + 1):
                doc = conn.app.Documents(ordinal)
                if target_path:
                    matches_target = _full_path(doc) == target_path
                else:
                    matches_target = target_name in {os.path.normcase(str(doc.FileName)), os.path.normcase(str(doc.Name))}
                if matches_target:
                    matches.append((doc, ordinal))
            if len(matches) != 1:
                raise RuntimeError(f"Document lookup requires one exact match; found {len(matches)}")
            return self._metadata(*matches[0])
        return self._register(self._call(attach), mode)

    def open_file(self, source_path):
        """Open an existing CDR once, or attach the exact already-open document."""
        source = Path(source_path)
        if not source.is_absolute() or source.suffix.lower() != '.cdr' or not source.is_file():
            raise ValueError('Source must be an existing absolute .cdr file')
        target = os.path.normcase(os.path.abspath(str(source)))
        self._ensure_connected()
        conn = get_connection()

        def open_or_attach():
            matches = [(doc, ordinal) for ordinal, doc in enumerate(conn.app.Documents, 1)
                       if _full_path(doc) == target]
            if len(matches) > 1:
                raise RuntimeError('More than one open document has this exact path')
            if matches:
                return self._metadata(*matches[0]), False
            opened = conn.app.OpenDocument(str(source))
            try:
                if _full_path(opened) != target:
                    raise RuntimeError('Opened document path differs from the requested file')
                matches = [(doc, ordinal) for ordinal, doc in enumerate(conn.app.Documents, 1)
                           if _same_native(doc, opened)]
                if len(matches) != 1:
                    raise RuntimeError('Opened document identity could not be verified')
                return self._metadata(*matches[0]), True
            except Exception as exc:
                # A human could have edited the newly opened document while
                # its inspection was running. Never discard a dirty document.
                if not bool(_safe_attr(opened, 'Dirty', True)):
                    opened.Close()
                    raise
                raise RuntimeError(f'OPEN_DOCUMENT_LEFT_OPEN: newly opened document is dirty; inspect it before closing: {exc}') from exc

        metadata, opened_new = self._call(open_or_attach)
        return self._register(metadata, 'edit_file'), opened_new

    def create_new(self, width_mm, height_mm):
        self._ensure_connected()
        if not (0 < width_mm < float("inf") and 0 < height_mm < float("inf")):
            raise ValueError("Document dimensions must be positive finite millimetres")
        conn = get_connection()

        def create():
            doc = conn.app.CreateDocument()
            doc.Unit = cdr("cdrMillimeter")
            doc.ActivePage.SetSize(width_mm, height_mm)
            return self._metadata(doc, int(conn.app.Documents.Count))
        return self._register(self._call(create, idempotent=False), "create_new")

    def get(self, session_id):
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"Unknown or expired session: {session_id}")
        return session

    def detach(self, session_id):
        session = self.get(session_id)

        def release():
            self._documents.pop(session.identity_token, None)
            self._pages.pop(session.page_id, None)
        self._call(release, idempotent=False)
        with self._lock:
            self._sessions.pop(session_id, None)
            self._undo.pop(session_id, None)
            self._redo.pop(session_id, None)

    def close(self,session_id,*,expected_revision):
        """Close the exact clean native document and expire its bound sessions.

        Saving is explicit through the existing save tools; no discard path is
        exposed. A timeout requires document discovery before another action.
        """
        session=self.get(session_id)
        def close_native():
            if expected_revision!=session.revision:
                raise RuntimeError(f'Revision conflict: expected {expected_revision}, current {session.revision}')
            if session.recovery_required:raise RuntimeError('RECOVERY_REQUIRED: preserve and resolve this document before closing')
            doc=self._resolve_document(session)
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
                self._documents.pop(item.identity_token,None);self._pages.pop(item.page_id,None)
            result['closed']=True
            return result
        result=self._call(close_native,idempotent=False)
        with self._lock:
            for key in result['expired_sessions']:
                self._sessions.pop(key,None);self._undo.pop(key,None);self._redo.pop(key,None)
        return result

    def _resolve_document(self, session):
        conn = get_connection()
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
            doc = self._resolve_document(session)
            page = doc.Pages(page_index)
            doc.Activate()
            page.Activate()
            session.page_id = uuid.uuid4().hex
            self._pages[session.page_id] = page
            session.page_index = int(page.Index)
            session.fingerprint = _document_fingerprint(doc)
            return session.public()
        return self._call(bind, idempotent=False)

    def _transaction_page(self,session,doc,binding):
        """Rebind only within an owned page transaction or its verified history.

        Arbitrary external page replacement still fails _resolve_page. This
        ordinal is from this transaction's recorded, completely checked state.
        """
        page=doc.Pages.Item(binding['page_index'])
        token=binding['page_id'] or uuid.uuid4().hex
        self._pages[token]=page
        session.page_id=token
        session.page_index=int(page.Index)
        doc.Activate()
        page.Activate()

    def execute(self, session_id, action: Callable[[Any], Any], *, mutation=False,
                expected_revision: Optional[int] = None, label="AI edit",
                refresh_fingerprint=False, timeout=None, preflight=None,
                on_start=None, on_complete=None, on_error=None, with_before_snapshot=False,
                postflight=None,preflight_uses_snapshot=False,changes_pages=False):
        if postflight is not None and not with_before_snapshot:
            raise ValueError('Postflight requires complete before/after snapshots')
        if preflight_uses_snapshot and not with_before_snapshot:
            raise ValueError('Snapshot preflight requires a complete before snapshot')
        session = self.get(session_id)
        conn = get_connection()

        def execute():
            if mutation:
                if session.paused:
                    raise RuntimeError("PAUSED: resume this session before submitting another batch")
                if session.recovery_required:
                    raise RuntimeError("RECOVERY_REQUIRED: resolve the previous transaction before writing")
                if expected_revision is not None and expected_revision != session.revision:
                    raise RuntimeError(f"Revision conflict: expected {expected_revision}, current {session.revision}")
            doc = self._resolve_document(session)
            page = self._resolve_page(session, doc)
            before_binding={'page_id':session.page_id,'page_index':int(page.Index)}
            before_state = semantic_document(doc) if with_before_snapshot else None
            before = _state_fingerprint(before_state) if with_before_snapshot else _document_fingerprint(doc)
            if mutation and session.fingerprint and before != session.fingerprint:
                raise RuntimeError("Document changed outside this MCP session. Inspect it again before applying changes.")
            doc.Activate()
            page.Activate()
            if preflight is not None:
                if preflight_uses_snapshot:preflight(doc,before_state)
                else:preflight(doc)
            group_started = False
            group_closed = False
            postflight_started = False
            optimization = _safe_attr(conn.app, "Optimization", False)
            optimization_restore_attempted=False
            def restore_optimization():
                nonlocal optimization_restore_attempted
                if mutation and not optimization_restore_attempted:
                    optimization_restore_attempted=True
                    conn.app.Optimization=optimization
                    conn.app.Refresh()
            try:
                if mutation:
                    doc.BeginCommandGroup(label[:120])
                    group_started = True
                    conn.app.Optimization = True
                value = action(doc,before_state) if with_before_snapshot else action(doc)
                if group_started:
                    doc.EndCommandGroup()
                    group_started = False
                    group_closed = True
                if changes_pages:
                    surviving=any(_same_native(candidate,self._pages.get(session.page_id)) for candidate in doc.Pages)
                    self._transaction_page(session,doc,{'page_id':session.page_id if surviving else uuid.uuid4().hex,
                        'page_index':value['operations'][0]['bound_page_index']})
                # Refresh can materialize a bitmap's derived color table. The
                # committed fingerprint must describe the state the next tool
                # sees, after restoring the application's drawing mode.
                restore_optimization()
                if postflight is not None:
                    # Read after the native group closes, exactly once. Both the
                    # validator and final fingerprint use this complete state.
                    after_state = semantic_document(doc)
                    after = _state_fingerprint(after_state)
                    postflight_started = True
                    value = postflight(doc,before_state,after_state,value)
                else:
                    after = _document_fingerprint(doc)
                if mutation:
                    session.revision += 1
                    session.fingerprint = after
                    # CorelDRAW v21 records even an empty closed command group
                    # as a native undo step. Keep its unchanged boundary too;
                    # dropping it makes the next Undo target an older batch.
                    if group_closed:
                        batch={"before": before, "after": after, "label": label}
                        if changes_pages:
                            batch.update(before_binding=before_binding,after_binding={
                                'page_id':session.page_id,'page_index':session.page_index},
                                before_state=before_state,after_state=after_state)
                            page_action=value['operations'][0]
                            if page_action['op'] in {'page.move','page.reorder'}:
                                batch['page_replay_order']=list(page_action['page_order'])
                        if postflight is not None and any(s.get('native_type')==14 for state in (before_state,after_state)
                                for p in state.get('pages',[]) for s in p.get('shapes',[])):
                            batch.update(before_state=before_state,after_state=after_state)
                        self._undo[session_id].append(batch)
                        self._redo[session_id].clear()
                elif refresh_fingerprint:
                    session.fingerprint = after
                return {"result": value, "verification": {"before": before, "after": after,
                        "command_group_closed": group_closed}, "revision": session.revision,
                        "session": session.public()}
            except Exception as exc:
                if group_started:
                    try:
                        doc.EndCommandGroup()
                        group_closed = True
                    except Exception:
                        session.recovery_required = True
                    # EndCommandGroup creates one owned native step on v21,
                    # including when the action failed without changing content.
                    try:
                        restore_optimization()
                        if group_closed:
                            doc.Undo()
                            if changes_pages:self._transaction_page(session,doc,before_binding)
                            if _document_fingerprint(doc) != before:
                                session.recovery_required = True
                    except Exception:
                        session.recovery_required = True
                elif mutation and group_closed:
                    if postflight_started:
                        # Validation rejected a fully observed owned group. Undo
                        # including an empty step, then prove restoration.
                        try:
                            doc.Undo()
                            if changes_pages:self._transaction_page(session,doc,before_binding)
                            if _document_fingerprint(doc) != before:
                                session.recovery_required = True
                        except Exception:
                            session.recovery_required = True
                    else:
                        # Final readback failed before a complete state existed;
                        # do not guess whether the closed write can be restored.
                        session.recovery_required = True
                if mutation and group_closed:
                    # Creating a native command group replaces the native redo
                    # branch, even when its failed contents were rolled back.
                    self._redo[session_id].clear()
                if session.recovery_required:
                    raise RuntimeError(f"RECOVERY_REQUIRED after {exc}") from exc
                raise
            finally:
                restore_optimization()

        def tracked_execute():
            if on_start is not None:
                on_start()
            try:
                result = execute()
            except Exception as exc:
                if on_error is not None:
                    on_error(exc)
                raise
            if on_complete is not None:
                on_complete(result)
            return result

        return self._call(tracked_execute, timeout=timeout, idempotent=False)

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
            intent.update(native_issued=True,batch=batch,wanted=wanted)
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
                    optimization=_safe_attr(app,'Optimization',False)
                    group_started=False
                    try:
                        doc.BeginCommandGroup(('Redo '+batch['label'])[:120])
                        group_started=True
                        app.Optimization=True
                        original=list(doc.Pages)
                        for position,old_index in enumerate(order,1):
                            page=original[old_index-1]
                            if int(page.Index)!=position:page.MoveTo(position)
                        doc.EndCommandGroup()
                        group_started=False
                    finally:
                        if group_started:doc.EndCommandGroup()
                        app.Optimization=optimization
                        app.Refresh()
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
            source.pop()
            destination.append(intent['batch'])
            session.revision += 1
            return value
        try:
            return self.execute(session_id,undo,refresh_fingerprint=True,
                with_before_snapshot=True,postflight=verify)
        except Exception:
            if intent['native_issued']:session.recovery_required=True
            raise


session_manager = SessionManager()
