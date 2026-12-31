# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
if __name__ == "__main__":
    import os
    import sys

    _server_dir = os.path.dirname(os.path.abspath(__file__))
    if _server_dir not in sys.path:
        sys.path.insert(0, _server_dir)
    _env_file = os.path.join(os.path.dirname(_server_dir), ".env")
    if os.path.isfile(_env_file):
        from frontend import load_env
        load_env(_env_file)

    _transport = os.environ.get("MCP_TRANSPORT", "stdio")
    _args = sys.argv[1:]
    for _i, _arg in enumerate(_args):
        if _arg == "--transport":
            _transport = _args[_i + 1] if _i + 1 < len(_args) else None
        elif _arg.startswith("--transport="):
            _transport = _arg.partition("=")[2]
    if (_transport == "stdio"
            and os.environ.get("COREL_TOOL_PROFILE", "compact").lower() != "legacy"
            and os.environ.get("COREL_FAST_STDIO", "1").lower() not in {"0", "false", "off"}):
        from frontend.stdio import run_stdio
        raise SystemExit(run_stdio())

import argparse
import logging
import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from loguru import logger

load_dotenv(Path(__file__).parent.parent / ".env")

_MCP_TRANSPORT = os.environ.get("MCP_TRANSPORT", "stdio")
if __name__ == "__main__":
    # FastMCP reads settings at import time. Do not change an importing
    # application's environment or the HTTP transport's logging policy.
    early = argparse.ArgumentParser(add_help=False)
    early.add_argument("--transport", default=_MCP_TRANSPORT)
    if early.parse_known_args()[0].transport == "stdio":
        os.environ.update(FASTMCP_SHOW_SERVER_BANNER="false",
                          FASTMCP_CHECK_FOR_UPDATES="off", FASTMCP_LOG_LEVEL="CRITICAL")

from fastmcp import FastMCP
from core.connection import close_connection, init_connection


_MCP_HOST = os.environ.get("MCP_HOST", "127.0.0.1")
_MCP_PORT = int(os.environ.get("MCP_PORT", "8765"))

mcp = FastMCP("coreldraw-live")


def _register_tool(function):
    """Register a callable across supported FastMCP 2.x/3.x APIs."""
    # The decorator form is stable across FastMCP 2.x and 3.x and avoids the
    # version-dependent add_tool(Tool) vs add_tool(callable) signature.
    read_only = function.__name__ in {
        'corel_status', 'corel_capabilities', 'get_operation_status',
        'list_open_documents', 'get_execution_state',
        'inspect_document', 'inspect_objects', 'query_objects', 'view_document', 'preflight_document', 'plan_data_merge',
    }
    mcp.tool(annotations={'readOnlyHint':read_only,
        'destructiveHint':not read_only and function.__name__ not in {
            'open_existing_document', 'attach_active_document', 'attach_open_document'},
        'idempotentHint':True if read_only or function.__name__ in {'apply_operations', 'restore_checkpoint'} else False,
        'openWorldHint':False})(function)


def setup_logging(is_stdio: bool = False):
    logger.remove()
    if is_stdio:
        for name in ("fastmcp", "mcp", "rich"):
            channel = logging.getLogger(name)
            channel.handlers[:] = [logging.NullHandler()]
            channel.propagate = False
            channel.setLevel(logging.CRITICAL)
    log_dir = Path(os.environ.get("COREL_LOGS_DIR", str(Path(__file__).resolve().parents[1] / "logs")))
    log_dir.mkdir(parents=True, exist_ok=True)
    if not is_stdio:
        logger.add(
            sys.stderr,
            level="INFO",
            format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan> - <level>{message}</level>",
        )
    logger.add(
        log_dir / "server.log",
        rotation="10 MB",
        retention="7 days",
        level="DEBUG",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function} - {message}",
    )



def compact_tools():
    from tools import live
    from tools.data_merge_live import plan_data_merge,merge_csv_records
    from tools.geology import plan_geological_diagram

    # Compact is the production default: a small, session-safe tool surface is
    # more reliable across models.  Set COREL_TOOL_PROFILE=legacy to expose the
    # original 70+ low-level tools during migration.
    compact_tools = [
        live.corel_status,
        live.corel_capabilities,
        live.get_operation_status,
        live.set_execution_paused,
        live.get_execution_state,
        live.set_display_mode,
        live.restore_checkpoint,
        live.export_process_replay,
        live.list_open_documents,
        live.attach_active_document,
        live.attach_open_document,
        live.open_existing_document,
        live.create_new_document,
        live.inspect_document,
        live.inspect_objects,
        live.query_objects,
        live.preflight_document,
        live.analyze_reference_image,
        plan_geological_diagram,
        live.apply_operation_file,
        live.apply_operations,
        live.render_preview,
        live.view_document,
        live.undo_last_edit,
        live.redo_last_edit,
        live.save_current_document,
        live.save_document_as,
        live.save_document_copy,
        live.bind_document_page,
        live.export_document,
        live.detach_document,
        live.close_bound_document,
        plan_data_merge,
        merge_csv_records,
    ]
    return compact_tools


