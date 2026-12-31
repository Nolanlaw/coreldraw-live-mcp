"""Verify the restored source and fresh environment through real MCP operations."""
import argparse
import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

TEXT_URI = "coreldraw://docs/operations/text.create_artistic"


def check_catalog(tools, operation):
    by_name = {tool["name"]: tool["inputSchema"] for tool in tools}
    if len(tools) != 34 or len(by_name) != 34:
        raise ValueError("Expected 34 distinct compact tools")
    schema = by_name["apply_operations"]
    if "request_id" not in schema["required"]:
        raise ValueError("apply_operations must require request_id")
    ops = schema["properties"]["operations"]["items"]["properties"]["op"]["enum"]
    if len(ops) != 147 or len(set(ops)) != 147 or "text.create_artistic" not in ops:
        raise ValueError("Expected 147 distinct operation names")
    if "fallback_font_family" not in operation["properties"]:
        raise ValueError(f"Missing fallback_font_family in {TEXT_URI}")


def _offline_exchange(project):
    # The ZIP has no installed environment yet. -I -S excludes user and system
    # packages, PYTHONPATH and the caller's working directory from import lookup.
    script = project / "server" / "server.py"
    if not script.is_file() or not script.resolve().is_relative_to(project):
        raise ValueError("Expected server/server.py inside the restored project")
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "TMP", "TEMP")
           if key in os.environ}
    env.update(COREL_ATTACH_POLICY="existing_only", COREL_LAZY_CONNECT="1",
               COREL_TOOL_PROFILE="compact", COREL_FAST_STDIO="1", MCP_TRANSPORT="stdio",
               PYTHONDONTWRITEBYTECODE="1")
    requests = [
        (1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                           "clientInfo": {"name": "release-check", "version": "1"}}),
        (None, "notifications/initialized", {}),
        (2, "tools/list", {}),
        (3, "resources/list", {}),
        (4, "resources/read", {"uri": TEXT_URI}),
        (5, "tools/call", {"name": "corel_capabilities", "arguments": {}}),
    ]
    lines = []
    for rid, method, params in requests:
        request = dict(jsonrpc="2.0", method=method, params=params)
        if rid is not None:
            request["id"] = rid
        lines.append(json.dumps(request).encode() + b"\n")
    child = subprocess.run(
        [sys.executable, "-s", "-B", "-X", "utf8", "-I", "-S", str(script), "--transport", "stdio"],
        cwd=project, env=env, input=b"".join(lines), capture_output=True, timeout=30,
    )
    if child.returncode or child.stderr:
        raise RuntimeError(f"Isolated stdio exited {child.returncode}: {child.stderr.decode(errors='replace')}")
    replies = [json.loads(line) for line in child.stdout.splitlines()]
    if [r.get("id") for r in replies] != [1, 2, 3, 4, 5]:
        raise ValueError("Missing or unexpected discovery responses")
    for reply in replies:
        if reply.get("jsonrpc") != "2.0" or "error" in reply or "result" not in reply:
            raise ValueError(f"Invalid discovery response for id {reply['id']}")
    return [r["result"] for r in replies]


def verify_discovery(project):
    hello, listed, resources, docs, call = _offline_exchange(project)
    if hello["serverInfo"]["name"] != "coreldraw-live" or hello["protocolVersion"] != "2025-11-25":
        raise ValueError("Unexpected initialize result")
    tools = listed["tools"]
    entries = resources["resources"]
    uris = {"coreldraw://docs/tools/" + tool["name"] for tool in tools}
    if len(entries) != 34 or {r["uri"] for r in entries} != uris:
        raise ValueError("Expected one documentation resource per compact tool")
    resource, = docs["contents"]
    if resource["uri"] != TEXT_URI:
        raise ValueError("Wrong operation documentation returned")
    check_catalog(tools, json.loads(resource["text"]))
    payload = call["structuredContent"]
    if call["isError"] or not payload["success"] or json.loads(call["content"][0]["text"]) != payload:
        raise ValueError("Offline corel_capabilities failed")
    data = payload["data"]
    if data["tool_count"] != 34 or data["operation_count"] != 147:
        raise ValueError("Offline capabilities disagree with the catalog")
    return dict(status="passed", discovery_only=True, project=str(project), python=sys.version.split()[0],
                isolated_environment_verified=True, isolation="stdlib-only (-I -S)", stderr_bytes=0,
                tool_count=len(tools), operation_count=data["operation_count"], resource_count=len(entries),
                operation_resource=TEXT_URI, offline_capabilities=True)


