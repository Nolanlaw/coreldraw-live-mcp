"""UTF-16 paragraph boundaries and native body text with inline markers."""


def paragraph_intervals(text, markers=()):
    parts = text.split("\r")
    offset = 0
    result = []
    positions = {m["start_utf16"]: m for m in markers}
    used = set()
    if len(positions) != len(markers):
        raise ValueError("Duplicate native paragraph markers")
    for index, part in enumerate(parts):
        count = len(part.encode("utf-16-le")) // 2 + (index < len(parts) - 1)
        if offset in positions:
            marker = positions[offset]
            if marker.get("count_utf16") != 1 or marker.get("kind") not in {"bullet", "drop_cap"}:
                raise ValueError("Unsupported native paragraph marker")
            used.add(offset)
            count += 1
        result.append((offset, offset + count))
        offset += count
    if used != set(positions):
        raise ValueError("Native marker is not at a paragraph boundary")
    return result


def native_body_prefix(runs, count):
    """Project allocated native UTF-16 slots to body text, excluding markers."""
    cursor = 0
    parts = []
    for row in runs:
        if cursor == count:
            break
        start = int(row["Start"])
        length = int(row["Length"])
        if start != cursor or length <= 0 or count < cursor:
            raise ValueError("Incomplete native text allocation")
        take = min(length, count - cursor)
        if "inline_marker" in row:
            if length != 1 or row["Text"]:
                raise ValueError("Invalid synthetic text allocation")
        else:
            raw = row["Text"].encode("utf-16-le")
            if len(raw) != length * 2:
                raise ValueError("Native body text length differs")
            parts.append(raw[:take * 2].decode("utf-16-le"))
        cursor += take
    if cursor != count:
        raise ValueError("Native allocation exceeds the protected story")
    return "".join(parts)
