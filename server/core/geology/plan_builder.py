"""Builder for compiling geometric elements into validated CorelDRAW BATCH operations."""
from __future__ import annotations

from typing import Any
from .models import GeologyBatchPlan


class GeologyPlanBuilder:
    """Compiles and batches native editable CorelDRAW operations."""

    def __init__(self, layer_prefix: str = "Geology"):
        self.layer_prefix = layer_prefix
        self._layers: set[str] = set()
        self._layer_ops: list[dict[str, Any]] = []
        self._shape_ops: list[dict[str, Any]] = []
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
        if layer:
            self.ensure_layer(layer)
        self._shape_ops.append({
            "op": "shape.create_rectangle",
            "bounds": {"x": float(x), "y": float(y), "width": float(width), "height": float(height)},
            "name": shape_name,
            "layer": layer,
            "corner_radius": float(corner_radius),
        })
        if fill_rgb is not None:
            self._shape_ops.append({
                "op": "fill.set_rgb",
                "target": shape_name,
                "value": [float(c) for c in fill_rgb],
            })
        if fill_rgb is None:
            self._shape_ops.append({'op':'fill.remove','target':shape_name})
        if outline_width_mm is not None and outline_width_mm >= 0:
            self._shape_ops.append({
                "op": "outline.set",
                "target": shape_name,
                "width_mm": float(outline_width_mm),
                "rgb": list(outline_rgb),
            })
        return shape_name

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
        if layer:
            self.ensure_layer(layer)
        diam = float(radius * 2.0)
        self._shape_ops.append({
            "op": "shape.create_ellipse",
            "bounds": {
                "x": float(cx - radius),
                "y": float(cy - radius),
                "width": diam,
                "height": diam,
            },
            "name": shape_name,
            "layer": layer,
        })
        if fill_rgb is not None:
            self._shape_ops.append({
                "op": "fill.set_rgb",
                "target": shape_name,
                "value": [float(c) for c in fill_rgb],
            })
        if fill_rgb is None:
            self._shape_ops.append({'op':'fill.remove','target':shape_name})
        if outline_width_mm is not None and outline_width_mm >= 0:
            self._shape_ops.append({
                "op": "outline.set",
                "target": shape_name,
                "width_mm": float(outline_width_mm),
                "rgb": list(outline_rgb),
            })
        return shape_name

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
        return self.add_polyline(
            points=[start, end],
            closed=False,
            name=name,
            layer=layer,
            fill_rgb=None,
            outline_width_mm=outline_width_mm,
            outline_rgb=outline_rgb,
        )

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
        if closed and points[-1] == points[0]:
            points = points[:-1]
        if len(points)<2:raise ValueError('A curve needs distinct endpoints')
        shape_name = self._name(name,"curve")
        if layer:
            self.ensure_layer(layer)
        segments = [{"kind": "line", "end": (float(p[0]), float(p[1]))} for p in points[1:]]
        self._shape_ops.append({
            "op": "shape.create_curve",
            "paths": [
                {
                    "start": (float(points[0][0]), float(points[0][1])),
                    "segments": segments,
                    "closed": bool(closed),
                }
            ],
            "name": shape_name,
            "layer": layer,
        })
        if fill_rgb is not None and closed:
            self._shape_ops.append({
                "op": "fill.set_rgb",
                "target": shape_name,
                "value": [float(c) for c in fill_rgb],
            })
        if fill_rgb is None:
            self._shape_ops.append({'op':'fill.remove','target':shape_name})
        if outline_width_mm is not None and outline_width_mm >= 0:
            self._shape_ops.append({
                "op": "outline.set",
                "target": shape_name,
                "width_mm": float(outline_width_mm),
                "rgb": list(outline_rgb),
            })
        return shape_name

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
        if layer:
            self.ensure_layer(layer)
        op_name = "text.create_artistic" if is_artistic else "text.create_frame"
        self._shape_ops.append({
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
        })
        return shape_name

    def build(
        self,
        max_ops_per_batch: int = 200,
        description: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> GeologyBatchPlan:
        """Assemble all operations, ensuring layers are first, partitioned into batches <=250 ops."""
        all_ops = list(self._layer_ops) + list(self._shape_ops)
        if not all_ops:
            raise ValueError("Cannot build an empty operation plan")

        # Chunking: CorelDRAW contracts require 1 <= len(batch) <= 250
        if not 1<=max_ops_per_batch<=250:raise ValueError('Batch size must be1..250')
        chunk_size = max_ops_per_batch
        batches = [all_ops[i:i + chunk_size] for i in range(0, len(all_ops), chunk_size)]

        plan = GeologyBatchPlan(
            batches=batches,
            metadata=metadata or {},
            description=description,
        )
        # Immediate self-validation check
        plan.validate()
        return plan
