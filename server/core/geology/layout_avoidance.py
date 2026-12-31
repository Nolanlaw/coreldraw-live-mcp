"""Label placement in page millimetres (top-left origin, Y increasing down)."""
from __future__ import annotations

from dataclasses import dataclass
from math import floor, fsum, isfinite, nextafter, inf
from typing import Iterable


@dataclass(frozen=True, slots=True)
class LabelBox:
    label_id: str
    anchor_x: float
    anchor_y: float
    x: float
    y: float
    width: float
    height: float
    priority: float = 0.0
    text: str = ""

    def __post_init__(self):
        if self.width <= 0 or self.height <= 0 or not all(map(isfinite, (
            self.anchor_x, self.anchor_y, self.x, self.y, self.x + self.width,
            self.y + self.height, self.priority,
        ))):
            raise ValueError("Labels require finite coordinates and positive dimensions")

    @property
    def bounds(self):
        return self.x, self.y, self.x + self.width, self.y + self.height


@dataclass(frozen=True, slots=True)
class PlacedLabel(LabelBox):
    attach_x: float = 0.0
    attach_y: float = 0.0

    @property
    def leader_line(self):
        return (self.anchor_x, self.anchor_y), (self.attach_x, self.attach_y)


class SpatialCollisionGrid:
    """Append-only uniform grid. Pair and query results use insertion indices.

    A label occupies every cell it touches. Only strict intersections count,
    so sharing an edge is legal. With bounded cell occupancy and box sizes,
    construction and enumeration cost O(N + K) for K reported pairs.
    """

    def __init__(self, labels: Iterable[LabelBox] = (), *, cell_size_mm: float = 8.0):
        if not isfinite(cell_size_mm) or cell_size_mm <= 0:
            raise ValueError("Grid cell size must be positive and finite")
        self.cell_size_mm = cell_size_mm
        self._cells = {}
        self._bounds = []
        for label in labels:
            self.insert(label)

    def _keys(self, left, top, right, bottom):
        size = self.cell_size_mm
        columns = range(floor(left / size), floor(right / size) + 1)
        for row in range(floor(top / size), floor(bottom / size) + 1):
            for col in columns:
                yield col, row

    def insert(self, label: LabelBox) -> int:
        index = len(self._bounds)
        bounds = label.bounds
        self._bounds.append(bounds)
        for key in self._keys(*bounds):
            self._cells.setdefault(key, []).append(index)
        return index

    def query(self, bounds, padding_mm=0.0) -> set[int]:
        """Return nearby indices for a box or (left, top, right, bottom)."""
        left, top, right, bottom = bounds.bounds if isinstance(bounds, LabelBox) else bounds
        nearby = set()
        for key in self._keys(left - padding_mm, top - padding_mm, right + padding_mm, bottom + padding_mm):
            nearby.update(self._cells.get(key, ()))
        return nearby

    def overlapping_pairs(self, padding_mm=0.0) -> set[tuple[int, int]]:
        if not isfinite(padding_mm) or padding_mm < 0:
            raise ValueError("Padding must be finite and nonnegative")
        pairs = set()
        boxes = self._bounds
        if not padding_mm:
            # The boxes already share at least one cell. Deduplicate only
            # actual hits, avoiding a fresh neighbourhood set per query.
            for cell in self._cells.values():
                if len(cell) < 2:
                    continue
                for pos, i in enumerate(cell):
                    x, y, right, bottom = boxes[i]
                    for j in cell[pos + 1:]:
                        a, b, c, d = boxes[j]
                        if x < c and a < right and y < d and b < bottom:
                            pairs.add((i, j))
            return pairs
        for i, bounds in enumerate(boxes):
            x, y, right, bottom = bounds
            for j in self.query(bounds, padding_mm):
                if i < j:
                    a, b, c, d = boxes[j]
                    if x < c + padding_mm and a < right + padding_mm and y < d + padding_mm and b < bottom + padding_mm:
                        pairs.add((i, j))
        return pairs

    collision_pairs = overlapping_pairs


