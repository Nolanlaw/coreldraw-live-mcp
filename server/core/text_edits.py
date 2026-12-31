# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Format-preserving edits of CorelDRAW text and UTF-16 character ranges."""
from difflib import SequenceMatcher

from core.fonts import preserve_text_format, utf16_boundaries


def _get_text_content(text) -> str:
    for getter in (
        lambda: text.Contents,
        lambda: text.GetContents(),
        lambda: text.Story.Text,
        lambda: text.Story,
    ):
        try:
            value = getter()
            if isinstance(value, str):
                return value
        except Exception:
            continue
    return ""


def _formatting(span, *, routing=True):
    # Font assignment can itself reset Bold. Restore Font before the flags.
    names = ("Font", "Size", "Bold", "Italic", "Underline", "Strikethru",
             "Position", "VertShift", "HorizShift")
    if routing:
        names += ("CharSet", "LanguageID", "RangeKerning", "CharAngle")
    result = {}
    for name in names:
        try:
            value = getattr(span, name)
        except Exception:
            continue
        if isinstance(value, (str, int, float, bool)):
            result[name] = value
    return result


def _edit_range(story, first, last, replacement, old, boundaries, previous):
    def chars(start, end):
        return story.Characters(boundaries[start] + 1, boundaries[end] - boundaries[start])

    if hasattr(story, "_oleobj_"):
        if not replacement and first < last:
            # v21 ReplaceWide rejects an empty Text argument.
            chars(first, last).Delete()
            return
        # Wide methods preserve the caret's native language and font routing.
        index = first if first < last else max(0, first - 1)
        inherited = previous[min(index, len(previous) - 1)]
        arguments = (replacement, int(inherited.get("LanguageID", 0)), int(inherited.get("CharSet", -1)))
        if first < last:
            chars(first, last).ReplaceWide(*arguments)
        elif first:
            chars(first - 1, first).InsertAfterWide(*arguments)
        else:
            chars(0, 1).InsertBeforeWide(*arguments)
    elif first < last:
        chars(first, last).Text = replacement
    elif first:
        chars(first - 1, first).Text = old[first - 1] + replacement
    else:
        chars(0, 1).Text = replacement + old[0]


def _restore_character_formats(story, boundaries, desired):
    """Repair neighboring glyphs reset by native word edits, then verify them."""
    def character(index):
        return story.Characters(boundaries[index] + 1, boundaries[index + 1] - boundaries[index])

    for index, values in enumerate(desired):
        span = character(index)
        if "Font" in values and str(span.Font) != values["Font"]:
            span.Font = values["Font"]
    for index, values in enumerate(desired):
        span = character(index)
        for name, value in values.items():
            if name != "Font" and getattr(span, name) != value:
                setattr(span, name, value)
    for index, values in enumerate(desired):
        span = character(index)
        for name, value in values.items():
            actual = getattr(span, name)
            matches = (abs(float(actual) - float(value)) < 0.001
                       if isinstance(value, (int, float)) and isinstance(actual, (int, float))
                       else actual == value)
            if not matches:
                raise RuntimeError(
                    f"TEXT_FORMAT_PRESERVATION_FAILED: character {index} {name}: {value!r} -> {actual!r}"
                )


def _set_text_content(text, content: str) -> None:
    """Edit changed ranges right-to-left while retaining surrounding styles."""
    story = text.Story
    old = str(story.Text)
    if old == content:
        return
    if not old or not hasattr(story, "Characters"):
        # Let Corel choose the new script when the original frame is empty.
        values = _formatting(story, routing=bool(old))
        story.Text = content
        for name, value in values.items():
            setattr(story, name, value)
        return

    boundaries = utf16_boundaries(old)
    previous = [_formatting(story.Characters(lo + 1, hi - lo))
                for lo, hi in zip(boundaries, boundaries[1:])]
    edits = SequenceMatcher(None, old, content, autojunk=False).get_opcodes()
    desired = []
    for kind, first, last, new_first, new_last in edits:
        if kind == "equal":
            desired.extend(previous[first:last])
        elif kind in {"replace", "insert"}:
            index = first if kind == "replace" else max(0, first - 1)
            desired.extend([previous[min(index, len(previous) - 1)]] * (new_last - new_first))

    # Each TextRange retains its old end. Fetch a fresh Story for every edit.
    for kind, first, last, new_first, new_last in reversed(edits):
        if kind != "equal":
            _edit_range(text.Story, first, last, content[new_first:new_last], old, boundaries, previous)
    _restore_character_formats(text.Story, utf16_boundaries(content), desired)


def _set_text_font(text, font: str) -> None:
    for setter in (
        lambda: setattr(text.Story, "Font", font),
        lambda: setattr(text.FontProperties, "Name", font),
    ):
        try:
            setter()
            return
        except Exception:
            continue


def _set_text_size(text, size: float) -> None:
    with preserve_text_format(text.Story, changed=("Size",)):
        for setter in (
            lambda: setattr(text.Story, "Size", size),
            lambda: setattr(text.FontProperties, "Size", size),
        ):
            try:
                setter()
                return
            except Exception:
                continue


def _set_text_bold(text, bold: bool) -> None:
    story = text.Story
    if hasattr(story, "Characters") and str(story.Text):
        boundaries = utf16_boundaries(str(story.Text))
        for lo, hi in zip(boundaries, boundaries[1:]):
            span = story.Characters(lo + 1, hi - lo)
            span.Bold = bool(bold)
            if bool(span.Bold) != bool(bold):
                raise RuntimeError("Native character bold readback differs")
        return
    for setter in (
        lambda: setattr(text.Story, "Bold", bold),
        lambda: setattr(text.FontProperties, "Bold", bold),
    ):
        try:
            setter()
            return
        except Exception:
            continue
