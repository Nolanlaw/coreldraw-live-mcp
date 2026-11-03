"""Typed native Mesh creation and grid editing through installed v21 APIs."""
from copy import deepcopy
from typing import Annotated, Literal

from pydantic import Field

from core.contract_base import Target


GridSize = Annotated[int, Field(strict=True, ge=1, le=50)]
RGB = tuple[Annotated[int, Field(strict=True, ge=0, le=255)],
            Annotated[int, Field(strict=True, ge=0, le=255)],
            Annotated[int, Field(strict=True, ge=0, le=255)]]


class CreateMeshFill(Target):
    op: Literal["fill.create_mesh"] = "fill.create_mesh"
    columns: GridSize = 2
    rows: GridSize = 2
    base_rgb: RGB


class SetMeshGrid(Target):
    op: Literal["fill.set_mesh_grid"] = "fill.set_mesh_grid"
    columns: GridSize
    rows: GridSize


class SetMeshTransparency(Target):
    """Set opacity on every native Mesh node; preserve geometry and node colors."""
    op: Literal["fill.set_mesh_transparency"] = "fill.set_mesh_transparency"
    transparency: float = Field(ge=0, le=1)


MESH_FILL_OPS = {"fill.create_mesh", "fill.set_mesh_grid", "fill.set_mesh_transparency"}
MESH_TOOL_GUID = "8f3b40f1-ced9-4efa-9295-0d048c88db58"
SELECT_ALL_NODES_GUID = "7f0874a1-d627-4ba1-9c1f-5f2ed23272f7"


