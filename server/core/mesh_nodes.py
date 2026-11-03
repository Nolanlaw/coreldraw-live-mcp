"""Typed Mesh node edits in the inspected native internal coordinate system."""
from copy import deepcopy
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

    @model_validator(mode="after")
    def unique_nodes(self):
        keys = [(node.row, node.column) for node in self.nodes]
        if len(keys) != len(set(keys)):
            raise ValueError("A Mesh node can appear only once per operation")
        return self


def edit_mesh_nodes(mesh, edits, native_colors=None, native_rgb_before=None):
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
            point = [round(change[name] * 10000) for name in ("x_local_mm", "y_local_mm")]
            if any(not -(2 ** 31) <= value < 2 ** 31 for value in point):
                raise ValueError("Mesh position exceeds native signed coordinates")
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
    result.pop("resource", None)
    return result
