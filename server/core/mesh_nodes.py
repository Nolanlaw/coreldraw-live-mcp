"""Typed Mesh node edits in the inspected native internal coordinate system."""
from copy import deepcopy
import math
from typing import Annotated, Literal

from pydantic import Field, model_validator

from core.contract_base import Model, Target
from core.mesh_fills import RGB
from core.cdr_mesh import _decode_node_color,mesh_node_anchor


class MeshNodeEdit(Model):
    row: Annotated[int, Field(strict=True, ge=0, le=50)]
    column: Annotated[int, Field(strict=True, ge=0, le=50)]
    x_local_mm: float | None = None
    y_local_mm: float | None = None
    rgb: RGB | None = None
    transparency: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def requested_node_change(self):
        if (self.x_local_mm is None) != (self.y_local_mm is None):
            raise ValueError("A Mesh node position requires both local coordinates")
        if self.x_local_mm is None and self.rgb is None and self.transparency is None:
            raise ValueError("A Mesh node edit needs position, color or transparency")
        return self


class SetMeshNodes(Target):
    op: Literal["fill.set_mesh_nodes"] = "fill.set_mesh_nodes"
    nodes: list[MeshNodeEdit] = Field(min_length=1, max_length=2601)
    preserve_color_model: bool = False
    color_model_policy: Literal["preserve", "allow_conversion"] = "allow_conversion"
    validate_orientation: bool = True

    @model_validator(mode="after")
    def unique_nodes(self):
        keys = [(node.row, node.column) for node in self.nodes]
        if len(keys) != len(set(keys)):
            raise ValueError("A Mesh node can appear only once per operation")
        return self


def verify_mesh_cell_orientation(mesh, *, moved=None):
    """A bilinear cell's Jacobian is affine, so its minimum is at a corner."""
    grid = mesh["grid"]
    points = {(n["row"], n["column"]): n["position_native"] for n in mesh["nodes"]}
    for r in range(grid["node_rows"] - 1):
        for c in range(grid["node_columns"] - 1):
            corners = [(r, c), (r, c + 1), (r + 1, c + 1), (r + 1, c)]
            # Indexed curves may have pre-existing concave boundary quads.
            if moved is not None and moved.isdisjoint(corners):
                continue
            quad = [points[key] for key in corners]
            for i, (x, y) in enumerate(quad):
                a, b = quad[(i + 1) % 4], quad[i - 1]
                if not (a[0] - x) * (b[1] - y) > (a[1] - y) * (b[0] - x):
                    raise ValueError(f"Folded or inverted Mesh cell ({r}, {c}) at corner {i}")


def guard_mesh_color_model(color, change, *, preserve_color_model=False, color_model_policy="allow_conversion"):
    if color_model_policy not in ("preserve", "allow_conversion"):
        raise ValueError("Unknown Mesh color model policy")
    if color["kind"] == "cmyk" and "rgb" not in change and "transparency" in change:
        if preserve_color_model or color_model_policy == "preserve":
            raise ValueError("CMYK transparency requires conversion to RGBA")
        return f"Mesh node ({change['row']}, {change['column']}) loses CMYK channels in RGBA conversion"


def _native_position(change):
    result = []
    for name in ("x_local_mm", "y_local_mm"):
        scaled = change[name] * 10000
        if not math.isfinite(scaled) or not -2147483648 <= scaled <= 2147483647:
            raise ValueError(f"Mesh position {name} exceeds native signed coordinates (int32)")
        result.append(round(scaled))
    return result


def edit_mesh_nodes(mesh, edits, native_colors=None, native_rgb_before=None, *,
                    validate_orientation=True, preserve_color_model=False, color_model_policy="allow_conversion"):
    """Translate a node and its adjacent handles; use native-authored colors.

    Internal positions follow inspection (including its row/column convention).
    The caller obtains color records and CMYK-to-RGB values from actual Corel
    color serialization, rather than synthesizing its undocumented color bytes.
    The returned model needs encoding/decoding to refresh the resource digest.
    """
    changes = SetMeshNodes(target="native-mesh", nodes=edits).model_dump(exclude_none=True)["nodes"]
    result = deepcopy(mesh)
    native_colors = native_colors or {}
    native_rgb_before = native_rgb_before or {}
    grid = result["grid"]
    for change in changes:
        row, column = change["row"], change["column"]
        if row >= grid["node_rows"] or column >= grid["node_columns"]:
            raise ValueError("Mesh node is outside the inspected grid")
        node = result["nodes"][row * grid["node_columns"] + column]
        if "x_local_mm" in change:
            point = _native_position(change)
            delta = [point[axis] - node["position_native"][axis] for axis in (0, 1)]
            row_anchor = mesh_node_anchor(result["splines"]["rows"][row], row, column)
            column_anchor = mesh_node_anchor(result["splines"]["columns"][column], row, column)
            for axis, spline_index, anchor in (("rows", row, row_anchor), ("columns", column, column_anchor)):
                points = result["splines"][axis][spline_index]["points_native"]
                for index in range(max(0, anchor - 1), min(len(points), anchor + 2)):
                    translated = [points[index][dimension] + delta[dimension] for dimension in (0, 1)]
                    if any(not -(2 ** 31) <= value < 2 ** 31 for value in translated):
                        raise ValueError("Mesh control handle exceeds native signed coordinates")
                    points[index] = translated
            node["position_native"] = point
            node["position_local_mm"] = [value / 10000 for value in point]
        if "rgb" in change or "transparency" in change:
            guard_mesh_color_model(node["color"], change, preserve_color_model=preserve_color_model,
                                   color_model_policy=color_model_policy)
            color = native_colors.get((row, column))
            if not isinstance(color, dict):
                raise ValueError("Mesh color requires a complete native-authored color record")
            try:
                decoded = _decode_node_color(bytes.fromhex(color["raw_hex"]))
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Invalid native Mesh color record") from exc
            if decoded != color:
                raise ValueError("Decoded native Mesh color differs from the supplied metadata")
            wanted_rgb = change.get("rgb", node["color"].get("rgb", native_rgb_before.get((row, column))))
            if wanted_rgb is None or decoded.get("rgb") != list(wanted_rgb):
                raise ValueError("Native Mesh RGB differs from requested or preserved color")
            transparency = change.get("transparency", node["color"]["transparency"])
            if abs(decoded["transparency"] - transparency) > 0.5 / 255 + 1e-9:
                raise ValueError("Native Mesh alpha differs from requested or preserved opacity")
            node["color"] = deepcopy(decoded)
    if validate_orientation and any("x_local_mm" in change for change in changes):
        moved = {(change["row"], change["column"]) for change in changes if "x_local_mm" in change}
        verify_mesh_cell_orientation(result, moved=moved)
    result.pop("resource", None)
    return result
