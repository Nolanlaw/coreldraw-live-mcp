"""Encode validated v150 Mesh sections without re-decoding the packed data."""
import math
import sys

from core.cdr_mesh import (
    _array_struct, _color_components, _F64_6, _SIZE, _spline_anchors, _U32_2, _U32_3, _U32_4,
)


def _put_pairs(view, position, pairs):
    if sys.byteorder == "little":
        values = view[position:position + 8 * len(pairs)].cast("i")
        for i, (x, y) in enumerate(pairs):
            values[2 * i] = x
            values[2 * i + 1] = y
    else:
        layout = _array_struct("i", 2)
        for x, y in pairs:
            layout.pack_into(view, position, x, y)
            position += layout.size


def _validate_pairs(pairs, spline, field):
    for index, pair in enumerate(pairs):
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            x, y = pair
            if (type(x) is int and type(y) is int
                    and -2147483648 <= x <= 2147483647 and -2147483648 <= y <= 2147483647):
                continue
        raise ValueError(
            f"Mesh spline {spline} {field}[{index}] must contain two signed int32 integers"
        )


def _spline_bytes(curves):
    total = 0
    for spline, curve in enumerate(curves):
        if not isinstance(curve, dict):
            raise ValueError("Spline item must be a dict")
        if curve["version"] != 150:
            raise ValueError("Unsupported native Mesh spline version")
        points = curve.get("points_native")
        if not isinstance(points, list) or len(points) < 4 or (len(points) - 1) % 3:
            raise ValueError("Unsupported native Mesh spline topology")
        count = len(points)
        flags = curve.get("point_flags")
        if not isinstance(flags, (list, bytes, bytearray)) or len(flags) != count:
            raise ValueError("Spline point_flags count mismatch")
        indices = curve.get("native_index_pairs")
        if not isinstance(indices, list) or len(indices) != count:
            raise ValueError("Spline native_index_pairs count mismatch")
        _validate_pairs(points, spline, "points_native")
        _validate_pairs(indices, spline, "native_index_pairs")
        knots = curve.get("knots")
        if not isinstance(knots, list) or len(knots) != count:
            raise ValueError("Spline knots count mismatch")
        if not all(map(math.isfinite, knots)):
            raise ValueError("Nonfinite native Mesh knot")
        if not isinstance(curve.get("trailer"), list) or len(curve["trailer"]) != 3:
            raise ValueError("Spline trailer must have 3 uint32 elements")
        total += 20 + 25 * count
    return total


def _node_colors(nodes, node_rows, node_columns):
    total = 0
    # A dense array enforces one color per grid position even for unordered input.
    colors = [None] * len(nodes)
    for node in nodes:
        if not isinstance(node, dict) or type(node.get("row")) is not int or type(node.get("column")) is not int:
            raise ValueError("Each Mesh node needs integer row and column coordinates")
        r, c = node["row"], node["column"]
        if not (0 <= r < node_rows and 0 <= c < node_columns):
            raise ValueError("Mesh node coordinates outside grid")
        index = r * node_columns + c
        if colors[index] is not None:
            raise ValueError(f"Duplicate Mesh node coordinates {(r, c)}")
        color = node.get("color")
        if isinstance(color, (bytes, bytearray)):
            raw = color
        elif isinstance(color, dict):
            if "raw_hex" in color:
                raw = bytes.fromhex(color["raw_hex"])
            elif "raw_bytes" in color:
                raw = bytes(color["raw_bytes"])
            else:
                raise ValueError(f"Node ({r}, {c}) color missing raw record")
        else:
            raise ValueError(f"Unsupported node ({r}, {c}) color representation")
        if len(raw) not in (43, 304):
            raise ValueError(f"Unsupported native Mesh node color record length: {len(raw)}")
        _color_components(raw)
        colors[index] = raw
        total += _SIZE.size + len(raw)
    return colors, total


def _validate_anchors(rows, columns):
    node_rows, node_columns = len(rows), len(columns)
    # Share validation with the decoder without building a second decoded mesh.
    row_anchors = [_spline_anchors(curve["native_index_pairs"], i, True, node_columns)
                   for i, curve in enumerate(rows)]
    for c, curve in enumerate(columns):
        anchors = _spline_anchors(curve["native_index_pairs"], c, False, node_rows)
        for r, anchor in enumerate(anchors):
            if rows[r]["points_native"][row_anchors[r][c]] != curve["points_native"][anchor]:
                raise ValueError("Native Mesh row and column anchors disagree")