def resolve_1d_vertical_labels(items: Iterable[tuple[float, float]], *, min_y: float,
                               max_y: float | None = None, gap_mm: float = 0.5) -> list[tuple[float, float]]:
    """Fit (anchor centre Y, height) pairs. Return (top, bottom) in input order.

    Sort stably by depth. Subtract each centre's offset in a tightly packed
    stack. Feasible residuals are now nondecreasing with common bounds, so
    pooled averages followed by clipping give the least-squares projection.
    """
    if not isfinite(min_y) or not isfinite(gap_mm) or gap_mm < 0 or (
        max_y is not None and (not isfinite(max_y) or max_y < min_y)
    ):
        raise ValueError("Invalid vertical label bounds or gap")
    ordered = sorted(enumerate(items), key=lambda entry: entry[1][0])
    if not ordered:
        return []
    offsets = []
    pools = []
    offset = 0.0
    for _, (anchor, height) in ordered:
        if not isfinite(anchor) or not isfinite(height) or height <= 0:
            raise ValueError("Use a finite anchor and positive finite height")
        offsets.append(offset)
        total, count = anchor - offset - height / 2, 1
        while pools and pools[-1][0] > total / count:
            _, subtotal, size = pools.pop()
            total += subtotal
            count += size
        pools.append((total / count, total, count))
        offset += height + gap_mm

    span = fsum(pair[1] for _, pair in ordered) + (len(ordered) - 1) * gap_mm
    if max_y is not None and min_y + span > max_y:
        raise ValueError("Insufficient vertical space for labels and gaps")
    upper = inf if max_y is None else max(min_y, max_y - span)
    result = [(0.0, 0.0)] * len(ordered)
    pos = 0
    earliest = min_y
    for mean, _, count in pools:
        base = min(upper, max(min_y, mean))
        for _ in range(count):
            index, (_, height) = ordered[pos]
            # Computing adjacent edges in different addition orders can
            # otherwise leave a one-ulp overlap for fractional heights.
            top = max(earliest, base + offsets[pos])
            bottom = top + height
            if max_y is not None:
                bottom = min(max_y, bottom)
            if bottom <= top or not isfinite(bottom):
                raise ValueError("Label height is not representable at these page coordinates")
            result[index] = top, bottom
            earliest = bottom + gap_mm
            pos += 1
    return result


