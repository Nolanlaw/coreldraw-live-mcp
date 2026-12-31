"""Provider schemas, compact tool registration and preview extraction."""

import logging
import base64
import inspect
import json
import os
import sys
from pathlib import Path
from typing import Callable, Optional, get_type_hints

try:
    from loguru import logger
except ImportError:
    logger = logging.getLogger("runner")
    logger.addHandler(logging.StreamHandler())
    logger.setLevel(logging.INFO)


_TOOL_REGISTRY: dict[str, Callable] = {}


def _build_tool_def_anthropic(func: Callable) -> dict:
    """Resolve postponed annotations and keep shared definitions at schema root."""
    from pydantic import create_model

    hints = get_type_hints(func, include_extras=True)
    fields = {}
    for name, param in inspect.signature(func).parameters.items():
        if name in ("self", "cls"):
            continue
        default = ... if param.default is inspect.Parameter.empty else param.default
        fields[name] = (hints.get(name, str), default)
    schema = create_model(func.__name__, **fields).model_json_schema()
    return {
        "name": func.__name__,
        "description": (func.__doc__ or func.__name__).strip().split("\n")[0],
        "input_schema": schema,
    }


def _build_tool_def_openai(func: Callable) -> dict:
    """OpenAI 兼容格式 tool definition"""
    anthropic_def = _build_tool_def_anthropic(func)
    return {
        "type": "function",
        "function": {
            "name": anthropic_def["name"],
            "description": anthropic_def["description"],
            "parameters": anthropic_def["input_schema"],
        },
    }


def _register_tools():
    if _TOOL_REGISTRY:
        return
    server_dir = str(Path(__file__).resolve().parent.parent)
    if server_dir not in sys.path:
        sys.path.insert(0, server_dir)
    # Both package launches and the standalone script share the MCP catalog.
    # Registration must stay lazy: discovery alone never attaches to Corel.
    import server
    if hasattr(server, "__path__"):
        from server.server import compact_tools
    else:
        from server import compact_tools
    _TOOL_REGISTRY.update((func.__name__, func) for func in compact_tools())
    logger.info(f"Agent 工具注册完成，共 {len(_TOOL_REGISTRY)} 个工具")


def _execute_tool(name: str, arguments: dict) -> dict:
    if name not in _TOOL_REGISTRY:
        return {"success": False, "error": f"未知工具: {name}"}
    try:
        result = _TOOL_REGISTRY[name](**arguments)
        if name == "view_document" and isinstance(result, list):
            metadata = next(block.text for block in result if block.type == "text")
            image = next(block.data for block in result
                         if block.type == "image" and block.mimeType == "image/png")
            return {**json.loads(metadata), "_preview_png": image}
        if hasattr(result, "model_dump"):
            return result.model_dump()
        return result if isinstance(result, dict) else {"result": str(result)}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _execute_with_preview(name, arguments):
    result = _execute_tool(name, arguments)
    if result.get("success"):
        if name == "view_document":
            return result, "", result.pop("_preview_png", None)
        if name in {"render_preview", "export_preview_png"}:
            data = result.get("data") or {}
            path = ((data.get("result") or {}).get("path") or data.get("path")
                    or arguments.get("destination_path") or arguments.get("path") or "")
            return result, path, _read_image_base64(path)
    return result, "", None


def _read_image_base64(path: str) -> Optional[str]:
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode()
    except Exception:
        return None
