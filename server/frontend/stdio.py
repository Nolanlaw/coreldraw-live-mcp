"""One UTF-8 JSON-RPC message per line. Discovery never imports the native stack."""
import sys

from . import catalog
from .catalog import encode, text_result


def _error(number, code, message):
    return encode({"jsonrpc": "2.0", "id": number, "error": {"code": code, "message": message}}) + b"\n"


def _result(number, body):
    return b"".join((b'{"jsonrpc":"2.0","id":', encode(number), b',"result":', body, b"}\n"))


def _invalid(number):
    return _error(number, -32602, "Invalid params")


def _handle(line):
    try:
        request = catalog.decode(line)
    except (ValueError, RecursionError):
        return _error(None, -32700, "Parse error")
    if not isinstance(request, dict):
        return _error(None, -32600, "Invalid Request")
    if "id" not in request:
        return None
    number = request["id"]
    method = request.get("method")
    if (request.get("jsonrpc") != "2.0" or not isinstance(method, str)
            or type(number) not in (int, str)):
        return _error(None, -32600, "Invalid Request")
    params = request.get("params", {})
    if not isinstance(params, dict):
        return _invalid(number)

    if method == "initialize":
        version = params.get("protocolVersion", catalog.VERSIONS[0])
        if (not isinstance(version, str) or not isinstance(params.get("capabilities", {}), dict)
                or not isinstance(params.get("clientInfo", {}), dict)):
            return _invalid(number)
        result = {"protocolVersion": version if version in catalog.VERSIONS else catalog.VERSIONS[0],
                  "serverInfo": catalog.SERVER_INFO,
                  "capabilities": {"tools": {"listChanged": False},
                                   "resources": {"subscribe": False, "listChanged": False}}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        return _result(number, catalog.catalog_bytes())
    elif method == "resources/list":
        result = {"resources": catalog.resources()}
    elif method == "resources/templates/list":
        result = {"resourceTemplates": catalog.TEMPLATES}
    elif method == "resources/read":
        uri = params.get("uri")
        if not isinstance(uri, str):
            return _invalid(number)
        resource = catalog.resource(uri)
        if resource is None:
            return _error(number, -32002, "Resource not found")
        result = {"contents": [resource]}
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _invalid(number)
        if name == "corel_capabilities" and arguments.get("response_mode", "full") == "full":
            schema = arguments.get("include_operation_schema", False)
            if type(schema) is bool and arguments.keys() <= {"include_operation_schema", "response_mode"}:
                return _result(number, catalog.capability_reply(schema))
        if name not in catalog.tools():
            return _invalid(number)
        return _result(number, _call(name, arguments))
    else:
        return _error(number, -32601, "Method not found")
    return _result(number, encode(result))


def _image_result(value):
    if isinstance(value, list):
        blocks = [item.model_dump(mode="json", by_alias=True, exclude_none=True)
                  if hasattr(item, "model_dump") else item for item in value]
    else:
        if isinstance(value, bytes):
            import base64
            value = base64.b64encode(value).decode("ascii")
        blocks = [{"type": "image", "mimeType": "image/png", "data": value}]
    return {"content": blocks, "isError": False}


def _call(name, arguments):
    from .offline_dispatch import dispatch, failure

    try:
        mode = arguments.get("response_mode", "full")
        # Validate before invoking a handler. A bad projection must never cause a write.
        if mode not in catalog.MODES:
            return text_result(failure("Invalid response_mode", "INVALID_ARGUMENTS"))
        payload = dispatch(name, arguments)
        if name == "view_document" and isinstance(payload, (list, bytes, str)):
            return encode(_image_result(payload))
        if hasattr(payload, "model_dump"):
            payload = payload.model_dump(mode="json", by_alias=True)
        from .response_mode import project_response
        payload = project_response(payload, mode, tool_name=name)
        return text_result(payload)
    except Exception as exc:
        return text_result(failure(str(exc) or type(exc).__name__, "TOOL_EXECUTION_FAILED"))


def _frames(stream, limit):
    """Bound payload bytes excluding LF or CRLF. Drain a rejected frame once."""
    while line := stream.readline(limit + 2):
        if len(line.removesuffix(b"\n").removesuffix(b"\r")) <= limit:
            yield line
            continue
        while line and not line.endswith(b"\n"):
            line = stream.readline(65536)
        yield None


def run_stdio():
    output = sys.stdout.buffer
    try:
        for line in _frames(sys.stdin.buffer, catalog.line_limit()):
            try:
                reply = _handle(line) if line is not None else _error(None, -32600, "Request exceeds byte limit")
            except (UnicodeError, ValueError, RecursionError):
                reply = _error(None, -32600, "Invalid Request")
            except Exception as exc:
                reply = _error(None, -32603, str(exc))
            if reply is not None:
                output.write(reply)
                output.flush()
    except BrokenPipeError:
        pass
    finally:
        if "core.connection" in sys.modules:
            sys.modules["core.connection"].close_connection()
    return 0
