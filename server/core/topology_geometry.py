"""Signatures, cyclic matching, join geometry and De Casteljau."""
from __future__ import annotations

from typing import Any


def node_topology_state(shape: Any, geo: Any, read_curve: Any) -> list[dict[str, Any]]:
    """Read full curve geometry and ensure node_info exists on all subpaths."""
    state = read_curve(shape, geo)
    for item, path in zip(state, shape.Curve.SubPaths):
        if "node_info" not in item:
            item["node_info"] = [{"index": int(n.Index), "type": int(n.Type)} for n in path.Nodes]
    return state


def _subpath_signature(sub: dict[str, Any]) -> dict[str, Any]:
    return {
        "closed": bool(sub.get("closed")),
        "nodes": [tuple(round(float(c), 5) for c in pt) for pt in sub.get("nodes", [])],
        "node_types": [int(n.get("type", 0)) for n in sub.get("node_info", [])],
        "segments": [
            {
                "type": int(s.get("type", 0)),
                **{
                    k: tuple(round(float(c), 5) for c in s[k])
                    for k in ("StartingControlPoint", "EndingControlPoint")
                    if k in s
                },
            }
            for s in sub.get("segments", [])
        ],
    }


def _assert_subpath_preserved(old_sub: dict[str, Any], new_sub: dict[str, Any], sub_label: str = "") -> None:
    old_sig = _subpath_signature(old_sub)
    new_sig = _subpath_signature(new_sub)
    if old_sig != new_sig:
        raise RuntimeError(f"PRESERVATION_FAILED: unselected subpath {sub_label} changed: old={old_sig}, new={new_sig}")


def _pt_close(p1: Any, p2: Any, tol: float = 1e-5) -> bool:
    return abs(float(p1[0]) - float(p2[0])) <= tol and abs(float(p1[1]) - float(p2[1])) <= tol


def _segments_equal(s1: dict[str, Any], s2: dict[str, Any], tol: float = 1e-5) -> bool:
    if int(s1.get("type", 0)) != int(s2.get("type", 0)):
        return False
    for cp in ("StartingControlPoint", "EndingControlPoint"):
        if (cp in s1) != (cp in s2):
            return False
        if cp in s1:
            if not _pt_close(s1[cp], s2[cp], tol=tol):
                return False
    return True


def _edges(sub):
    """Bind handles to directed endpoints at snapshot precision."""
    nodes, segments = sub["nodes"], sub["segments"]
    if not nodes or len(segments) != len(nodes) - 1 + bool(sub.get("closed")):
        raise RuntimeError("TOPOLOGY_FAILED: inconsistent edge count")
    result = []
    for i, seg in enumerate(segments):
        start, end = tuple(nodes[i]), tuple(nodes[(i + 1) % len(nodes)])
        if seg.get("type") == 0:
            a = b = None
        elif seg.get("type") == 1 and "StartingControlPoint" in seg and "EndingControlPoint" in seg:
            a, b = tuple(seg["StartingControlPoint"]), tuple(seg["EndingControlPoint"])
        else:
            raise RuntimeError("PATH_MUTATION_FAILED: invalid segment or missing cubic controls")
        result.append((start, a, b, end, seg["type"]))
    return result


def _reversed_edges(edges):
    return [(q, b, a, p, kind) for p, a, b, q, kind in reversed(edges)]


def _cyclic_equal(pattern, edges):
    """KMP over a doubled circuit, including repeated nodes and edges."""
    if len(pattern) != len(edges) or not pattern:
        return False
    prefix = [0] * len(pattern)
    matched = 0
    for i in range(1, len(pattern)):
        while matched and pattern[i] != pattern[matched]:
            matched = prefix[matched - 1]
        matched += pattern[i] == pattern[matched]
        prefix[i] = matched
    matched = 0
    for edge in edges + edges[:-1]:
        while matched and edge != pattern[matched]:
            matched = prefix[matched - 1]
        matched += edge == pattern[matched]
        if matched == len(pattern):
            return True
    return False


def _verify_join(source, target, merged, op, closing):
    i, j = op.get("node_index"), op.get("target_node_index")
    if (source.get("closed") or target.get("closed") or
            i not in (1, len(source["nodes"])) or j not in (1, len(target["nodes"])) or
            not source["segments"] or not target["segments"] or (closing and i == j)):
        raise ValueError("Join requires two distinct open endpoints")
    if bool(merged.get("closed")) != closing:
        raise RuntimeError("TOPOLOGY_FAILED: joined path closure differs")
    left, right = _edges(source), _edges(target)
    if i == 1:
        left = _reversed_edges(left)
    if j != 1:
        right = _reversed_edges(right)
    if closing:
        right = []
    p, q = left[-1][3], (right or left)[0][0]
    actual = _edges(merged)
    expected = left + right
    if len(actual) == len(expected) + 1:
        expected.insert(len(left), (p, None, None, q, 0))
    elif len(actual) == len(expected):
        # v21 JoinWith collapses only the selected endpoints onto their midpoint.
        middle = tuple(round((x + y) / 2, 5) for x, y in zip(p, q))
        k = len(left) - 1
        expected[k] = (*expected[k][:3], middle, expected[k][4])
        k = 0 if closing else k + 1
        expected[k] = (middle, *expected[k][1:])
    else:
        raise RuntimeError("PATH_MUTATION_FAILED: joined segment count differs")
    for candidate in (expected, _reversed_edges(expected)):
        if (_cyclic_equal(candidate, actual) if closing else candidate == actual):
            return
    raise RuntimeError("PATH_MUTATION_FAILED: joined edge order, endpoints or controls differ")


def _de_casteljau(p0: Any, p1: Any, p2: Any, p3: Any, t: float) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]:
    def lerp(a: Any, b: Any) -> tuple[float, float]:
        return (float(a[0]) + (float(b[0]) - float(a[0])) * t, float(a[1]) + (float(b[1]) - float(a[1])) * t)

    p01 = lerp(p0, p1)
    p12 = lerp(p1, p2)
    p23 = lerp(p2, p3)
    p012 = lerp(p01, p12)
    p123 = lerp(p12, p23)
    p0123 = lerp(p012, p123)
    return p0123, p01, p012, p123, p23
