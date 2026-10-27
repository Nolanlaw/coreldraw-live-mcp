"""Build the selected schematic with native objects; no raster construction."""
from __future__ import annotations

import json
import sys
import traceback
import uuid
import argparse
import asyncio
import inspect
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from core.connection import ConnectionConfig, close_connection, get_connection, init_connection
from core.sessions import session_manager
from tools import live


class RemoteLive:
    """Use the existing official MCP transport while retaining the demo builder."""
    def __init__(self, url):
        self.url = url

    def __getattr__(self, name):
        original = getattr(live, name)

        def invoke(*args, **kwargs):
            arguments = dict(inspect.signature(original).bind(*args, **kwargs).arguments)

            async def request():
                from mcp import ClientSession
                from mcp.client.streamable_http import streamable_http_client
                from core.models import ToolResult
                async with streamable_http_client(self.url) as (read, write, _):
                    async with ClientSession(read, write) as client:
                        await client.initialize()
                        result = await client.call_tool(name, arguments)
                        value = result.structuredContent
                        if value and 'success' not in value and isinstance(value.get('result'), dict):
                            value = value['result']
                        if not value:
                            value = json.loads(next(item.text for item in result.content if item.type == 'text'))
                        return ToolResult.model_validate(value)
            return asyncio.run(request())
        return invoke


def require(result):
    if not result.success:
        raise RuntimeError(result.model_dump())
    return result.data


def cubic(start, first, second, end):
    return {"start": start, "c1": first, "c2": second, "end": end}


def reverse(curve):
    return cubic(curve["end"], curve["c2"], curve["c1"], curve["start"])


def segment(curve):
    return {"kind": "cubic", **{key: curve[key] for key in ("c1", "c2", "end")}}


def fault_at(y):
    t = (y - 50) / 82
    return [128 + 30*t + 12*t*t, y]


def fault_between(y0, y1):
    t0, t1 = (y0 - 50) / 82, (y1 - 50) / 82
    a, b = fault_at(y0), fault_at(y1)
    c1 = [a[0] + (30 + 24*t0)*(t1-t0)/3, a[1] + 82*(t1-t0)/3]
    c2 = [b[0] - (30 + 24*t1)*(t1-t0)/3, b[1] - 82*(t1-t0)/3]
    return cubic(a, c1, c2, b)


def curve_op(name, start, segments, layer, closed=False):
    return {"op": "shape.create_curve", "name": name, "layer": layer,
            "paths": [{"start": start, "segments": segments, "closed": closed}]}


def style(name, rgb, width=0):
    return [{"op": "fill.set_rgb", "target": name, "value": rgb},
            {"op": "outline.set", "target": name, "width_mm": width}]


