"""Direct handlers for compact stdio. Keep capability and receipt reads independent of COM."""
import json
import math
import os

from . import catalog

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_native_handlers = {}


def _ok(message, **data):
    return dict(success=True, message=message, data=data, error=None, code=None,
                retryable=False, warnings=[], details=None)


def failure(error, code, details=None):
    return dict(success=False, message=None, data=None, error=error, code=code,
                retryable=False, warnings=[], details=details)


def corel_capabilities(include_operation_schema=False):
    if include_operation_schema:
        return catalog.docs()["capabilities"]["structuredContent"]
    return catalog.manifest()


def get_operation_status(request_id):
    import sqlite3
    from contextlib import closing
    from pathlib import Path

    path = Path(os.environ.get("COREL_JOURNAL", os.path.join(_ROOT, "output", "events.sqlite3")))
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT status, updated, result FROM requests WHERE id=?", (request_id,)).fetchone()
    if row is None:
        raise KeyError(f"Unknown request_id: {request_id}")
    return _ok("Request receipt", request_id=request_id, status=row[0], updated=row[1],
               result=json.loads(row[2]) if row[2] else None)


def _native(name, arguments):
    if name not in _native_handlers:
        from pydantic import validate_call
        if name == "merge_csv_records":
            from tools import data_merge_live as module
        else:
            from tools import live as module
        # Preserve schema validation when bypassing FastMCP, including typed
        # operation unions, bounds, ObjectQuery and PDF options.
        _native_handlers[name] = validate_call(getattr(module, name))
    return _native_handlers[name](**arguments)


def _source(value, suffix=None):
    from pathlib import Path

    path = Path(value).expanduser()
    if not path.is_absolute() or not path.is_file() or (suffix and path.suffix.lower() != suffix):
        raise ValueError(f"Expected an existing absolute {suffix or 'image'} file")
    return path


def _destination(value, source, overwrite):
    from pathlib import Path

    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("destination_path must be absolute")
    path = path.resolve()
    if path.suffix.lower() != ".json":
        raise ValueError("destination_path must end with .json")
    output_root = os.environ.get("COREL_OUTPUT_ROOT", "").strip()
    if output_root and not path.is_relative_to(Path(output_root).expanduser().resolve()):
        raise PermissionError(f"Destination is outside COREL_OUTPUT_ROOT: {output_root}")
    if path == source.resolve() or (path.exists() and path.samefile(source)):
        raise ValueError("Output must not overwrite the source")
    if path.exists() and not overwrite:
        raise FileExistsError(f"Destination already exists: {path}")
    return path


def _publish(files, overwrite, written, prefix):
    """Stage all files beside their targets before publishing any of them."""
    from pathlib import Path
    from tempfile import NamedTemporaryFile

    staging = {}
    try:
        for path, body in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, prefix=prefix, delete=False) as stream:
                staging[path] = Path(stream.name)
                stream.write(body)
        if not overwrite and any(path.exists() for path in staging):
            raise FileExistsError("Output was created concurrently")
        for path, _ in files:
            temporary = staging[path]
            if overwrite:
                os.replace(temporary, path)
            elif os.name == "nt":
                os.rename(temporary, path)  # exclusive on Windows
            else:
                os.link(temporary, path)
                temporary.unlink()
            del staging[path]
            written.append(str(path))
    finally:
        for temporary in staging.values():
            temporary.unlink(missing_ok=True)


def plan_geological_diagram(source_path, destination_path, overwrite=False):
    import hashlib

    source = _source(source_path, ".json")
    target = _destination(destination_path, source, overwrite)
    metadata = _destination(target.with_name(target.stem + ".metadata.json"), source, overwrite)
    if target == metadata:
        raise ValueError("Operations and metadata must have distinct paths")
    raw = source.read_bytes()
    data = json.loads(raw.decode("utf-8-sig"))
    from tools.geology import build_plan
    from core.geology.plan_builder import DEFAULT_BATCH_SIZE

    plan = build_plan(data)
    operations = plan.flatten_operations()
    body = json.dumps(operations, ensure_ascii=False, indent=2, allow_nan=False).encode()
    ranges = []
    offset = 0
    for batch in plan.batches:
        ranges.append({"offset": offset, "count": len(batch)})
        offset += len(batch)
    fields = dict(operations_sha256=hashlib.sha256(body).hexdigest(), kind=data["kind"],
                  operation_count=len(operations), batch_size=DEFAULT_BATCH_SIZE, batch_ranges=ranges,
                  description=plan.description, analysis=plan.metadata)
    document = dict(input_path=str(source.resolve()), input_sha256=hashlib.sha256(raw).hexdigest(), **fields)
    meta = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False).encode()
    written = []
    try:
        _publish([(target, body), (metadata, meta)], overwrite, written, ".geology-")
    except OSError as exc:
        return failure(str(exc), "GEOLOGY_PLAN_FAILED", {"written_paths": written} if written else None)
    fields.pop("description")
    return _ok("Geological operation plan prepared", operations_path=str(target), metadata_path=str(metadata), **fields)


