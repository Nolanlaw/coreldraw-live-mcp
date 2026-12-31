"""Read-only accelerators for complete native snapshots, never write authority."""
from __future__ import annotations

import sqlite3
import threading
from collections import OrderedDict, defaultdict
from copy import copy
from dataclasses import dataclass
from math import floor, sqrt
from typing import Literal


MIN_INDEX_SHAPES = 128


def _intersects(bounds, region):
    return (bounds['x'] <= region.x + region.width and bounds['x'] + bounds['width'] >= region.x
            and bounds['y'] <= region.y + region.height and bounds['y'] + bounds['height'] >= region.y)


def _scale(shapes, axis):
    # A bounded sample keeps an isolated off-page object from stretching the
    # entire grid. No coordinate is clipped to the sample or to the canvas.
    values = sorted(s['bounds'][axis] for s in shapes[::max(1, len(shapes) // 256)])
    trim = len(values) // 50
    span = values[-1 - trim] - values[trim]
    return sqrt(len(shapes) / 5) / span if span > 0 else 1.0


def _buckets(mapping, low, high):
    # Never iterate over more empty coordinates than there are occupied
    # buckets, even when the selection spans a huge off-page interval.
    if high - low + 1 > len(mapping):
        for coordinate, bucket in mapping.items():
            if low <= coordinate <= high:
                yield bucket
    else:
        for coordinate in range(low, high + 1):
            bucket = mapping.get(coordinate)
            if bucket:
                yield bucket


class _PageIndex:
    def __init__(self, shapes, backend):
        self.count = len(shapes)
        self.by_layer_cf = defaultdict(list)
        self.by_type = defaultdict(list)
        self.by_name_cf = {}
        self.top_level_indices = []
        self.fine = defaultdict(lambda: defaultdict(list))
        self.coarse = defaultdict(lambda: defaultdict(list))
        self.overflow = []
        self.tree = None
        if not shapes:
            return
        if backend == "rtree":
            self._tree_lock = threading.RLock()
            self.tree = sqlite3.connect(":memory:", check_same_thread=False)
            self.tree.execute("CREATE VIRTUAL TABLE boxes USING rtree(i, x0, x1, y0, y1)")
            with self.tree:
                self.tree.executemany("INSERT INTO boxes VALUES (?,?,?,?,?)", self._boxes(shapes))
        else:
            self.sx, self.sy = _scale(shapes, 'x'), _scale(shapes, 'y')
            self._build_grid(shapes)
        for i, shape in enumerate(shapes):
            self.by_layer_cf[shape['layer'].casefold()].append(i)
            self.by_type[shape['native_type']].append(i)
            # Most named shapes are unique. Only allocate a posting list
            # when a second shape has the same case-folded name.
            name = shape['name'].casefold()
            existing = self.by_name_cf.setdefault(name, i)
            if existing != i:
                if isinstance(existing, int):
                    self.by_name_cf[name] = [existing, i]
                else:
                    existing.append(i)
            if not shape['parent_path']:
                self.top_level_indices.append(i)

    def _boxes(self, shapes):
        for i, shape in enumerate(shapes):
            b = shape['bounds']
            x, y = b['x'], b['y']
            right, bottom = x + b['width'], y + b['height']
            # R-Tree stores outward-rounded float32s. Keep unrepresentable
            # endpoints out of the tree and compare them in double precision.
            if (right < x or bottom < y or
                    any(v and not 1.18e-38 <= abs(v) <= 3.4e38 for v in (x, right, y, bottom))):
                self.overflow.append(i)
            else:
                yield i, x, right, y, bottom

    def _build_grid(self, shapes):
        sx, sy = self.sx, self.sy
        fine, coarse = self.fine, self.coarse
        for i, shape in enumerate(shapes):
            b = shape['bounds']
            x, y = b['x'], b['y']
            try:
                left, right = floor(x * sx), floor((x + b['width']) * sx)
                top, bottom = floor(y * sy), floor((y + b['height']) * sy)
            except (OverflowError, ValueError):
                self.overflow.append(i)
                continue
            # Store only the upper-left cell. Search the preceding one (fine)
            # or two (coarse) cells as well. Using the actual endpoint cells
            # avoids rounding a width down at an exact boundary.
            if 0 <= right - left <= 1 and 0 <= bottom - top <= 1:
                fine[left][top].append(i)
            elif 0 <= (right >> 3) - (left >> 3) <= 2 and 0 <= (bottom >> 3) - (top >> 3) <= 2:
                coarse[left >> 3][top >> 3].append(i)
            else:
                self.overflow.append(i)

    def _region(self, region):
        hits = self.overflow.copy()
        x, y = region.x, region.y
        right, bottom = x + region.width, y + region.height
        if self.tree is not None:
            # Each immutable page owns one connection, also shared by verified
            # views. Keep the SQLite statement exclusively until exhaustion.
            with self._tree_lock:
                rows = self.tree.execute(
                    "SELECT i FROM boxes WHERE x0<=? AND x1>=? AND y0<=? AND y1>=?",
                    (right, x, bottom, y)).fetchall()
            hits.extend(row[0] for row in rows)
            return hits
        try:
            x0, x1 = floor(x * self.sx), floor(right * self.sx)
            y0, y1 = floor(y * self.sy), floor(bottom * self.sy)
        except (OverflowError, ValueError):
            return range(self.count)
        for cells, padding in ((self.fine, 1), (self.coarse, 2)):
            for column in _buckets(cells, x0 - padding, x1):
                for indices in _buckets(column, y0 - padding, y1):
                    hits.extend(indices)
            x0, x1, y0, y1 = x0 >> 3, x1 >> 3, y0 >> 3, y1 >> 3
        return hits

    def candidates(self, shapes, query):
        """Use the smallest posting. Residual predicates stay in object_query."""
        if not self.count:
            return ()
        choices = []
        if query.name_equals is not None:
            matches = self.by_name_cf.get(query.name_equals.casefold(), ())
            choices.append((matches,) if isinstance(matches, int) else matches)
        if query.layer_name is not None:
            choices.append(self.by_layer_cf.get(query.layer_name.casefold(), ()))
        if query.top_level_only:
            choices.append(self.top_level_indices)
        if query.text_contains is not None:
            choices.append(self.by_type.get(6, ()))
        elif query.native_types is not None:
            kinds = set(query.native_types)
            if len(kinds) == 1:
                choices.append(self.by_type.get(next(iter(kinds)), ()))
            elif query.region_mm is None:
                groups = [self.by_type.get(kind, ()) for kind in kinds]
                if sum(map(len, groups)) < min(map(len, choices), default=self.count):
                    choices.append(sorted(i for group in groups for i in group))
        indices = min(choices, key=len) if choices else range(self.count)
        region = query.region_mm
        if not indices or region is None:
            return indices
        if len(indices) > 32:
            hits = self._region(region)
            if len(hits) < len(indices):
                return sorted(i for i in hits if _intersects(shapes[i]['bounds'], region))
        return [i for i in indices if _intersects(shapes[i]['bounds'], region)]


def _stamp(document):
    return (document.get('fingerprint'), document.get('readback_contract_version'),
            tuple((id(p['shapes']), len(p['shapes'])) for p in document['pages']))


class SpatialSnapshotIndex:
    """Page-local ordinals preserve order, including nested and shared objects."""

    def __init__(self, document: dict, backend: Literal["grid", "rtree"] = "grid"):
        if backend not in ("grid", "rtree"):
            raise ValueError("Spatial backend must be grid or rtree")
        self.backend = backend
        self.document = document
        self._stamp = _stamp(document)
        self.pages = tuple(_PageIndex(p['shapes'], backend) for p in document['pages'])

    def matches(self, document):
        return self.document is document and self._stamp == _stamp(document)

    def for_verified_snapshot(self, document):
        """Share only postings after the caller verified the entire fingerprint.

        Dimension descendant IDs may be regenerated even at the same semantic
        fingerprint. Always project results from the new native rows.
        """
        if self.matches(document):
            return self
        if tuple(p.count for p in self.pages) != tuple(len(p['shapes']) for p in document['pages']):
            return SpatialSnapshotIndex(document, self.backend)
        view = copy(self)
        view.document, view._stamp = document, _stamp(document)
        return view


# Plain dict snapshots are not weak-referenceable. Keep only a small number
# alive, and verify identity as well as shape counts and supplied fingerprint.
_indexes = OrderedDict()
_index_lock = threading.RLock()


def get_or_build_spatial_index(document):
    """Snapshots are immutable. Replace changed pages or update the fingerprint."""
    key = id(document)
    with _index_lock:
        index = _indexes.get(key)
        if index is None or not index.matches(document):
            index = SpatialSnapshotIndex(document)
            _indexes[key] = index
            if len(_indexes) > 4:
                _indexes.popitem(last=False)
        _indexes.move_to_end(key)
        return index


@dataclass(slots=True)
class _Confirmed:
    key: tuple
    document: dict
    index: SpatialSnapshotIndex | None


class ConfirmedSnapshotCache:
    """One confirmed read per session. Never consulted for write preflight."""

    def __init__(self):
        self._lock = threading.RLock()
        self._entries = {}

    @staticmethod
    def _key(session, fingerprint, contract):
        return (session.instance_generation, session.host_pid, session.identity_token,
                session.page_id, session.revision, fingerprint, contract)

    def store(self, session, document, index=None):
        key = self._key(session, session.fingerprint, document.get('readback_contract_version'))
        with self._lock:
            if session.recovery_required:
                self.invalidate(session.session_id)
                return
            previous = self._entries.get(session.session_id)
            if index is None and previous is not None and previous.key == key:
                index = previous.index
            if index is not None:
                index = index.for_verified_snapshot(document)
            self._entries[session.session_id] = _Confirmed(key, document, index)

    def get(self, session):
        with self._lock:
            entry = self._entries.get(session.session_id)
            if entry is None:
                return None
            key = self._key(session, session.fingerprint, entry.document.get('readback_contract_version'))
            if session.recovery_required or entry.key != key:
                self.invalidate(session.session_id)
                return None
            return entry.document

    def index_for_read(self, session, document, fingerprint):
        """Only called with a fresh, complete native preimage for a read."""
        key = self._key(session, fingerprint, document.get('readback_contract_version'))
        with self._lock:
            entry = self._entries.get(session.session_id)
            if entry is not None and entry.key == key and not session.recovery_required:
                if entry.index is None:
                    entry.index = SpatialSnapshotIndex(entry.document)
                return entry.index.for_verified_snapshot(document)
            self.invalidate(session.session_id)
        return SpatialSnapshotIndex(document)

    def invalidate(self, session_id=None):
        with self._lock:
            if session_id is None:
                self._entries.clear()
            else:
                self._entries.pop(session_id, None)
