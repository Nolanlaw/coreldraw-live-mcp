import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from frontend import offline_dispatch as offline


@pytest.mark.parametrize("invalid", [[1], [[[False]]], [[["x"]]], [None]])
def test_nested_exclusions_cannot_write(tmp_path, invalid, monkeypatch):
    output = tmp_path / "output.json"
    output.write_bytes(b"original")
    monkeypatch.setitem(offline._OFFLINE, "analyze_reference_image",
                        (lambda **options: pytest.fail("handler must not run"), "FAILED"))
    result = offline.dispatch("analyze_reference_image", dict(source_path="x", destination_path=str(output),
                              text_exclusions=invalid, overwrite=True))
    assert result["code"] == "INVALID_ARGUMENTS" and output.read_bytes() == b"original"


@pytest.mark.parametrize("mapping", [{"x": 1}, {"x": ["bad"]}, {"x": [True]}])
def test_mapping_must_contain_lists_of_objects(mapping):
    result = offline.dispatch("plan_data_merge", dict(template_path="a", data_path="b", filename_column="x",
                                                      field_map=mapping))
    assert result["code"] == "INVALID_ARGUMENTS"


FACADES = {
    "agent.runner": """Callable Literal Optional Path SignageAgent _TOOL_REGISTRY _build_tool_def_anthropic
        _build_tool_def_openai _execute_tool _execute_with_preview _read_image_base64 _register_tools base64
        get_system_prompt get_type_hints inspect json logger logging os run_signage_task
        sys""",
    "core.connection": """Any Callable ConnectionConfig ConnectionStatus CorelDrawConnection Optional Path _COMTask _COMThread
        _COREL_TYPELIB_PREFIX _connection _connection_lock _heal_corrupt_gen_py_cache _instance_generations
        _is_corrupt_gen_py_error close_connection dataclass get_connection importlib init_connection
        itertools load_from_application logging math operation_timeout os pythoncom queue shutil sys
        threading time weakref win32com""",
    "core.sessions": """Any Callable ConfirmedSnapshotCache DocumentSession Literal MIN_INDEX_SHAPES OperationMode Optional
        Path SessionManager SessionMode _CommandGroup _document_fingerprint _full_path _safe_attr
        _same_native _semantic_document _state_fingerprint annotations asdict cdr dataclass datetime
        deepcopy get_connection hashlib json operation_timeout os semantic_document session_manager
        threading timezone uuid""",
    "test_e2e": """Path TestResult ToolResult _test_shape_ids add_guideline align_shapes assign_to_layer
        check_dimensions check_rgb_colors check_text_overflow check_text_overflow_all close_connection
        close_document convert_text_to_curves create_document create_ellipse create_layer create_rectangle
        create_text_frame delete_page delete_shape distribute_shapes export_dxf export_jpeg export_pdf
        export_png export_preview_png find_shape_by_name get_color_report get_connection get_layers
        group_shapes init_connection main os powerclip rotate_shape scale_shape select_shapes
        set_fountain_fill set_text_content set_transparency set_z_order switch_page sys tempfile
        test_step10_advanced_p1 test_step11_cleanup test_step1_connection test_step2_create_document
        test_step3_create_placeholders test_step4_replace_text test_step5_text_overflow test_step6_preflight
        test_step7_layers test_step8_export test_step9_shapes_p0 ungroup_shapes""",
    "tools.live": """Any BATCH Bounds ExitStack Literal MESH_AFFINE_OPS ObjectQuery Operation PDFOptions PageGeometry
        Path SOURCE ShapeIndex ToolResult ValidationError _Request _ReviewedSlice _bound_export _error
        _file_receipt _publish_copy _state_fingerprint _validated_destination analyze_reference_image
        annotations apply_operation_file apply_operations apply_operations_raw assess_document
        attach_active_document attach_open_document bind_document_page check_patch close_bound_document
        compile_batch corel_capabilities corel_status create_new_document detach_document differences
        export_document export_process_replay export_tools font_reports get_connection get_execution_state
        get_journal get_operation_status glyph_coverage hashlib inspect inspect_document
        inspect_document_raw inspect_objects json list_open_documents native_bitmap_resolution
        open_existing_document operation_timeout os preflight_document prepare_operations query_objects
        query_snapshot redo_last_edit render_preview reopened_content restore_checkpoint
        save_current_document save_document_as save_document_copy semantic_document session_manager
        set_display_mode set_execution_paused shutil tempfile time undo_last_edit uses_index
        view_document""",
}


@pytest.mark.parametrize("name", FACADES)
def test_compatibility_exports(name):
    module = importlib.import_module(name)
    assert not [s for s in FACADES[name].split() if not hasattr(module, s)]
    assert module.__class__.__name__ == "_FacadeModule"
    assert importlib.import_module(name) is module