def _legacy_design_tools():
    from tools import smart_layout, composite, document

    return (
        smart_layout.create_smart_invoice,
        smart_layout.create_banner_design,
        smart_layout.create_business_card,
        smart_layout.create_flyer_design,
        smart_layout.recreate_design_from_image,
        smart_layout.plan_design_layout,
        smart_layout.apply_visual_styling,
        smart_layout.inspect_and_export_production,
        smart_layout.list_design_skills,
        smart_layout.reedit_active_document,
        composite.generate_sign_from_template,
        composite.batch_generate_signs,
        composite.quick_create_sign,
        document.open_template,
        document.create_document,
        document.save_document,
        document.close_document,
        document.add_page,
        document.set_page_size,
        document.get_document_info,
        document.list_all_text_shapes,
        document.add_guideline,
        document.switch_page,
        document.delete_page,
    )


def _legacy_drawing_tools():
    from tools import shapes, text, colors, smart_layout

    return (
        shapes.create_rectangle,
        shapes.create_ellipse,
        shapes.create_line,
        shapes.import_svg,
        shapes.import_image,
        shapes.set_shape_size,
        shapes.set_shape_position,
        shapes.boolean_operation,
        shapes.convert_to_curves,
        shapes.group_shapes,
        shapes.find_shape_by_name,
        shapes.align_shapes,
        shapes.distribute_shapes,
        shapes.set_z_order,
        shapes.delete_shape,
        shapes.rotate_shape,
        shapes.ungroup_shapes,
        shapes.scale_shape,
        shapes.select_shapes,
        shapes.powerclip,
        text.set_text_content,
        text.set_text_style,
        text.fit_text_to_frame,
        text.check_text_overflow,
        text.convert_text_to_curves,
        text.create_text_frame,
        text.set_text_alignment,
        text.set_text_font_and_size,
        colors.set_fill_cmyk,
        colors.set_fill_rgb,
        colors.set_fill_pantone,
        colors.set_outline,
        colors.set_no_fill,
        colors.set_no_outline,
        colors.check_rgb_colors,
        colors.set_fountain_fill,
        colors.set_transparency,
        colors.set_page_background_rgb,
        colors.set_page_background_cmyk,
        colors.clear_page_background,
        smart_layout.create_structured_table,
    )


def _legacy_production_tools():
    from tools import layers, export, preflight, templates, engineering, data_merge

    return (
        layers.create_layer,
        layers.get_layers,
        layers.assign_to_layer,
        layers.set_layer_visible,
        layers.lock_layer,
        export.export_pdf,
        export.export_dxf,
        export.export_ai,
        export.export_svg,
        export.export_png,
        export.export_jpeg,
        export.export_preview_png,
        export.batch_export,
        preflight.check_dimensions,
        preflight.check_text_overflow_all,
        preflight.check_missing_fonts,
        preflight.get_color_report,
        templates.list_templates,
        templates.get_template_info,
        templates.get_size_variant,
        engineering.populate_title_block,
        engineering.assemble_engineering_drawing,
        data_merge.read_excel_data,
        data_merge.merge_record,
        data_merge.batch_merge,
        data_merge.generate_barcode,
        data_merge.generate_qrcode,
    )


def register_tools():
    if hasattr(mcp, 'custom_route'):
        from core.workspace import register_workspace
        register_workspace(mcp)

    for tool in compact_tools():
        _register_tool(tool)

    if os.environ.get("COREL_TOOL_PROFILE", "compact").lower() == "legacy":
        for group in (_legacy_design_tools, _legacy_drawing_tools, _legacy_production_tools):
            for tool in group():
                _register_tool(tool)


def _should_connect_on_startup(transport: str) -> bool:
    """Defer COM attachment on stdio by default so idle clients never contend for the writer mutex."""
    raw = os.environ.get("COREL_LAZY_CONNECT", "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return False
    if raw in {"0", "false", "no", "off"}:
        return True
    return transport != "stdio"


def main():
    parser = argparse.ArgumentParser(description="CorelDRAW Live MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default=_MCP_TRANSPORT,
        help="MCP Transport Protocol (stdio / streamable-http / sse)",
    )
    parser.add_argument("--host", default=_MCP_HOST, help="Host to bind for HTTP/SSE transport")
    parser.add_argument("--port", type=int, default=_MCP_PORT, help="Port to bind for HTTP/SSE transport")
    args = parser.parse_args()

    setup_logging(is_stdio=(args.transport == "stdio"))

    logger.info("Starting CorelDRAW Live MCP Server...")

    if _should_connect_on_startup(args.transport):
        if init_connection():
            logger.info("CorelDRAW connected")
        else:
            logger.warning("CorelDRAW is not connected; tools will retry attachment lazily")
    else:
        logger.info("CorelDRAW lazy-connect enabled for stdio transport; will attach on first tool call")

    register_tools()
    profile = os.environ.get("COREL_TOOL_PROFILE", "compact").lower()
    logger.info(f"Tools registered (profile={profile})")

    transport = args.transport
    if transport != "stdio":
        logger.info(f"Network transport {transport} listening at http://{args.host}:{args.port}/mcp")

    try:
        if transport != "stdio":
            mcp.run(transport=transport, host=args.host, port=args.port)
        else:
            mcp.run(transport="stdio", show_banner=False, log_level="CRITICAL")
    finally:
        close_connection()
        logger.info("MCP server stopped")


if __name__ == "__main__":
    main()
