"""Immutable stdio discovery payload and lazily loaded schema resources."""
import os
import zlib

GENERATED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "generated")
_BUNDLE_PATH = os.path.join(GENERATED, "docs_bundle.zlib")
TOOLS_URI = "coreldraw://docs/tools/"
OPS_URI = "coreldraw://docs/operations/"
JSON_MIME = "application/json"
MODES = ("summary", "diagnostic", "full")
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "coreldraw-live", "version": "0.6.0"}
TEMPLATES = [
    {"uriTemplate": TOOLS_URI + "{name}", "name": "Tool schema", "mimeType": JSON_MIME},
    {"uriTemplate": OPS_URI + "{op}", "name": "Operation schema", "mimeType": JSON_MIME},
]

_raw = _tools = _docs = _schema_reply = None


def line_limit():
    """Maximum UTF-8 request bytes before the line ending, default 16 MiB."""
    try:
        limit = int(os.environ.get("COREL_STDIO_MAX_LINE_BYTES", "0"))
    except ValueError:
        limit = 0
    return limit if 0 < limit <= 2**31 - 1 else 16 * 1024 * 1024


def _nonfinite(token):
    raise ValueError(token)


class _Decoder:
    strict = True
    object_hook = object_pairs_hook = None
    parse_int = int
    parse_float = float
    parse_constant = staticmethod(_nonfinite)


# CPython 3.12 ships the stdlib JSON scanner and encoder as built-ins. Use
# them directly to keep the Python regex parser off the handshake path.
try:
    from _json import encode_basestring, make_encoder, make_scanner

    _scan = make_scanner(_Decoder())
    make_encoder({}, None, encode_basestring, None, ":", ",", False, False, False)
except (ImportError, AttributeError, TypeError):
    import json

    def decode(raw):
        return json.loads(raw.decode("utf-8"), parse_constant=_nonfinite)

    def encode(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
else:
    def decode(raw):
        text = raw.strip(b" \t\r\n").decode("utf-8")
        try:
            value, end = _scan(text, 0)
        except StopIteration:
            raise ValueError("Expected JSON value") from None
        if end != len(text):
            raise ValueError("Trailing data")
        return value

    def encode(value):
        encoder = make_encoder({}, None, encode_basestring, None, ":", ",", False, False, False)
        return "".join(encoder(value, 0)).encode("utf-8")


def text_result(payload):
    # The text and structured representations must agree even for large snapshots.
    body = encode(payload)
    is_error = b"true" if payload.get("success") is False else b"false"
    return b"".join((b'{"content":[{"type":"text","text":', encode(body.decode("utf-8")),
                     b'}],"structuredContent":', body, b',"isError":', is_error, b"}"))


def manifest(schema=None):
    data = dict(protocol_version=VERSIONS[0], server_info=SERVER_INFO, tool_count=34, operation_count=147,
                response_modes=list(MODES), resources=[item["uriTemplate"] for item in TEMPLATES],
                operations_schema=schema,
                checkpoint="saved_clean_document_only; native 2019 SaveAsCopy is not association-safe",
                native_wait_budget={"maximum_seconds": 1800, "timeout_cancels_native_write": False})
    return dict(success=True, message="Local capabilities", data=data, error=None, code=None,
                retryable=False, warnings=[], details=None)


def catalog_bytes():
    global _raw
    if _raw is None:
        with open(os.path.join(GENERATED, "catalog.json"), "rb") as stream:
            _raw = stream.read()
    return _raw


def tools():
    global _tools
    if _tools is None:
        _tools = {tool["name"]: tool for tool in decode(catalog_bytes())["tools"]}
    return _tools


def docs():
    global _docs, _schema_reply
    if _docs is None:
        with open(_BUNDLE_PATH, "rb") as stream:
            raw = zlib.decompress(stream.read())
        _docs = decode(raw)
        _schema_reply = raw.split(b"\n", 2)[1]
    return _docs


def pack_docs(documents, schema):
    # Keep the entire bundle valid JSON. Put the large, invariant MCP result
    # on its own line so it can be served without parsing or re-encoding it.
    return b'{"capabilities":\n' + text_result(manifest(schema)) + b'\n,' + encode(documents)[1:]


def capability_reply(include_schema):
    global _schema_reply
    if not include_schema:
        return text_result(manifest())
    if _schema_reply is None:
        # Stop at the end of the pre-rendered line. Tool and operation
        # documentation is only needed if a client actually reads a resource.
        reader = zlib.decompressobj()
        parts = []
        with open(_BUNDLE_PATH, "rb") as stream:
            while chunk := stream.read(4096):
                data = reader.decompress(chunk)
                if not parts:
                    data = data.partition(b"\n")[2]
                part, end, _ = data.partition(b"\n")
                parts.append(part)
                if end:
                    _schema_reply = b"".join(parts)
                    break
            else:
                raise ValueError("Incomplete capability document")
    return _schema_reply


def resources():
    return [{"name": name, "uri": TOOLS_URI + name, "mimeType": JSON_MIME,
             "description": spec["description"]} for name, spec in tools().items()]


def resource(uri):
    for base, key in ((TOOLS_URI, "tools"), (OPS_URI, "operations")):
        if uri.startswith(base):
            spec = docs()[key].get(uri[len(base):])
            if spec is not None:
                return {"uri": uri, "mimeType": JSON_MIME, "text": encode(spec).decode("utf-8")}
    return None