def text(name, value, x, y, width=180, height=12, size=10, color=(32,40,49), layer="03 标签"):
    return [{"op": "text.create_artistic", "name": name, "layer": layer, "text": value,
             "bounds": {"x": x, "y": y, "width": width, "height": height},
             "font_family": "Microsoft YaHei", "font_size_pt": size},
            {"op": "fill.set_rgb", "target": name, "value": list(color)}]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shared-url')
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'output' / 'section-demo')
    parser.add_argument('--evidence', type=Path, default=ROOT / 'evidence' / 'section-demo.json')
    parser.add_argument('--resume-session', help='Resume this owned, unchanged first-batch session on the shared writer')
    args = parser.parse_args()
    api = RemoteLive(args.shared_url) if args.shared_url else live
    (ROOT / "evidence").mkdir(parents=True, exist_ok=True)
    out = args.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    report = {"status": "running", "schematic": True, "batches": [], "shared_boundaries": {}, "artifacts": {}}
    sid = None
    try:
        if not args.shared_url:
            assert init_connection(ConnectionConfig(app_name="CorelDRAW.Application.21", attach_policy="attach_or_launch")), get_connection().status.last_error
        if args.resume_session:
            session = require(api.get_execution_state(args.resume_session))['sessions'][0]
            assert session['file_path'] == os.path.normcase(str(out / 'working.cdr'))
            assert session['revision'] == 1
        else:
            session = require(api.create_new_document(240, 180))
        sid, revision = session['session_id'], session.get('revision', 0)
        report["session_id"] = sid
        require(api.set_display_mode(sid, 'strokes'))

        def batch(label, operations, preview_name):
            nonlocal revision
            if args.resume_session and label == '地层与共享边界':
                history = require(api.get_execution_state(sid))['history']
                row = next(item for item in history if item['status'] == 'committed' and item['label'] == label)
                receipt = require(api.get_operation_status(row['request_id']))['result']
                observed = require(api.inspect_document(sid))
                assert observed['verification']['after'] == receipt['verification']['after']
                report['batches'].append({'request_id': row['request_id'], 'label': label,
                                         'revision': revision, 'reused_unchanged_confirmation': True})
                print(json.dumps({'phase': label, 'resumed_verified': True}, ensure_ascii=False), flush=True)
                return receipt
            request = "section-" + uuid.uuid4().hex
            report['pending'] = {'request_id': request, 'label': label}
            args.evidence.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
            receipt = require(api.apply_operations(sid, revision, label, operations, request_id=request, timeout_seconds=300))
            revision = receipt["revision"]
            if revision == 1:
                require(api.save_document_as(sid,str(out/"working.cdr"),overwrite=True))
            else:
                require(api.save_current_document(sid))
            report["latest_checkpoint"] = require(api.save_document_copy(sid,str(out/('checkpoint-'+str(revision)+'.cdr')),overwrite=False))
            require(api.render_preview(sid, str(out / preview_name), 1440, overwrite=True, request_id=request, include_vector=True))
            report["batches"].append({"request_id": request, "label": label, "revision": revision,
                                      "preservation": receipt["result"]["preservation"]})
            report.pop('pending', None)
            args.evidence.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
            print(json.dumps({"phase": label, "revision": revision}, ensure_ascii=False), flush=True)
            return receipt

        left = [
            cubic([24,50],[60,47],[100,53],fault_at(50)),
            cubic([24,79],[60,74],[105,84],fault_at(78)),
            cubic([24,106],[60,102],[110,110],fault_at(104)),
            cubic([24,132],[70,132],[120,132],fault_at(132)),
        ]
        right = [
            cubic(fault_at(62),[160,60],[190,67],[214,62]),
            cubic(fault_at(90),[168,89],[192,98],[214,94]),
            cubic(fault_at(116),[180,114],[199,124],[214,120]),
            cubic(fault_at(132),[184,132],[201,132],[214,132]),
        ]
        report["shared_boundaries"] = {"left": left, "right": right, "fault": fault_between(50,132)}
        colors = [[197,211,181],[167,193,214],[232,211,165]]
        layers = ["01 地层", "02 轮廓与断层", "03 标签", "04 图例"]
        operations = [{"op": "layer.create", "name": name} for name in layers]
        left_y, right_y = [50,78,104,132], [62,90,116,132]
        for i in range(3):
            upper, lower = left[i], left[i+1]
            name = f"unit-{i}-left"
            operations.append(curve_op(name, upper["start"],
                [segment(upper), segment(fault_between(left_y[i],left_y[i+1])), segment(reverse(lower))], "01 地层", True))
            operations.extend(style(name, colors[i]))
            upper, lower = right[i], right[i+1]
            name = f"unit-{i}-right"
            operations.append(curve_op(name, upper["start"],
                [segment(upper), {"kind": "line", "end": lower["end"]}, segment(reverse(lower)),
                 segment(reverse(fault_between(right_y[i],right_y[i+1])))], "01 地层", True))
            operations.extend(style(name, colors[i]))
        for side, boundaries in (("left",left),("right",right)):
            for i, boundary in enumerate(boundaries):
                name = f"boundary-{side}-{i}"
                operations.append(curve_op(name,boundary["start"],[segment(boundary)],"02 轮廓与断层"))
                operations.extend([{"op":"fill.remove","target":name},{"op":"outline.set","target":name,"width_mm":0.23,"rgb":[55,65,71]}])
        for name, start, end in (("edge-left",[24,50],[24,132]),("edge-right",[214,62],[214,132])):
            operations.append(curve_op(name,start,[{"kind":"line","end":end}],"02 轮廓与断层"))
            operations.extend([{"op":"fill.remove","target":name},{"op":"outline.set","target":name,"width_mm":0.23,"rgb":[55,65,71]}])
        batch("地层与共享边界", operations, "step-1.png")

        operations = []
        operations.extend(text("title","断层与地层示意",24,13,size=21))
        operations.extend(text("subtitle","SCHEMATIC / 非实测地质数据",24,29,size=8.5,color=(79,91,102)))
        for i, (value, y) in enumerate((("上部地层 · Unit A",60),("中部地层 · Unit B",86),("下部地层 · Unit C",113))):
            operations.extend(text(f"unit-label-{i}",value,39,y,width=78,height=9,size=10))
        operations.extend(text("section-a","A",24,43,width=12,height=7,size=9))
        operations.extend(text("section-a-prime","A′",207,54,width=12,height=7,size=9))
        for i, value in enumerate(("上部地层 / Unit A","中部地层 / Unit B","下部地层 / Unit C")):
            x = 24 + i*64
            name = f"legend-swatch-{i}"
            operations.append({"op":"shape.create_rectangle","name":name,"layer":"04 图例",
                               "bounds":{"x":x,"y":147,"width":7,"height":4}})
            operations.extend(style(name,colors[i]))
            operations.extend(text(f"legend-text-{i}",value,x+10,146.8,width=51,height=7,size=8,layer="04 图例"))
        operations.extend(text("note","示意关系，非实测数据；标签、地层与断层曲线均可编辑",24,164,size=7.6,color=(79,91,102)))
        batch("原生中文标签与图例", operations, "step-2.png")

        fault = fault_between(50,132)
        operations = [curve_op("fault-curve",fault["start"],[segment(fault)],"02 轮廓与断层"),
                      {"op":"fill.remove","target":"fault-curve"},
                      {"op":"outline.set","target":"fault-curve","width_mm":0.65,"rgb":[170,57,43]}]
        operations.extend(text("fault-label","F1 断层",160,40,width=46,height=9,size=11,color=(170,57,43)))
        operations.extend([{"op":"connector.create","name":"fault-leader","layer":"02 轮廓与断层",
                            "source_id":"fault-label","source_port":"bottom_left","target_id":"fault-curve","target_port":"top_left"}])
        batch("断层曲线与绑定引线", operations, "step-3.png")
        state = require(api.inspect_document(sid))["result"]
        label = next(shape for shape in state["shapes"] if shape["name"] == "fault-label")
        batch("只将断层标签 F1 改为 F2", [{"op":"text.set_content","shape_id":label["shape_id"],"value":"F2 断层"}], "step-4.png")

        report["final_inspection"] = require(api.inspect_document(sid))["result"]
        report["save"] = require(api.save_document_as(sid,str(out/"断层与地层示意.cdr"),overwrite=True))
        report["checkpoint"] = require(api.save_document_copy(sid,str(out/"断层与地层示意-检查点.cdr"),overwrite=True))
        for fmt in ("svg","pdf"):
            report[fmt] = require(api.export_document(sid,fmt,str(out/("断层与地层示意."+fmt)),overwrite=True))
        report["replay"] = require(api.export_process_replay(sid,str(out/"绘制过程.html"),overwrite=True))
        report["artifacts"] = {name:str(out/name) for name in ("断层与地层示意.cdr","断层与地层示意-检查点.cdr","断层与地层示意.svg","断层与地层示意.pdf","绘制过程.html","step-4.png")}
        report["status"] = "passed"
    except Exception:
        report["status"] = "failed"
        report["traceback"] = traceback.format_exc()
    finally:
        path = args.evidence
        path.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
        if not args.shared_url:
            close_connection()
    print(json.dumps({"status":report["status"],"evidence":str(path),"error":report.get("traceback")},ensure_ascii=False),flush=True)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
