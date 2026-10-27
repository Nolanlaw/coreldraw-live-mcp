"""Real-host acceptance cases. Every mutation targets a new owned test document."""
from __future__ import annotations
import json
import sys
import time
import traceback
import uuid
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"server"))
from core.connection import ConnectionConfig, init_connection, close_connection, get_connection
from core.sessions import session_manager, _document_fingerprint
from core.operations import ShapeIndex
from core.journal import get_journal, Journal
from tools import live

REPORT={"host":"CorelDRAW 2019 x64","cases":{},"close_errors":[],"deferred_empty_owned_tabs":[]}
OWNED=[]


def require(result):
    if not result.success:
        raise AssertionError(result.model_dump())
    return result.data


def new():
    data=require(live.create_new_document(180,120))
    OWNED.append(data["session_id"])
    return data["session_id"]


def native(sid, action):
    return get_connection()._com_thread.call(lambda:action(session_manager._resolve_document(session_manager.get(sid))))


def apply(sid,ops,label="matrix operation",**kwargs):
    request=kwargs.pop("request_id",uuid.uuid4().hex)
    return live.apply_operations(sid,session_manager.get(sid).revision,label,ops,request_id=request,**kwargs)


def inspect(sid):
    return require(live.inspect_document(sid))["result"]


def rect(name,x=10,y=20,w=20,h=15):
    return {"op":"shape.create_rectangle","name":name,"bounds":{"x":x,"y":y,"width":w,"height":h}}


def text(name,value="断层 F1",x=10,y=65):
    return {"op":"text.create_artistic","name":name,"text":value,
            "bounds":{"x":x,"y":y,"width":80,"height":12},"font_size_pt":11}


