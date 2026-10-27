"""Self-contained playback of verified preview receipts; no Corel/model calls."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path


def frames_for_rows(rows):
    """Read only committed, hash-verified snapshots and their actual command order."""
    frames = []
    for row in rows:
        if row["status"] != "committed" or not row.get("result", {}).get("preview"):
            continue
        preview = row["result"]["preview"]
        data = Path(preview["path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != preview["sha256"]:
            raise RuntimeError(f"Recorded preview changed: {preview['path']}")
        if not data.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('Recorded preview is not a PNG')
        vector = preview.get('vector')
        svg = None
        if vector:
            vector_data = Path(vector['path']).read_bytes()
            if hashlib.sha256(vector_data).hexdigest() != vector['sha256']:
                raise RuntimeError('Recorded native SVG snapshot changed')
            if len(vector_data) > 20_000_000:
                raise ValueError('Native SVG snapshot exceeds the presentation size limit')
            svg = vector_data.decode('utf-8-sig')
        native = row.get('result', {}).get('result', {})
        shapes = {shape['shape_id']: shape for shape in native.get('after', {}).get('shapes', [])}
        order, seen = [], set()
        for result in native.get('operations', []):
            shape_id = result.get('shape_id')
            name = result.get('name') or shapes.get(shape_id, {}).get('name')
            if shape_id and name and shape_id not in seen:
                seen.add(shape_id)
                order.append({'name': name, 'shape_id': shape_id, 'operation': result['op'],
                              'command_index': result['index']})
        frames.append({"image": "data:image/png;base64," + base64.b64encode(data).decode("ascii"),
                       'svg': svg, 'order': order, 'request_id': row['id'],
                       'sequence': row.get('sequence'),
                       "label": row["body"]["label"],
                       "description": f"本批完成 {len(row['body']['operations'])} 项对象操作"})
    return frames


def build_replay(rows, destination):
    frames = frames_for_rows(rows)
    if not frames:
        raise ValueError("No confirmed requests have matching saved previews yet")
    ui = Path(__file__).resolve().parents[1] / 'ui'
    # The same offline viewer drives the live workspace. It has no MCP client.
    html = (ui / 'replay.html').read_text(encoding='utf-8')
    html = html.replace('__CSS__', (ui / 'studio.css').read_text(encoding='utf-8'))
    html = html.replace('__VIEWER__', (ui / 'replay.js').read_text(encoding='utf-8').replace('</script', '<\\/script'))
    html = html.replace('__FRAMES_JSON__', json.dumps(frames, ensure_ascii=False).replace('<', '\\u003c'))
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(html, encoding="utf-8")
    return {"path": str(destination), "frames": len(frames), "offline": True,
            'vector_frames': sum(bool(frame['svg'] and frame['order']) for frame in frames),
            'modes': ['quick', 'objects', 'strokes'], 'original_pen_motion': False,
            "host_mutations": 0, "model_calls": 0}