def _validated_grid(mesh):
    if not isinstance(mesh, dict):
        raise TypeError("mesh must be a dict")

    grid = mesh.get("grid")
    if not isinstance(grid, dict):
        raise ValueError("mesh['grid'] must be a dict")
    node_rows = grid.get("node_rows")
    node_columns = grid.get("node_columns")
    if not (isinstance(node_rows, int) and isinstance(node_columns, int)):
        raise ValueError("node_rows and node_columns must be integers")
    if not (2 <= node_rows <= 51 and 2 <= node_columns <= 51):
        raise ValueError("Unsupported native Mesh grid dimensions")

    splines = mesh.get("splines")
    if not isinstance(splines, dict):
        raise ValueError("mesh['splines'] must be a dict")
    rows = splines.get("rows")
    columns = splines.get("columns")
    if not (isinstance(rows, list) and isinstance(columns, list)):
        raise ValueError("splines['rows'] and splines['columns'] must be lists")
    if len(rows) != node_rows:
        raise ValueError(f"Expected {node_rows} row splines, got {len(rows)}")
    if len(columns) != node_columns:
        raise ValueError(f"Expected {node_columns} column splines, got {len(columns)}")

    return node_rows, node_columns, rows, columns


def encode_mesh_section(mesh: dict) -> bytes:
    """Encode a native Mesh dictionary into raw section bytes.

    Exact inverse of core.cdr_mesh.decode_mesh_section. Preserves all control
    points, knots, point flags, index pairs, affine matrix, raw node color
    records, and trailers. Shares index and color validation with the decoder.
    """
    node_rows, node_columns, rows, columns = _validated_grid(mesh)
    matrix = mesh.get("matrix")
    if not isinstance(matrix, list) or len(matrix) != 6 or not all(map(math.isfinite, matrix)):
        raise ValueError("Nonfinite native Mesh affine frame")
    matrix_metadata = mesh["matrix_metadata"]
    if not isinstance(matrix_metadata, list) or len(matrix_metadata) != 3:
        raise ValueError("Invalid native Mesh matrix metadata")
    if matrix_metadata != [150, node_columns, node_rows]:
        raise ValueError("Native Mesh frame dimensions disagree with the grid")
    trailer = mesh["trailer"]
    if not isinstance(trailer, list) or len(trailer) != 3:
        raise ValueError("Invalid native Mesh trailer")

    nodes = mesh.get("nodes")
    if not isinstance(nodes, list) or len(nodes) != node_rows * node_columns:
        raise ValueError(
            f"Expected {node_rows * node_columns} nodes, got {len(nodes) if isinstance(nodes, list) else nodes}"
        )

    # Fixed header, affine frame and section trailer. Each spline contributes
    # a version/count pair, 25 bytes per control point and three trailer words.
    total = _U32_4.size + _F64_6.size + 2 * _U32_3.size
    curves = rows + columns
    total += _spline_bytes(curves)
    colors, color_bytes = _node_colors(nodes, node_rows, node_columns)
    total += color_bytes
    if total > 4_000_000:
        raise ValueError("Invalid native Mesh resource length")
    _validate_anchors(rows, columns)

    buffer = bytearray(total)
    view = memoryview(buffer)
    _U32_4.pack_into(buffer, 0, total, 150, node_rows, node_columns)
    pos = _U32_4.size
    for curve in curves:
        count = len(curve["points_native"])
        _U32_2.pack_into(buffer, pos, curve["version"], count)
        pos += _U32_2.size
        _put_pairs(view, pos, curve["points_native"])
        pos += 8 * count
        view[pos:pos + count] = bytes(curve["point_flags"])
        pos += count
        _put_pairs(view, pos, curve["native_index_pairs"])
        pos += 8 * count
        _array_struct("d", count).pack_into(buffer, pos, *curve["knots"])
        pos += 8 * count
        _U32_3.pack_into(buffer, pos, *curve["trailer"])
        pos += _U32_3.size
    _F64_6.pack_into(buffer, pos, *matrix)
    pos += _F64_6.size
    _U32_3.pack_into(buffer, pos, *matrix_metadata)
    pos += _U32_3.size
    for raw in colors:
        _SIZE.pack_into(buffer, pos, len(raw))
        pos += _SIZE.size
        view[pos:pos + len(raw)] = raw
        pos += len(raw)
    _U32_3.pack_into(buffer, pos, *trailer)
    return bytes(buffer)
