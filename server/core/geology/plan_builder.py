"""Builder for compiling geometric elements into validated CorelDRAW BATCH operations."""
from __future__ import annotations

from itertools import islice
from typing import Any
from .models import GeologyBatchPlan

DEFAULT_BATCH_SIZE = 200


class GeologyPlanBuilder:
    """Compiles and batches native editable CorelDRAW operations."""

    def __init__(self, layer_prefix: str = "Geology"):
        self.layer_prefix = layer_prefix
        self._layers: set[str] = set()
        self._layer_ops: list[dict[str, Any]] = []
        self._primitives: list[list[dict[str, Any]] | tuple[dict[str, Any]]] = []
        self._shape_counter = 0

    def _next_id(self, prefix: str) -> str:
        self._shape_counter += 1
        return f"{self.layer_prefix}_{prefix}_{self._shape_counter:04d}"

    def _name(self, name: str | None, kind: str) -> str:
        if not name:
            return self._next_id(kind)
        return name if name.startswith(self.layer_prefix + '_') else f'{self.layer_prefix}_{name}'

    def ensure_layer(self, name: str) -> str:
        """Register a layer if not already registered."""
        if name not in self._layers:
            self._layers.add(name)
            self._layer_ops.append({"op": "layer.create", "name": name})
        return name

    def _add_shape(self, create, fill_rgb, outline_width_mm, outline_rgb, *, fillable=True):
        """Keep the native creation and all its style operations indivisible."""
        name = create["name"]
        ops = [create]
        if fill_rgb is None:
            ops.append({"op": "fill.remove", "target": name})
        elif fillable:
            ops.append({"op": "fill.set_rgb", "target": name, "value": [float(c) for c in fill_rgb]})
        if outline_width_mm is not None and outline_width_mm >= 0:
            ops.append({"op": "outline.set", "target": name, "width_mm": float(outline_width_mm),
                        "rgb": list(outline_rgb)})
        self._primitives.append(ops)
        return name

    def add_rectangle(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        name: str | None = None,
        layer: str = "",
        fill_rgb: tuple[int, int, int] | None = None,
        outline_width_mm: float | None = None,
        outline_rgb: tuple[int, int, int] = (0, 0, 0),
        corner_radius: float = 0.0,
    ) -> str:
        """Add an editable rectangle primitive with optional fill and outline."""
        shape_name = self._name(name,"rect")
        if layer and layer not in self._layers:
            self.ensure_layer(layer)
        return self._add_shape({
            "op": "shape.create_rectangle",
            "bounds": {"x": float(x), "y": float(y), "width": float(width), "height": float(height)},
            "name": shape_name,
            "layer": layer,
            "corner_radius": float(corner_radius),
        }, fill_rgb, outline_width_mm, outline_rgb)

    def add_circle(
        self,
        cx: float,
        cy: float,
        radius: float,
        name: str | None = None,
        layer: str = "",
        fill_rgb: tuple[int, int, int] | None = None,
        outline_width_mm: float | None = None,
        outline_rgb: tuple[int, int, int] = (0, 0, 0),
    ) -> str:
        """Add an editable ellipse (circle) primitive."""
        shape_name = self._name(name,"circle")
        if layer and layer not in self._layers:
            self.ensure_layer(layer)
        diam = float(radius * 2.0)
        return self._add_shape({
            "op": "shape.create_ellipse",
            "bounds": {
                "x": float(cx - radius),
                "y": float(cy - radius),
                "width": diam,
                "height": diam,
            },
            "name": shape_name,
            "layer": layer,
        }, fill_rgb, outline_width_mm, outline_rgb)

    def add_line(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        name: str | None = None,
        layer: str = "",
        outline_width_mm: float = 0.2,
        outline_rgb: tuple[int, int, int] = (0, 0, 0),
    ) -> str:
        """Add a single line curve."""
        segments = [{"kind": "line", "end": (float(end[0]), float(end[1]))}]
        return self._add_curve(start, segments, False, name, layer, None, outline_width_mm, outline_rgb)

    def add_polyline(
        self,
        points: list[tuple[float, float]],
        closed: bool = False,
        name: str | None = None,
        layer: str = "",
        fill_rgb: tuple[int, int, int] | None = None,
        outline_width_mm: float | None = 0.2,
        outline_rgb: tuple[int, int, int] = (0, 0, 0),
    ) -> str:
        """Add a polygonal curve consisting of straight line segments."""
        if len(points) < 2:
            raise ValueError("A polyline requires at least 2 points")
        stop = len(points)
        if closed and points[-1] == points[0]:
            stop -= 1
        if stop < 2:
            raise ValueError('A curve needs distinct endpoints')
        segments = [{"kind": "line", "end": (float(p[0]), float(p[1]))} for p in islice(points, 1, stop)]
        return self._add_curve(points[0], segments, closed, name, layer, fill_rgb, outline_width_mm, outline_rgb)

    def _add_curve(self, start, segments, closed, name, layer, fill_rgb, outline_width_mm, outline_rgb):
        shape_name = self._name(name,"curve")
        if layer and layer not in self._layers:
            self.ensure_layer(layer)
        return self._add_shape({
            "op": "shape.create_curve",
            "paths": [
                {
                    "start": (float(start[0]), float(start[1])),
                    "segments": segments,
                    "closed": bool(closed),
                }
            ],
            "name": shape_name,
            "layer": layer,
        }, fill_rgb, outline_width_mm, outline_rgb, fillable=closed)

    def add_text(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        text: str,
        font_size_pt: float = 9.0,
        bold: bool = False,
        name: str | None = None,
        layer: str = "",
        font_family: str = "Microsoft YaHei",
        is_artistic: bool = True,
    ) -> str:
        """Add an editable text object (artistic text or paragraph frame)."""
        shape_name = self._name(name,"txt")
        if layer and layer not in self._layers:
            self.ensure_layer(layer)
        op_name = "text.create_artistic" if is_artistic else "text.create_frame"
        self._primitives.append(({
            "op": op_name,
            "bounds": {
                "x": float(x),
                "y": float(y),
                "width": max(float(width), 1.0),
                "height": max(float(height), 1.0),
            },
            "text": str(text),
            "name": shape_name,
            "layer": layer,
            "font_family": font_family,
            "font_size_pt": float(font_size_pt),
            "bold": bool(bold),
        },))
        return shape_name

    def build(
        self,
        max_ops_per_batch: int = DEFAULT_BATCH_SIZE,
        description: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> GeologyBatchPlan:
        """Assemble all operations, ensuring layers are first, partitioned into batches <=250 ops."""
        if not self._layer_ops and not self._primitives:
            raise ValueError("Cannot build an empty operation plan")

        if type(max_ops_per_batch) is not int or not 1 <= max_ops_per_batch <= 250:
            raise ValueError("Batch size must be an integer from 1 to 250")
        batches = [self._layer_ops[i:i + max_ops_per_batch]
                   for i in range(0, len(self._layer_ops), max_ops_per_batch)] or [[]]
        batch = batches[-1]
        for group in self._primitives:
            count = len(group)
            if count > max_ops_per_batch:
                raise ValueError("Batch size is too small for an atomic primitive and its styles")
            if len(batch) + count > max_ops_per_batch:
                batch = []
                batches.append(batch)
            batch.extend(group)

        # Batches are nonempty and capped above. Run the same operation schema
        # as validate_batch, without serializing a second copy of every vertex.
        from core.contracts import BATCH
        for number, batch in enumerate(batches, 1):
            try:
                BATCH.validate_python(batch)
            except Exception as exc:
                raise ValueError(f"Batch {number}/{len(batches)} validation failed: {exc}") from exc
        return GeologyBatchPlan(
            batches=batches,
            metadata=metadata or {},
            description=description,
        )
