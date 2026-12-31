# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Health, execution state and receipt reads independent of the edit pipeline."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from core.constants import SOURCE
from .common import (
    ToolResult, _data_root, _error, _validated_destination, get_connection, get_journal, operation_timeout,
    session_manager,
)


def corel_status() -> ToolResult:
    """Return CorelDRAW connection health and all currently open documents."""
    try:
        docs = session_manager.list_documents()
        connection = get_connection()
        return ToolResult.ok("CorelDRAW is connected", connected=True, documents=docs,
                             version=connection.status.version, instance_id=connection.status.instance_id,
                             constants=SOURCE)
    except Exception as exc:
        return _error(exc, "COREL_NOT_CONNECTED")


def get_operation_status(request_id: str) -> ToolResult:
    """Read a durable request receipt immediately, even while COM is still busy."""
    try:
        row = get_journal().get(request_id)
        return ToolResult.ok("Request receipt", request_id=request_id, status=row["status"],
                             updated=row["updated"], result=row["result"])
    except Exception as exc:
        return _error(exc)


def set_execution_paused(session_id: str, paused: bool) -> ToolResult:
    """Pause/resume subsequent batches. A currently executing native batch finishes first."""
    try:
        state = session_manager.set_paused(session_id, paused)
        return ToolResult.ok("Paused subsequent batches" if paused else "Resumed", **state)
    except Exception as exc:
        return _error(exc)


def get_execution_state(session_id: str | None = None, limit: int = 30) -> ToolResult:
    """Read session, progress, checkpoint and receipt metadata without waiting for COM.

    Session fingerprints describe the last confirmed read. Inspect/resume reads
    the actual document before another mutation. Only committed rows are replayable.
    """
    try:
        journal = get_journal()
        all_sessions = session_manager.list_sessions()
        sessions = all_sessions
        if session_id:
            session_manager.get(session_id)
            sessions = [item for item in sessions if item['session_id'] == session_id]
        history = []
        for row in journal.history(session_id, limit):
            payload = row.get('result') or {}
            history.append({'request_id': row['id'], 'status': row['status'],
                **({"corrupt": True} if row.get("corrupt") else {}),
                'sequence': row.get('sequence'), 'updated': row['updated'],
                'label': row['body'].get('label', row['body'].get('kind', '操作')),
                'operation_count': len(row['body'].get('operations', [])),
                'progress': payload.get('progress'), 'error': payload.get('error'),
                'preview': bool(payload.get('preview')),
                'replayable': not row.get("corrupt") and row['status'] == 'committed' and bool(payload.get('preview'))})
        return ToolResult.ok('Execution metadata', sessions=sessions, all_sessions=all_sessions,
            recorded_sessions=journal.recorded_sessions(), history=history,
            checkpoints=journal.checkpoints(session_id, session_manager.get(session_id).file_path) if session_id else [],
            native_state='last_confirmed_read', replay_only_committed=True)
    except Exception as exc:
        return _error(exc)


def set_display_mode(session_id: str, mode: Literal['quick', 'objects', 'strokes']) -> ToolResult:
    """Select presentation and future snapshot capture; drawing geometry is unchanged.

    Objects/strokes capture verified native SVG+PNG after each committed batch.
    Stroke presentation follows saved command/object order, never inferred pen motion.
    """
    try:
        if mode not in {'quick', 'objects', 'strokes'}:
            raise ValueError('Unknown display mode')
        session = session_manager.get(session_id)
        session.display_mode = mode
        return ToolResult.ok('Display mode selected', **session.public())
    except Exception as exc:
        return _error(exc)


def export_process_replay(session_id: str, destination_path: str | None = None, overwrite: bool = False) -> ToolResult:
    """Build an offline HTML replay from committed previews, without touching Corel."""
    try:
        from core.replay import build_replay
        if destination_path is None:
            import uuid
            root = _data_root()
            destination_path = str(root / 'process' / ('replay-' + uuid.uuid4().hex + '.html'))
        path = _validated_destination(destination_path, suffixes={".html"}, overwrite=overwrite)
        result = build_replay(get_journal().committed(session_id), path)
        return ToolResult.ok("Exported offline replay", **result)
    except Exception as exc:
        return _error(exc)


