# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Native object identity across distinct CorelDRAW automation wrappers."""


def _same_native(left, right):
    if left is right:
        return True
    if hasattr(left, "_oleobj_") and hasattr(right, "_oleobj_"):
        if left._oleobj_ == right._oleobj_:
            return True
        # Corel 2019 returns a fresh COM identity for the same Page on each
        # query. Its native object-manager tree handle is stable while alive.
        try:
            return int(left.TreeNode.Handle) == int(right.TreeNode.Handle)
        except Exception:
            return False
    return False
