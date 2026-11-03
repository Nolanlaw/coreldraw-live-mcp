"""Native edit gold: stable group/control IDs, regenerated children and paints."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from core.artistic_media_edit import SetCalligraphicStroke, artistic_edit_permissions


def cases():
    return json.loads((Path(__file__).parent / "fixtures/artistic-media/native-calligraphic-edit.json").read_text(encoding="utf8"))["cases"]


def maps(number=0):
    value = deepcopy(cases()[number])
    before = {s["shape_id"]: s for s in value["before"]["shapes"]}
    after = {s["shape_id"]: s for s in value["after"]["shapes"]}
    return value, before, after


@pytest.mark.parametrize("parameters", [{}, {"width_mm": 0}, {"width_mm": 300},
    {"angle_degrees": -1}, {"rgb": [True, 20, 30]}, {"paths": []}])
def test_edit_contract_requires_an_actual_supported_parameter(parameters):
    with pytest.raises(ValueError):
        SetCalligraphicStroke(target="stroke", **parameters)


@pytest.mark.parametrize("number", [0, 1, 2, 3])
def test_actual_native_parameter_path_and_cmyk_edits_have_exact_scope(number):
    value, before, after = maps(number)
    permissions, created, deleted = artistic_edit_permissions(before, after, [value["operation"]], [value["receipt"]])
    assert created == set(value["receipt"]["created_ids"])
    assert deleted == set(value["receipt"]["deleted_ids"])
    gid, cid = value["receipt"]["group_id"], value["receipt"]["control_id"]
    assert set(permissions).issubset({gid, cid} | {key for key, shape in before.items() if gid in shape["parent_path"]})
    assert "name" not in permissions[gid] and "outline" not in permissions[cid]


@pytest.mark.parametrize("fault", ["width", "control-path", "paint", "name", "created-scope", "deleted-scope"])
def test_native_edit_proof_cannot_authorize_wrong_requested_state_or_foreign_scope(fault):
    value, before, after = maps()
    receipt = value["receipt"]
    group, control = after[receipt["group_id"]], after[receipt["control_id"]]
    if fault == "width":
        group["artistic_media"]["parameters"]["width_mm"] = 99
    elif fault == "control-path":
        control["artistic_media"]["control_curve"][0]["segments"][0]["StartingControlPoint"][0] += 1
    elif fault == "paint":
        group["fill"]["color"]["RGBGreen"] += 1
    elif fault == "name":
        group["name"] = "foreign"
    elif fault == "created-scope":
        receipt["created_ids"].append("foreign")
    else:
        receipt["deleted_ids"].clear()
    with pytest.raises(RuntimeError, match="ARTISTIC_MEDIA_READBACK_FAILED"):
        artistic_edit_permissions(before, after, [value["operation"]], [receipt])


def test_path_edit_only_materializes_the_observed_disabled_fill_defaults():
    value, before, after = maps(1)
    control = after[value["receipt"]["control_id"]]
    assert before[value["receipt"]["control_id"]]["native_styles"].get("fill") is None
    assert control["native_styles"]["fill"] == {"type": "0", "overprint": "0", "winding": "0"}
    control["native_styles"]["fill"]["winding"] = "1"
    with pytest.raises(RuntimeError, match="ARTISTIC_MEDIA_READBACK_FAILED"):
        artistic_edit_permissions(before, after, [value["operation"]], [value["receipt"]])


@pytest.mark.parametrize("number", [0, 1, 2, 3])
def test_native_edits_run_through_actual_batch_schema_and_transaction_checker(number):
    from core.contracts import validate_batch
    from core.verification import check_patch
    value = cases()[number]
    op = validate_batch([value["operation"]])[0]
    check_patch(value["before"], value["after"], [op], [value["receipt"]])


def test_parameter_edit_cannot_change_another_stroke_or_background():
    from core.verification import check_patch
    value = deepcopy(cases()[0])
    next(s for s in value["after"]["shapes"] if s["name"] == "protected-background")["bounds"]["x"] += 1
    with pytest.raises(RuntimeError, match="PRESERVATION_FAILED"):
        check_patch(value["before"], value["after"], [value["operation"]], [value["receipt"]])


@pytest.mark.parametrize("fault", [None, "child-color", "background"])
def test_uniform_fill_on_artistic_group_checks_all_ink_and_preserves_other_objects(fault):
    from core.verification import check_patch
    value = deepcopy(cases()[2])
    before, after = deepcopy(value["before"]), deepcopy(value["before"])
    gid = value["receipt"]["group_id"]
    for shape in before["shapes"]:
        if shape["shape_id"] == gid or gid in shape["parent_path"]:
            shape["fill"] = {"type": 1, "color": {"Type": 5, "Name": "unnamed color", "RGBRed": 210, "RGBGreen": 70, "RGBBlue": 180}}
            shape["native_styles"]["fill"]["primaryColor"] = "RGB255,USER,210,70,180,100,00000000-0000-0000-0000-000000000000"
    op = {"op": "fill.set_cmyk", "target": "native-stroke-2", "value": [70, 0, 35, 0]}
    if fault == "child-color":
        next(s for s in after["shapes"] if gid in s["parent_path"])["fill"]["color"]["CMYKBlack"] = 10
    elif fault == "background":
        next(s for s in after["shapes"] if s["name"] == "protected-background")["fill"]["color"]["RGBRed"] += 1
    if fault is None:
        check_patch(before, after, [op], [{"shape_id": gid}])
    else:
        with pytest.raises(RuntimeError, match="READBACK_FAILED|PRESERVATION_FAILED"):
            check_patch(before, after, [op], [{"shape_id": gid}])