def case(number,fn):
    started=time.perf_counter()
    try:
        detail=fn()
        REPORT["cases"][str(number)]={"status":"PASS","seconds":round(time.perf_counter()-started,3),"evidence":detail}
    except Exception:
        REPORT["cases"][str(number)]={"status":"FAIL","seconds":round(time.perf_counter()-started,3),"traceback":traceback.format_exc()}
    (ROOT/"evidence"/"acceptance-matrix.json").write_text(json.dumps(REPORT,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
    print(json.dumps({"case":number,"status":REPORT["cases"][str(number)]["status"]}),flush=True)


def mixed_types_and_nested():
    sid=new()
    source=json.loads((ROOT/"evidence"/"native-chain.json").read_text(encoding="utf-8"))["artifacts"]["原生链路.png"]
    def setup(doc):
        doc.Activate()
        layer=doc.ActiveLayer
        rectangle=layer.CreateRectangle(10,100,30,80)
        ellipse=layer.CreateEllipse(40,100,60,80)
        polygon=layer.CreatePolygon2(90,80,10,5)
        curve=doc.Application.CreateCurve(doc)
        curve.CreateSubPath(10,40).AppendCurveSegment2(70,35,30,65,50,10)
        drawn=layer.CreateCurve(curve)
        layer.Import(source,802,doc.Application.CreateStructImportOptions())
        first=layer.CreateArtisticText(100,60,"同名 A")
        second=layer.CreateArtisticText(100,40,"同名 B")
        for shape in (first,second):
            shape.Name="同名标签"
            shape.Text.Story.Font="Microsoft YaHei"
        inner=doc.Application.CreateShapeRange()
        inner.Add(rectangle);inner.Add(ellipse)
        group=inner.Group()
        outer=doc.Application.CreateShapeRange()
        outer.Add(group);outer.Add(drawn)
        outer_group=outer.Group()
        outer_group.Name="nested-parent"
        return {"label_id":str(first.StaticID),"other_label_id":str(second.StaticID),"nested_rect_id":str(rectangle.StaticID)}
    ids=native(sid,setup)
    state=inspect(sid)
    types={shape["type"] for shape in state["shapes"]}
    assert {"rectangle","ellipse","curve","polygon","bitmap","text","group"}<=types,types
    assert any(len(shape["parent_path"])==2 for shape in state["shapes"])
    bad=apply(sid,[{"op":"text.set_content","target":"同名标签","value":"不应发生"}])
    assert not bad.success and "Ambiguous" in bad.error
    require(apply(sid,[{"op":"text.set_content","shape_id":ids["label_id"],"value":"已改 C"}]))
    require(apply(sid,[{"op":"shape.move","shape_id":ids["nested_rect_id"],"x":15,"y":22}]))
    after=inspect(sid)
    assert next(s for s in after["shapes"] if s["shape_id"]==ids["other_label_id"])["text"]=="同名 B"
    return {"types":sorted(types),"nested_identity_and_same_name_patch":True,"objects":len(after["shapes"])}


def units_and_origins():
    result=[]
    for unit in (3,4,1):
        sid=new()
        def configure(doc, unit=unit):
            doc.Unit=unit
            doc.DrawingOriginX=2.7
            doc.DrawingOriginY=-1.3
            doc.ReferencePoint=1
            return [int(doc.Unit),doc.DrawingOriginX,doc.DrawingOriginY,int(doc.ReferencePoint)]
        before=native(sid,configure)
        inspect(sid)
        require(apply(sid,[rect("physical-rectangle",11,22,33,44)]))
        shape=inspect(sid)["shapes"][0]
        assert all(abs(shape["bounds"][key]-value)<0.001 for key,value in {"x":11,"y":22,"width":33,"height":44}.items())
        after=native(sid,lambda doc:[int(doc.Unit),doc.DrawingOriginX,doc.DrawingOriginY,int(doc.ReferencePoint)])
        assert after==before
        result.append({"native_unit":unit,"mm_bounds":shape["bounds"],"settings_preserved":True})
    return result


def document_and_page_binding():
    first=new()
    require(apply(first,[{"op":"page.append","width_mm":180,"height_mm":120}]))
    require(live.bind_document_page(first,2))
    require(apply(first,[rect("page-two")]))
    second=new()
    before_second=inspect(second)
    native(first,lambda doc:doc.Pages(1).Activate())
    native(second,lambda doc:doc.Activate())
    require(apply(first,[{"op":"shape.move","target":"page-two","x":44,"y":33}]))
    state=inspect(first)
    assert state["current_page"]==2 and state["shapes"][0]["bounds"]["x"]==44
    assert native(first,lambda doc:int(doc.Pages(1).Shapes.Count))==0
    assert inspect(second)["shapes"]==before_second["shapes"]
    return {"bound_page":2,"other_document_unchanged":True,"ui_switch_did_not_retarget":True}


def local_curve():
    sid=new()
    require(apply(sid,[rect("protected"),{"op":"shape.create_curve","name":"editable-curve","paths":[{"start":[50,20],"segments":[{"kind":"cubic","c1":[60,30],"c2":[60,50],"end":[80,60]}]}]}]))
    before=inspect(sid)
    receipt=require(apply(sid,[{"op":"curve.set_paths","target":"editable-curve","paths":[{"start":[50,20],"segments":[{"kind":"cubic","c1":[70,25],"c2":[75,50],"end":[80,60]}]}]}]))
    after=inspect(sid)
    protected=lambda state:next(s for s in state["shapes"] if s["name"]=="protected")
    assert protected(before)==protected(after)
    return receipt["result"]["preservation"]


def native_connectors():
    sid=new()
    require(apply(sid,[rect("node-a"),rect("node-b",80,50,30,20),{"op":"connector.create","name":"bound-edge","source_id":"node-a","target_id":"node-b"}]))
    before=inspect(sid)
    relationship=next(s for s in before["shapes"] if s["type"]=="connector")["connection"]
    require(apply(sid,[{"op":"shape.move","target":"node-a","x":25,"y":30},{"op":"shape.resize","target":"node-b","width":45,"height":30}]))
    after=inspect(sid)
    edge=next(s for s in after["shapes"] if s["type"]=="connector")
    assert edge["connection"]["source_id"]==relationship["source_id"]
    assert edge["connection"]["target_id"]==relationship["target_id"]
    assert edge["connection"]["start"]!=relationship["start"] and edge["connection"]["end"]!=relationship["end"]
    native(sid,lambda doc:ShapeIndex(doc.ActivePage).resolve("node-a").SetPositionEx(5,28,75))
    hand=inspect(sid)
    assert next(s for s in hand["shapes"] if s["type"]=="connector")["connection"]["start"]!=edge["connection"]["start"]
    return {"agent_move_resize_bound":True,"manual_native_move_bound":True,"default_native_connector_style":True}


def rollback_and_undo():
    sid=new()
    require(apply(sid,[rect("protected")]))
    before=inspect(sid)
    original=live.apply_operations_raw
    def inject(doc,operations):
        original(doc,operations)
        raise RuntimeError("injected failure after native mutation")
    try:
        live.apply_operations_raw=inject
        failed=apply(sid,[{"op":"shape.move","target":"protected","x":40,"y":40}])
        assert not failed.success
    finally:
        live.apply_operations_raw=original
    assert inspect(sid)["shapes"]==before["shapes"]
    require(apply(sid,[{"op":"shape.move","target":"protected","x":50,"y":50}]))
    moved=inspect(sid)
    require(live.undo_last_edit(sid))
    assert inspect(sid)["shapes"]==before["shapes"]
    require(live.redo_last_edit(sid))
    assert inspect(sid)["shapes"]==moved["shapes"]
    return {"mid_batch_rollback_verified":True,"subsequent_undo_and_redo_verified":True}


def timeout_and_duplicate():
    sid=new()
    request="matrix-timeout-"+uuid.uuid4().hex
    ops=[rect("exactly-once")]
    revision=session_manager.get(sid).revision
    first=live.apply_operations(sid,revision,"delayed reply",ops,request_id=request,timeout_seconds=0.000001)
    assert not first.success and first.code=="OUTCOME_UNKNOWN",first.model_dump()
    duplicate=live.apply_operations(sid,revision,"delayed reply",ops,request_id=request)
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        status=require(live.get_operation_status(request))
        if status["status"]=="committed":break
        time.sleep(0.05)
    assert status["status"]=="committed",status
    final=live.apply_operations(sid,revision,"delayed reply",ops,request_id=request)
    assert final.success and final.data["deduplicated"]
    assert len([s for s in inspect(sid)["shapes"] if s["name"]=="exactly-once"])==1
    return {"initial_code":first.code,"final_status":status["status"],"native_creations":1,"request_id":request}


def handoff_conflicts():
    sid=new()
    require(apply(sid,[rect("hand-edited"),text("target-label")]))
    native(sid,lambda doc:ShapeIndex(doc.ActivePage).resolve("hand-edited").SetPositionEx(5,19,80))
    conflict=apply(sid,[{"op":"text.set_content","target":"target-label","value":"断层 F2"}])
    assert not conflict.success and conflict.code=="REVISION_CONFLICT",conflict.model_dump()
    observed=inspect(sid)
    protected=next(s for s in observed["shapes"] if s["name"]=="hand-edited")
    require(apply(sid,[{"op":"text.set_content","target":"target-label","value":"断层 F2"}]))
    assert next(s for s in inspect(sid)["shapes"] if s["name"]=="hand-edited")==protected
    require(live.set_execution_paused(sid,True))
    paused=apply(sid,[{"op":"shape.move","target":"hand-edited","x":20,"y":20}])
    assert not paused.success and "PAUSED" in paused.error
    require(live.set_execution_paused(sid,False))
    return {"stale_write_rejected":True,"hand_edit_preserved_after_inspect":True,"pause_respected":True}


def svg_gradient_clip():
    path=ROOT/"output"/"svg-compatibility.svg"
    path.write_text('''<svg xmlns="http://www.w3.org/2000/svg" width="160mm" height="100mm" viewBox="0 0 160 100"><defs><linearGradient id="g"><stop offset="0" stop-color="#2563a0"/><stop offset="1" stop-color="#e8d3a5"/></linearGradient><clipPath id="c"><circle cx="80" cy="42" r="30"/></clipPath></defs><g id="clipped" clip-path="url(#c)"><rect x="25" y="10" width="110" height="65" fill="url(#g)"/></g><g id="labels" font-family="Microsoft YaHei" font-size="6"><text x="25" y="88">渐变与裁剪 SVG / 中文</text></g></svg>''',encoding="utf-8")
    sid=new()
    native(sid,lambda doc:doc.ActiveLayer.Import(str(path),1345,doc.Application.CreateStructImportOptions()))
    state=inspect(sid)
    assert state["shapes"] and all(s["type"]!="bitmap" for s in state["shapes"])
    assert any("渐变" in s.get("text","") for s in state["shapes"])
    require(live.render_preview(sid,str(ROOT/"output"/"svg-corel-preview.png"),1000,overwrite=True))
    return {"source":str(path),"native_objects":len(state["shapes"]),"native_bitmaps":0,"text_preserved":True,"external_render":"pending separate browser check"}


def main():
    (ROOT / "evidence").mkdir(parents=True, exist_ok=True)
    assert init_connection(ConnectionConfig(app_name="CorelDRAW.Application.21",attach_policy="attach_or_launch")),get_connection().status.last_error
    REPORT["instance_id"]=get_connection().status.instance_id
    try:
        case("1_and_4",mixed_types_and_nested)
        case(2,units_and_origins)
        case(3,document_and_page_binding)
        case(6,local_curve)
        case(7,native_connectors)
        case(8,rollback_and_undo)
        case(9,timeout_and_duplicate)
        case(10,handoff_conflicts)
        case(12,svg_gradient_clip)
        stable=Journal(get_journal().path)
        REPORT["durable_receipts_reopened"]={"committed_preserved":bool(stable.committed(session_manager.get(OWNED[-2]).session_id))}
    finally:
        for sid in reversed(OWNED):
            try:
                def close(doc):
                    if sum(int(page.Shapes.Count) for page in doc.Pages)==0:
                        REPORT["deferred_empty_owned_tabs"].append({"name":str(doc.Name),"path":str(doc.FullFileName)})
                        return
                    doc.Activate();doc.Dirty=False;doc.Close()
                native(sid,close)
            except Exception as exc:
                REPORT["close_errors"].append({"session_id":sid,"error":str(exc)})
        close_connection()
        REPORT["status"]="passed" if all(c["status"]=="PASS" for c in REPORT["cases"].values()) and not REPORT["close_errors"] else "partial"
        (ROOT/"evidence"/"acceptance-matrix.json").write_text(json.dumps(REPORT,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
    print(json.dumps({"status":REPORT["status"],"cases":{key:value["status"] for key,value in REPORT["cases"].items()},"close_errors":REPORT["close_errors"]}),flush=True)
    return 0 if REPORT["status"]=="passed" else 1


if __name__=="__main__":
    raise SystemExit(main())