def decode(result):
    assert not result.isError, result
    data = result.structuredContent
    if data and "success" not in data and isinstance(data.get("result"),dict):
        data = data["result"]
    if not data:
        data = json.loads(next(item.text for item in result.content if item.type=="text"))
    assert data["success"], data
    return data["data"]


async def verify(project, evidence, report):
    import fastmcp
    import mcp
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from pydantic import AnyUrl

    assert Path(sys.prefix).resolve() == (project / ".venv").resolve()
    assert Path(fastmcp.__file__).resolve().is_relative_to(project / ".venv")
    assert Path(mcp.__file__).resolve().is_relative_to(project / ".venv")
    report["isolated_environment_verified"] = True
    mother = project / "output" / "release-native-check.cdr"
    report["owned_document_path"] = str(mother)
    parameters = StdioServerParameters(command=sys.executable,
        args=["-s","-B","-X","utf8",str(project/"server"/"server.py"),"--transport","stdio"],cwd=str(project),
        env={"PYTHONIOENCODING":"utf-8","COREL_CORELDRAW_APP_NAME":"CorelDRAW.Application.21",
             "COREL_ATTACH_POLICY":"attach_or_launch","COREL_TOOL_PROFILE":"compact","COREL_FAST_STDIO":"1"})
    async with stdio_client(parameters) as (read,write):
        async with ClientSession(read,write) as client:
            await client.initialize()
            tools=(await client.list_tools()).tools
            docs = await client.read_resource(AnyUrl(TEXT_URI))
            check_catalog([{"name": tool.name, "inputSchema": tool.inputSchema} for tool in tools],
                          json.loads(docs.contents[0].text))
            status=decode(await client.call_tool("corel_status",{}))
            session=decode(await client.call_tool("create_new_document",{"width_mm":180,"height_mm":120}))
            report["owned_session_id"]=session["session_id"]
            sid=session["session_id"]
            edited=decode(await client.call_tool("apply_operations",{
                "session_id":sid,"expected_revision":0,"label":"restored source preview check",
                "request_id":"release-"+uuid.uuid4().hex,
                "operations":[
                    {"op":"shape.create_rectangle","name":"release-box","bounds":{"x":15,"y":15,"width":45,"height":25}},
                    {"op":"text.create_artistic","name":"release-label","text":"发布试用 α² H₂O",
                     "font_family":"Microsoft YaHei","fallback_font_family":"Segoe UI","font_size_pt":14,
                     "bounds":{"x":15,"y":60,"width":135,"height":15}}]}))
            assert len(edited["result"]["operations"])==2
            state=decode(await client.call_tool("inspect_document",{"session_id":sid}))["result"]
            assert len(state["shapes"])==2 and any("H₂O" in item.get("text","") for item in state["shapes"])
            # Selection is read from the bound document and never expands an empty
            # selection. The rectangle below is the only object intersecting this ROI.
            scoped=decode(await client.call_tool('inspect_objects',{'session_id':sid,
                'region_mm':{'x':16,'y':16,'width':10,'height':10}}))['result']
            assert len(scoped['shapes'])==1 and scoped['shapes'][0]['name']=='release-box'
            async def select(label=False):
                # A user selection is simulated in a separate synchronous STA.
                # Do not import COM into the asyncio/proactor MCP client process.
                argv=[sys.executable,'-s','-B','-X','utf8','-X','faulthandler',str(Path(__file__).resolve()),
                      '--selection-doc',session['document_name']]
                if label:
                    argv.append('--select-label')
                process=await asyncio.create_subprocess_exec(*argv,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                output,error=await process.communicate()
                assert process.returncode==0,(output+error).decode('utf-8',errors='replace')
            await select()
            empty=decode(await client.call_tool('inspect_objects',{'session_id':sid,'use_selection':True}))['result']
            assert not empty['shapes']
            await select(label=True)
            selected=decode(await client.call_tool('inspect_objects',{'session_id':sid,'use_selection':True}))['result']
            assert len(selected['shapes'])==1 and selected['shapes'][0]['name']=='release-label'
            report['native_selection_and_region_scope']=True
            preview=await client.call_tool("view_document",{"session_id":sid,"width_px":900})
            assert not preview.isError,preview
            images=[item for item in preview.content if item.type=="image"]
            assert len(images)==1 and images[0].mimeType=="image/png"
            image_data=base64.b64decode(images[0].data,validate=True)
            assert image_data.startswith(b"\x89PNG\r\n\x1a\n")
            metadata=json.loads(next(item.text for item in preview.content if item.type=="text"))["data"]
            assert metadata["verification"]["before"]==metadata["verification"]["after"]
            (evidence/"release-native-preview.png").write_bytes(image_data)
            saved=decode(await client.call_tool("save_document_as",{"session_id":sid,"destination_path":str(mother)}))
            checkpoint=decode(await client.call_tool("save_document_copy",{"session_id":sid,"destination_path":str(mother.with_name("release-native-checkpoint.cdr"))}))
            assert saved["result"]["sha256"]==checkpoint["result"]["sha256"]
            assert checkpoint["result"]["native_reopen_verified"] and checkpoint["result"]["association_preserved"]
            report.update(status="passed",python=sys.version.split()[0],tool_count=len(tools),
                instance_id=status["instance_id"],native_create_read_preview_save_reopen=True,
                png_bytes=len(image_data),image_sha256=hashlib.sha256(image_data).hexdigest(),
                native_save=saved["result"],native_checkpoint=checkpoint["result"])


def close_owned(report):
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        app=win32com.client.gencache.EnsureDispatch("CorelDRAW.Application.21")
        destination=Path(report["owned_document_path"]).resolve()
        matching=[doc for doc in app.Documents if str(doc.FullFileName) and Path(str(doc.FullFileName)).resolve()==destination]
        if report.get("status")=="passed":
            assert len(matching)==1 and not matching[0].Dirty
        for doc in matching:
            assert sum(int(page.Shapes.Count) for page in doc.Pages)==2
            doc.Activate();doc.Close()
        report["owned_saved_test_document_closed"]=len(matching)==1
    finally:
        pythoncom.CoUninitialize()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project",type=Path)
    parser.add_argument("--evidence",type=Path)
    parser.add_argument('--selection-doc')
    parser.add_argument('--select-label',action='store_true')
    parser.add_argument("--discovery-only", action="store_true",
                        help="Verify compact stdio using only the standard library, without CorelDRAW")
    args=parser.parse_args()
    if args.discovery_only:
        if args.selection_doc or args.select_label:
            parser.error("Selection requires the native workflow")
        project = (args.project or Path(__file__).resolve().parents[1]).resolve()
        report = verify_discovery(project)
        if args.evidence:
            args.evidence.mkdir(parents=True, exist_ok=True)
            (args.evidence / "release-discovery.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report))
        return
    if args.selection_doc:
        import pythoncom
        pythoncom.CoInitialize()
        try:
            import win32com.client
            app=win32com.client.gencache.EnsureDispatch('CorelDRAW.Application.21')
            owned=[doc for doc in app.Documents if str(doc.Name)==args.selection_doc and not str(doc.FullFileName)]
            assert len(owned)==1
            shapes=list(owned[0].Pages(1).Shapes)
            assert len(shapes)==2 and {str(shape.Name) for shape in shapes}=={'release-label','release-box'}
            owned[0].Activate()
            if args.select_label:
                next(shape for shape in shapes if str(shape.Name)=='release-label').CreateSelection()
            else:
                owned[0].ClearSelection()
            shapes.clear();owned.clear();app=None
        finally:
            pythoncom.CoUninitialize()
        print('Owned fixture selection prepared')
        return
    if not args.project or not args.evidence:
        parser.error('--project and --evidence are required for native MCP acceptance')
    report={"status":"running","project":str(args.project.resolve())}
    try:
        asyncio.run(verify(args.project.resolve(),args.evidence.resolve(),report))
    except Exception as exc:
        report.update(status="failed",error=str(exc))
        raise
    finally:
        if report.get("owned_document_path"):
            close_owned(report)
        (args.evidence/"release-runtime.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({key:report[key] for key in ("status","python","tool_count","native_create_read_preview_save_reopen","owned_saved_test_document_closed")}),flush=True)


if __name__=="__main__":
    main()
