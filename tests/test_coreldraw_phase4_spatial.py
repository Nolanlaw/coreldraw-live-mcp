import threading
from concurrent.futures import ThreadPoolExecutor
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from core.object_query import query_snapshot
from core.spatial_index import SpatialSnapshotIndex


def test_shared_rtree_against_independent_linear_scan():
    shapes = [dict(shape_id=str(i), name=f"Box{i}", native_type=1, type="rectangle", layer="L",
                   locked=False, parent_path=[], bounds=dict(x=i % 200 * 4, y=i // 200 * 4, width=2, height=3))
              for i in range(20000)]
    doc = {"pages": [{"shapes": shapes}]}
    regions = [dict(x=i*7+0.5, y=4*(i % 10), width=10, height=9) for i in range(22)]
    expected = []
    for r in regions:
        rows = [s["shape_id"] for s in shapes if r["x"] - 2 <= s["bounds"]["x"] <= r["x"] + 10
                and r["y"] - 3 <= s["bounds"]["y"] <= r["y"] + 9]
        expected.append((len(rows), rows[:15], 15 if len(rows) > 15 else None))
    barrier = threading.Barrier(8)
    index = SpatialSnapshotIndex(doc, "rtree")

    def read(worker):
        errors = []
        for n in range(300):
            k = (n + worker*3) % len(regions)
            if n % 10 == 0:
                barrier.wait(timeout=20)
            try:
                result = query_snapshot(doc, dict(region_mm=regions[k], limit=15), spatial_index=index)
                ids = [s["shape_id"] for s in result["objects"]]
                if (result["total_matches"], ids, result["next_offset"]) != expected[k]:
                    errors.append((worker, n, ids, expected[k]))
            except Exception as exc:
                errors.append((worker, n, str(exc)))
        return errors

    try:
        with ThreadPoolExecutor(8) as pool:
            errors = [e for chunk in pool.map(read, range(8)) for e in chunk]
        assert not errors, (len(errors), errors[:3])
    finally:
        index.pages[0].tree.close()