def _crosses(a, b, c, d):
    """Proper segment intersection. Shared ends are not crossings."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def _candidate_positions(x, y, width, height, nearby, gap, iterations):
    yield x, y, 0.0
    # Contact positions handle boxes of differing sizes and non-grid anchors.
    for other in nearby:
        yield other.x + other.width + gap, y, 0.0
        yield other.x - gap - width, y, 0.0
        yield x, other.y + other.height + gap, 0.0
        yield x, other.y - gap - height, 0.0
    dx, dy = width + gap, height + gap
    for ring in range(1, iterations + 1):
        # Clipped points closer than the previous ring were already visited.
        lower_bound = ((ring - 1) * min(dx, dy)) ** 2
        for k in range(-ring, ring):
            yield x + k * dx, y - ring * dy, lower_bound
            yield x + ring * dx, y + k * dy, lower_bound
            yield x - k * dx, y + ring * dy, lower_bound
            yield x - ring * dx, y - k * dy, lower_bound


def _free_slot(placed, grid, limits, x0, y0, width, height, gap):
    """Recover a free position beyond the local search, if one exists.

    A free box can slide left until its edge reaches the page or a neighbour.
    At each such X, sweep the occupied vertical intervals to find a free gap.
    """
    left, top, xmax, ymax = limits
    xs = {left, x0, xmax}
    xs.update(p.x + p.width + gap for p in placed if p.x + p.width + gap <= xmax)
    best = inf
    result = None
    for x in sorted(xs, key=lambda value: (abs(value - x0), value)):
        dx2 = (x - x0) ** 2
        if dx2 >= best:
            break
        nearby = grid.query((x, top, x + width, ymax + height), gap)
        occupied = sorted((p.y, p.y + p.height + gap) for j in nearby
                          if (p := placed[j]).x < x + width + gap and x < p.x + p.width + gap)
        y = top
        for start, end in occupied:
            if end <= y:
                continue
            if y + height + gap <= start:
                candidate = max(y, min(y0, start - height - gap))
                if candidate + height + gap > start:
                    candidate = nextafter(candidate, -inf)
                distance = dx2 + (candidate - y0) ** 2
                if candidate >= y and distance < best:
                    best, result = distance, (x, candidate)
            y = end
            if y > ymax:
                break
        if y <= ymax:
            candidate = max(y, y0)
            distance = dx2 + (candidate - y0) ** 2
            if distance < best:
                best, result = distance, (x, candidate)
    return result


def resolve_2d_label_collisions(labels: Iterable[LabelBox], *, page_bounds=(0.0, 0.0, 210.0, 297.0),
                                padding_mm=0.5, max_iterations=24) -> list[PlacedLabel]:
    """Place high priorities first, returning labels in original input order.

    Page bounds are absolute edges and are hard constraints. Among candidates
    minimize padded overlap first, then squared movement plus a crossing cost
    of one label area per crossing. On an overcrowded page the best feasible
    in-page position may still overlap. Anchors are never displaced.
    """
    labels = list(labels)
    left, top, right, bottom = page_bounds
    if (not all(map(isfinite, (*page_bounds, padding_mm))) or padding_mm < 0 or left >= right or top >= bottom
            or not isinstance(max_iterations, int) or max_iterations < 0):
        raise ValueError("Invalid page, padding or iteration limit")
    grid = SpatialCollisionGrid()
    placed = []
    leaders = []
    order = sorted(range(len(labels)), key=lambda i: -labels[i].priority)
    for index in order:
        label = labels[index]
        w, h = label.width, label.height
        xmax, ymax = right - w, bottom - h
        if xmax + w > right:
            xmax = nextafter(xmax, -inf)
        if ymax + h > bottom:
            ymax = nextafter(ymax, -inf)
        if xmax < left or ymax < top:
            raise ValueError(f"Label {label.label_id} cannot fit on the page")
        x0, y0 = min(xmax, max(left, label.x)), min(ymax, max(top, label.y))
        anchor = label.anchor_x, label.anchor_y
        nearby = [placed[j] for j in sorted(grid.query((x0, y0, x0 + w, y0 + h), padding_mm))]
        best = (inf, inf)
        seen = set()
        for x, y, bound in _candidate_positions(x0, y0, w, h, nearby, padding_mm, max_iterations):
            if (0.0, bound) >= best:
                break
            x, y = min(xmax, max(left, x)), min(ymax, max(top, y))
            if (x, y) in seen:
                continue
            seen.add((x, y))
            distance = (x - x0) ** 2 + (y - y0) ** 2
            if (0.0, distance) >= best:
                continue
            overlap = 0.0
            for j in sorted(grid.query((x, y, x + w, y + h), padding_mm)):
                other = placed[j]
                dx = min(x + w, other.x + other.width) + padding_mm - max(x, other.x)
                dy = min(y + h, other.y + other.height) + padding_mm - max(y, other.y)
                if dx > 0 and dy > 0:
                    overlap += dx * dy
            if (overlap, distance) >= best:
                continue
            ax, ay = min(x + w, max(x, anchor[0])), min(y + h, max(y, anchor[1]))
            crossing = 0
            if (ax, ay) != anchor:
                crossing = sum(_crosses(anchor, (ax, ay), c, d) for c, d in leaders if c != anchor)
            score = overlap, distance + w * h * crossing
            if score < best:
                best, position = score, (x, y, ax, ay)
                if best == (0.0, 0.0):
                    break
        x, y, ax, ay = position
        if best[0] > 0:
            slot = _free_slot(placed, grid, (left, top, xmax, ymax), x0, y0, w, h, padding_mm)
            if slot is not None:
                x, y = slot
                ax, ay = min(x + w, max(x, anchor[0])), min(y + h, max(y, anchor[1]))
        result = PlacedLabel(label.label_id, *anchor, x, y, w, h, label.priority, label.text, ax, ay)
        grid.insert(result)
        placed.append(result)
        if anchor != (ax, ay):
            leaders.append(result.leader_line)
    return [label for _, label in sorted(zip(order, placed))]