def corel_capabilities(include_operation_schema: bool = False) -> ToolResult:
    """Return the installed host, current evidence boundary and typed operation contract."""
    if include_operation_schema:
        from core.contracts import BATCH
    connection = get_connection()
    return ToolResult.ok("Local capabilities", version=connection.status.version,
        instance_id=connection.status.instance_id, constants=SOURCE,
        native_style_reader=getattr(connection,'native_style_reader_status',{'status':'unavailable'}),
        native_wait_budget={'default_seconds':operation_timeout(),'maximum_seconds':1800,
                            'recommended_client_seconds':1830,'environment':'COREL_OPERATION_TIMEOUT_SECONDS',
                            'timeout_cancels_native_write':False},
        operations_schema=BATCH.json_schema() if include_operation_schema else None,
        checkpoint="saved_clean_document_only; native 2019 SaveAsCopy is not association-safe",
        evidence_path=str(Path(__file__).resolve().parents[3] / "evidence"),
        live_features=["open_cdr_by_path", "bound_document_and_page", "typed_native_curves", "local_preservation",
                       "bitmap_import_and_native_trace", "move_top_level_objects_between_layers",
                       "character_format_checked_during_text_edit", "two_shape_boolean_preserving_inputs",
                       "request_deduplication", "durable_status", "batch_pause",
                       "multistop_fountain_fill", "uniform_transparency_and_blends",
                       "outline_dashes_caps_joins_arrows", "native_polygon_flip_skew",
                       "range_font_styles_and_native_format_runs", "native_duplicate_order_alignment",
                       "layer_visibility_editability_printability", "native_powerclip_add_extract",
                       "native_ungroup", "append_page_preserving_bound_origin",
                       "close_saved_bound_document", "pdf_options_readback_and_settings_restore",
                       "native_arc_pie_with_ellipse_frame_readback", "local_node_move_and_type_preservation",
                       "native_contour_creation_parameters_and_generated_geometry",
                       "native_mesh_complete_geometry_color_alpha_readback",
                       "native_mesh_creation_grid_nodes_and_boundary_editing",
                       "native_mesh_affine_placement_and_per_step_parameter_verification",
                       "native_calligraphic_creation_and_editing_with_native_relationship_readback",
                       "bound_all_page_preflight_and_precise_bitmap_density",
                       "all_page_nested_object_query_with_combined_filters_and_pagination",
                       "native_document_local_vector_styles_and_linked_rgb_color_styles",
                       "per_page_master_local_layer_stacking",
                       "native_page_master_layer_ownership_conversion",
                       "native_selected_paragraph_indents_percent_spacing_hyphenation_tab_stops",
                       "native_page_duplicate_delete_move_reorder",
                       "native_table_cell_margins_fill_alignment_and_distribution",
                       "geological_diagram_operation_planning",
                       "native_line_cubic_fillet_chamfer_with_multispan_and_closed_corner_verification"],
        page_lifecycle={'operations':['page.duplicate','page.delete','page.move','page.reorder'],
            'batch':'one page operation per apply_operations request; page ordinals are one-based',
            'copy':'native editable content and layer flags are verified, including hidden or locked local layers',
            'reorder':'order is a permutation of original page ordinals; the bound page remains explicit',
            'delete':'the last page is protected; a surviving replacement may be specified when deleting the bound page'},
        table_formatting={'operations':['table.set_cell_margins','table.set_cell_fill','table.set_cell_alignment',
            'table.distribute_rows','table.distribute_columns'],
            'scope':'native editable tables; one table operation per request, with unselected cells and content protected',
            'units':'margins use millimetres; alignment uses horizontal and vertical names'},
        geology_planning={'tool':'plan_geological_diagram',
            'kinds':['rose','stratigraphic_column','ree','spider','stereonet'],
            'workflow':'prepare a JSON plan, then use apply_operation_file on a bound page and review the saved native CDR',
            'examples':'docs/GEOLOGY.md'},
        style_transactions={'operations':[
            'style.create_from_shape','style.apply','style.set_fill_rgb','style.rename','style.delete',
            'color_style.create','color_style.apply','color_style.set_rgb','color_style.rename','color_style.delete'],
            'scope':'document-local fill/outline styles and vector style sets; RGB linked color styles; complete cross-page/master reference verification',
            'batch':'one style operation per apply_operations request',
            'deletion':'referenced resources require detach_references=true; appearance is preserved',
            'references':'ordinary native vector objects with no fill or uniform fill; inspect first'},
        layer_stacking={'page_master':'Move the bound page master proxy above/below a local or master layer, or front/back among normal layers',
            'reference_scope':'page or page_master for a page_master target; other target scopes retain their own scope'},
        layer_ownership={'operation':'layer.set_master',
            'scope':'Promote a document-unique ordinary page layer to a shared master, or demote the bound page master to that page',
            'batch':'one ownership operation per apply_operations request',
            'content':'ordinary vector, text and groups; complete native geometry and every page projection are verified',
            'preflight':'unlock the source; retain another normal local layer when promoting; rename colliding layers first'},
        paragraph_formatting={'operation':'text.set_paragraph',
            'scope':'unlinked plain, bullet and drop-cap paragraph frames without shape effects, clones or named-style references',
            'range':'one-based paragraph_index and paragraph_count; other paragraphs retain complete formatting',
            'units':'indent and tab positions in mm; spacing_percent supplies line/before/after percentages explicitly',
            'tabs':'replace sorted stops with native alignment and leadered flag; [] clears stops',
            'drop_cap':'change lines, distance_mm and hanging_indent of an existing native drop cap; all selected paragraphs must already have that effect',
            'remove_effect':'remove_effect:true restores selected existing bullet/drop-cap paragraphs to ordinary editable text; submit separately from other paragraph formatting',
            'markers':'native synthetic slots are exposed in paragraph_markers; display_text restores a hidden drop-cap letter and excludes symbol-font bullet codes',
            'batch':'one paragraph operation per request; complete document intent is verified'},
        paragraph_effect_creation={'operation':'text.create_frame','field':'paragraph_effects',
            'scope':'new editable paragraph frames with per-paragraph native bullets or drop caps',
            'bullets':'Wingdings symbol_code108 is the verified filled circle; installed symbol-font glyphs are checked before writing',
            'drop_caps':'one-based paragraph_index, lines, distance_mm and hanging_indent',
            'preservation':'complete text including the hidden first letter, native parameters and the fonts set before effect creation are verified',
            'batch':'create one paragraph-effect frame per request'},
        limits=["CorelDRAW 2019 connector outline edits are rejected before mutation; default bound connectors are supported",
                "unknown native attributes are not fully serialized or verified; unmodeled effects expose type/count only",
                "Mesh resource/node/boundary editing, six direct affine operations and calligraphic create/edit have tested native geometry acceptance; broader source/group/brush combinations remain scoped",
                "Tested Mesh flip Undo and CDR reopen restored complete geometry, with36/50 preview pixels differing by at most2/255; retain raw raster evidence separately",
                "CorelDRAW 2019 corrupts supplementary Unicode through tested creation/insertion/SVG paths; text writes are rejected before mutation. BMP Chinese, Greek and subscript labels remain supported",
                "native bitmap trace creates curves, not editable text or geological interpretation; verify against the source image",
                "Named-style transactions currently reject text, Mesh, clone, generated-effect and symbol-master references before mutation; typography, color harmonies and other paint models need their own native intent verification",
                "moving an object to another layer may change its visual stacking; inspect the preview",
                "visual quality and fonts require task-specific preview review"])