def verify_mesh_grid_bounds(before, after):
    """Corel's native grid conversion rounds each edge to 0.0001 mm.

    The real ellipse conversion moves the top and bottom inward by one unit,
    so its height changes by two units. Check edges independently instead of
    permitting arbitrary target bounds changes or widening global tolerance.
    """
    def edges(shape):
        box = shape["bounds"]
        return (box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"])
    if any(abs(a - b) > 0.00010001 for a, b in zip(edges(before), edges(after))):
        raise RuntimeError("MESH_READBACK_FAILED: grid conversion moved a boundary beyond one native unit")


def verify_mesh_transparency_patch(before, after, op, expected_rgb):
    verify_mesh_intent({"native_type": 20, "mesh": after}, op)
    if len(expected_rgb) != len(after["nodes"]):
        raise RuntimeError("MESH_READBACK_FAILED: missing original native node colors")
    for old, node, rgb in zip(before["nodes"], after["nodes"], expected_rgb):
        color = node["color"]
        if color.get("kind") == "cmyk":
            same_color = color == old["color"]
        else:
            same_color = color.get("rgb") == list(rgb)
        if not same_color:
            raise RuntimeError("MESH_READBACK_FAILED: transparency changed a node color")
    geometry = []
    for mesh in (before, after):
        state = deepcopy(mesh)
        state.pop("resource", None)
        for node in state["nodes"]:
            node.pop("color")
        for splines in state["splines"].values():
            for spline in splines:
                # Native all-node alpha selects points (bit 0) and clears a
                # previously highlighted tangent (bit 2 on control points).
                # Anchor bit 2 is preserved. This exact difference was checked
                # on baseline and single-corner native selections. Raw readback
                # and actual Undo/Redo retain and compare every original bit.
                spline["point_flags"] = [flag & ~(1 if index % 3 == 0 else 5)
                                         for index, flag in enumerate(spline["point_flags"])]
        geometry.append(state)
    if geometry[0] != geometry[1]:
        raise RuntimeError("MESH_READBACK_FAILED: transparency changed native geometry or protected flags")


def verify_mesh_intent(shape, op):
    mesh = shape.get("mesh", {})
    if op["op"] == "fill.set_mesh_transparency":
        if shape.get("native_type") != 20 or not mesh.get("nodes"):
            raise RuntimeError("MESH_READBACK_FAILED: missing native Mesh nodes")
        for node in mesh["nodes"]:
            alpha = node["color"].get("alpha_u8")
            if alpha is None or abs(alpha / 255 - (1 - op["transparency"])) > 0.5 / 255 + 1e-9:
                raise RuntimeError(f"MESH_READBACK_FAILED: node {node['index']} alpha {alpha!r} differs from requested transparency {op['transparency']}")
        return
    grid = mesh.get("grid", {})
    if (shape.get("native_type") != 20 or grid.get("columns") != op["columns"]
            or grid.get("rows") != op["rows"]
            or grid.get("node_columns") != op["columns"] + 1
            or grid.get("node_rows") != op["rows"] + 1
            or len(mesh.get("nodes", [])) != (op["columns"] + 1) * (op["rows"] + 1)):
        raise RuntimeError("MESH_READBACK_FAILED: native type, grid or complete node count differs")
    if op["op"] == "fill.create_mesh":
        for node in mesh["nodes"]:
            color = node["color"]
            if (color.get("kind") != "rgb" or color.get("rgb") != list(op["base_rgb"])
                    or color.get("alpha_u8") != 255):
                raise RuntimeError("MESH_READBACK_FAILED: initial node color or opacity differs")


def preflight_mesh(shape, op):
    if bool(shape.Locked) or not bool(shape.Layer.Editable):
        raise ValueError("Mesh target is locked")
    if int(shape.Effects.Count):
        raise ValueError("Resolve existing effects before changing a Mesh")
    kind = int(shape.Type)
    if op["op"] == "fill.create_mesh":
        if kind not in (1, 2, 3, 4):
            raise ValueError("Create a Mesh from a native closed vector source")
        curve = shape.Curve if kind == 3 else shape.DisplayCurve
        if curve is None or int(curve.SubPaths.Count) != 1 or not bool(curve.SubPaths(1).Closed):
            raise ValueError("Mesh creation currently requires one closed native path")
    elif kind != 20:
        raise ValueError("Mesh edits require an existing native Mesh")


def apply_mesh(shape, op, doc):
    """Use the public native tool GUID and named installed grid datasource.

    The first grid setter materializes Corel's default Mesh and ignores that
    setter's requested count. Seed a different value, then set both final
    dimensions on the materialized object. The caller's closed command group
    is independently verified from the complete serialized native Mesh.
    """
    preflight_mesh(shape, op)
    app = doc.Application
    old_tool = str(app.ActiveToolStateGuid)
    old_selection = app.ActiveSelectionRange
    old_optimization = bool(app.Optimization)
    sid = str(shape.StaticID)
    try:
        app.Optimization = False
        original_rgb = None
        if op["op"] == "fill.set_mesh_transparency":
            from core.mesh_readback import read_mesh_resources
            original_mesh = read_mesh_resources([shape])[sid]
            original_rgb = []
            for node in original_mesh["nodes"]:
                color = node["color"]
                if color["kind"] == "cmyk":
                    native_color = app.CreateCMYKColor(*(value * 100 / 255 for value in color["cmyk_u8"]))
                    native_color.ConvertToRGB()
                    original_rgb.append([int(native_color.RGBRed), int(native_color.RGBGreen), int(native_color.RGBBlue)])
                else:
                    original_rgb.append(list(color["rgb"]))
        if op["op"] == "fill.create_mesh":
            shape.Fill.ApplyUniformFill(app.CreateRGBColor(*op["base_rgb"]))
        shape.CreateSelection()
        app.ActiveToolStateGuid = MESH_TOOL_GUID
        if str(app.ActiveToolStateGuid).strip("{}").lower() != MESH_TOOL_GUID:
            raise RuntimeError("MESH_ACTIVATION_FAILED: native tool did not activate")
        app.Refresh()
        context = app.FrameWork.Application.DataContext
        if op["op"] == "fill.set_mesh_transparency":
            if not bool(app.FrameWork.Automation.IsEnabled(SELECT_ALL_NODES_GUID)):
                raise RuntimeError("MESH_ACTIVATION_FAILED: native node selection command is disabled")
            app.FrameWork.Automation.InvokeItem(SELECT_ALL_NODES_GUID)
            presentation = context.GetDataSource("WMeshFillPresentationDS")
            if presentation is None or not bool(presentation.GetProperty("TransparencyEnable")):
                raise RuntimeError("MESH_ACTIVATION_FAILED: all-node transparency is disabled")
            before_alpha = presentation.GetProperty("Transparency")
            presentation.SetProperty("Transparency", op["transparency"])
            actual_alpha = presentation.GetProperty("Transparency")
            app.Refresh()
            if abs(float(actual_alpha) - op["transparency"]) > 0.5 / 255 + 1e-9:
                raise RuntimeError("MESH_READBACK_FAILED: native node transparency control differs")
            return shape, {"mesh_rgb_before": original_rgb,
                           "native_transparency_control": {"before": before_alpha, "after": actual_alpha}}
        grid = context.GetDataSource("WMeshFillDataSource")
        if grid is None:
            raise RuntimeError("MESH_ACTIVATION_FAILED: native grid datasource is unavailable")
        if op["op"] == "fill.create_mesh":
            current_columns = int(grid.GetProperty("GridSizeX"))
            grid.SetProperty("GridSizeX", 1.0 if current_columns != 1 else 2.0)
            if int(app.ActiveSelectionRange(1).Type) != 20:
                raise RuntimeError("MESH_CREATION_FAILED: default native Mesh was not materialized")
        grid.SetProperty("GridSizeY", float(op["rows"]))
        grid.SetProperty("GridSizeX", float(op["columns"]))
        if (int(grid.GetProperty("GridSizeY")) != op["rows"]
                or int(grid.GetProperty("GridSizeX")) != op["columns"]):
            raise RuntimeError("MESH_READBACK_FAILED: native grid control differs")
        selected = app.ActiveSelectionRange
        if int(selected.Count) != 1 or str(selected(1).StaticID) != sid or int(selected(1).Type) != 20:
            raise RuntimeError("MESH_READBACK_FAILED: native Mesh identity or selection changed")
        return selected(1), {"native_mesh_grid": {"columns": op["columns"], "rows": op["rows"]}}
    finally:
        app.ActiveToolStateGuid = old_tool
        old_selection.CreateSelection()
        app.Optimization = old_optimization
