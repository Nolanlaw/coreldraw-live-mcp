"""Native fixture checks for editable calligraphic strokes and graph protection."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.artistic_media import CreateCalligraphicStroke, verify_calligraphic


def fixture():
    return json.loads((Path(__file__).parent / "fixtures/artistic-media/native-calligraphic.json").read_text(encoding="utf8"))


def values():
    value = fixture()
    op = CreateCalligraphicStroke(paths=value["paths"], name="stroke-1", width_mm=8,
                                 angle_degrees=45, rgb=[40, 110, 190]).model_dump()
    return value, op, value["receipt"]


@pytest.mark.parametrize("field,value", [("width_mm", 0), ("width_mm", 0.761),
    ("width_mm", 255), ("angle_degrees", -1), ("angle_degrees", 361), ("rgb", [True, 20, 30])])
def test_native_stroke_contract_rejects_invalid_parameters(field, value):
    data, op, receipt = values()
    with pytest.raises(ValueError):
        CreateCalligraphicStroke.model_validate({**op, field: value})


def test_actual_native_stroke_graph_and_saved_parameters_match_request():
    data, op, receipt = values()
    verify_calligraphic({s["shape_id"]: s for s in data["after"]["shapes"]}, op, receipt)


@pytest.mark.parametrize("fault", ["mode", "width", "angle", "scale", "link", "spine", "paint", "bitmap", "extra-id", "name", "layer"])
def test_receipt_cannot_authorize_incorrect_native_stroke_or_relationship(fault):
    data, op, receipt = deepcopy(values())
    shapes = {s["shape_id"]: s for s in data["after"]["shapes"]}
    group, control = shapes[receipt["group_id"]], shapes[receipt["control_id"]]
    if fault == "mode":
        group["artistic_media"]["parameters"]["mode"] = "pressure"
    elif fault in {"width", "angle", "scale"}:
        key = {"width": "width_mm", "angle": "angle_degrees", "scale": "scale_with_object"}[fault]
        group["artistic_media"]["parameters"][key] = False if fault == "scale" else 20
    elif fault == "link":
        control["artistic_media"]["group_id"] = "foreign"
    elif fault == "spine":
        control["curve"][0]["segments"][0]["StartingControlPoint"][0] += 1
    elif fault == "paint":
        group["fill"]["color"]["RGBRed"] += 1
    elif fault == "bitmap":
        next(s for s in shapes.values() if s["parent_path"] == [group["shape_id"]])["native_type"] = 5
    elif fault == "name":
        group["name"] = "foreign"
    elif fault == "layer":
        op["layer"] = "requested-other-layer"
    else:
        receipt["created_ids"].append("foreign")
    with pytest.raises(RuntimeError, match="ARTISTIC_MEDIA_READBACK_FAILED"):
        verify_calligraphic(shapes, op, receipt)


def test_stroke_contract_is_registered_with_the_shared_batch_schema():
    from core.contracts import validate_batch
    data, op, receipt = values()
    assert validate_batch([op])[0] == op


@pytest.mark.parametrize("fault", [None, "protected-object", "foreign-created-id"])
def test_native_stroke_graph_is_checked_by_the_production_transaction_verifier(fault):
    from core.verification import check_patch
    data, op, receipt = deepcopy(values())
    if fault == "protected-object":
        next(s for s in data["after"]["shapes"] if s["name"] == "protected-background")["bounds"]["x"] += 1
    elif fault == "foreign-created-id":
        receipt["created_ids"].append("foreign")
    if fault:
        with pytest.raises(RuntimeError, match="PRESERVATION_FAILED|ARTISTIC_MEDIA_READBACK_FAILED"):
            check_patch(data["before"], data["after"], [op], [receipt])
    else:
        check_patch(data["before"], data["after"], [op], [receipt])


@pytest.mark.parametrize("fault", [None, "control-handle", "missing-generated"])
def test_compact_native_snapshot_retains_independent_full_stroke_geometry(fault):
    data, op, receipt = deepcopy(values())
    shapes = {s["shape_id"]: s for s in data["after"]["shapes"]}
    group, control = shapes[receipt["group_id"]], shapes[receipt["control_id"]]
    control["artistic_media"]["control_curve"] = control.pop("curve")
    control["curve"] = {"format": "corel_curve_elements_mm_v1", "elements": 7, "sha256": "a"*64}
    generated = {}
    for sid, shape in shapes.items():
        if shape.get("parent_path") == [group["shape_id"]]:
            generated[sid] = shape.pop("curve")
            shape["curve"] = {"format": "corel_curve_elements_mm_v1", "elements": 10, "sha256": "b"*64}
    group["artistic_media"]["generated_curves"] = generated
    if fault == "control-handle":
        control["artistic_media"]["control_curve"][0]["segments"][0]["StartingControlPoint"][0] += 1
    elif fault == "missing-generated":
        generated.clear()
    if fault:
        with pytest.raises(RuntimeError, match="ARTISTIC_MEDIA_READBACK_FAILED"):
            verify_calligraphic(shapes, op, receipt)
    else:
        verify_calligraphic(shapes, op, receipt)
