"""Bounded, deterministic differences between native readback values."""


def differences(before, after, path="", limit=20):
    result = []
    if type(before) is not type(after):
        return [{"path": path, "before": before, "after": after}]
    if isinstance(before, dict):
        for key in sorted(before.keys() | after.keys()):
            if key not in before or key not in after:
                result.append({"path": f"{path}/{key}", "before": before.get(key), "after": after.get(key)})
            else:
                result.extend(differences(before[key], after[key], f"{path}/{key}", limit))
            if len(result) >= limit:
                break
    elif isinstance(before, (list, tuple)):
        if len(before) != len(after):
            return [{"path": path + "/length", "before": len(before), "after": len(after)}]
        for index, (left, right) in enumerate(zip(before, after)):
            result.extend(differences(left, right, f"{path}/{index}", limit))
            if len(result) >= limit:
                break
    elif before != after:
        result.append({"path": path, "before": before, "after": after})
    return result[:limit]