def plan_data_merge(template_path, data_path, field_map, filename_column, preview_records=3, encoding="utf-8"):
    import hashlib

    if not 0 <= preview_records <= 50:
        raise ValueError("preview_records must be 0..50")
    template = _source(template_path).resolve()
    data = _source(data_path).resolve()
    if template.suffix.lower() != ".cdr" or data.suffix.lower() != ".csv":
        raise ValueError("A saved .cdr template and .csv source are required")
    from core import data_merge

    if hasattr(data_merge, "plan_csv_merge_streaming"):
        plan = data_merge.plan_csv_merge_streaming(data, field_map, filename_column,
                                                   preview_records=preview_records, encoding=encoding)
    else:
        plan = data_merge.plan_csv_merge(data.read_bytes(), field_map, filename_column, encoding=encoding)
    with template.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    count = plan.get("record_count", len(plan["records"]))
    hashes = {key: value for key, value in plan.items() if key.endswith("_sha256")}
    return _ok("CSV merge planned; native targets are preflighted on an isolated copy when executed",
               template_path=str(template), data_path=str(data), template_sha256=digest,
               data_sha256=plan["source_sha256"], encoding=encoding, record_count=count, columns=plan["columns"],
               records=plan["records"][:preview_records], records_omitted=max(0, count - preview_records), **hashes)


def analyze_reference_image(source_path, destination_path, overwrite=False, **options):
    import hashlib

    source = _source(source_path)
    target = _destination(destination_path, source, overwrite)
    from core.image_reconstruction import analyze_image

    # The public tool has different OCR, palette and region defaults than the library.
    schema = catalog.tools()["analyze_reference_image"]["inputSchema"]["properties"]
    defaults = {k: v["default"] for k, v in schema.items() if "default" in v and k not in ("response_mode", "overwrite")}
    result = analyze_image(source, **{**defaults, **options})
    body = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
    _publish([(target, body)], overwrite, [], ".analysis-")
    fields = {key: result[key] for key in ("source", "coordinates", "palette", "returned_regions_count",
                                           "is_truncated", "region_count_complete", "limitations")}
    return _ok("Image analysis saved; source review precedes final reconstruction",
               analysis_path=str(target), analysis_sha256=hashlib.sha256(body).hexdigest(),
               ocr=result.get("ocr") or {}, **fields)


_OFFLINE = {
    "corel_capabilities": (corel_capabilities, "CAPABILITIES_FAILED"),
    "get_operation_status": (get_operation_status, "COREL_OPERATION_FAILED"),
    "plan_geological_diagram": (plan_geological_diagram, "GEOLOGY_PLAN_FAILED"),
    "plan_data_merge": (plan_data_merge, "DATA_MERGE_PLAN_FAILED"),
    "analyze_reference_image": (analyze_reference_image, "IMAGE_ANALYSIS_FAILED"),
}

_TYPES = {"string": (str,), "boolean": (bool,), "integer": (int,), "number": (float, int),
          "object": (dict,), "array": (list,), "null": (type(None),)}


def _literal(value, option):
    return type(value) is type(option) and value == option


def _matches(value, schema):
    if isinstance(schema, bool):
        return schema
    if "anyOf" in schema and not any(_matches(value, part) for part in schema["anyOf"]):
        return False
    if "oneOf" in schema and sum(_matches(value, part) for part in schema["oneOf"]) != 1:
        return False
    if "const" in schema and not _literal(value, schema["const"]):
        return False
    if "enum" in schema and not any(_literal(value, v) for v in schema["enum"]):
        return False
    kind = schema.get("type")
    if kind is not None and type(value) not in _TYPES[kind]:
        return False
    if type(value) is float and not math.isfinite(value):
        return False
    if kind == "array":
        items = schema.get("items", True)
        return (schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value))
                and all(_matches(v, items) for v in value))
    if kind == "object":
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        return (all(k in value for k in schema.get("required", ()))
                and all(type(k) is str and _matches(v, properties.get(k, extra)) for k, v in value.items()))
    return True


def dispatch(name, arguments):
    # Only names explicitly in the generated allowlist can reach getattr.
    tool = catalog.tools().get(name)
    if tool is None:
        raise ValueError("Unknown tool")
    schema = tool["inputSchema"]
    for key in schema.get("required", ()):
        if key not in arguments:
            return failure(f"Missing argument: {key}", "INVALID_ARGUMENTS")
    for key, value in arguments.items():
        prop = schema["properties"].get(key)
        if prop is None or not _matches(value, prop):
            return failure(f"Invalid argument: {key}", "INVALID_ARGUMENTS")
    kwargs = {k: v for k, v in arguments.items() if k != "response_mode"}
    if name not in _OFFLINE:
        return _native(name, kwargs)
    handler, code = _OFFLINE[name]
    try:
        return handler(**kwargs)
    except ImportError as exc:
        return failure(str(exc), "GEOLOGY_DEPENDENCY_MISSING" if name == "plan_geological_diagram" else code)
    except Exception as exc:
        return failure(str(exc) or type(exc).__name__, code)
