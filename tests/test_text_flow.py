"""Focused unit and verification tests for native paragraph text frame flow operations.

Covers:
1. Pydantic operation model validation and discriminators:
   - text.link_frames (LinkFrames)
   - text.unlink_frame (UnlinkFrame)
2. Preflight validation of paragraph text frame chains:
   - Rejection of locked source or target shapes
   - Rejection of non-text or artistic text shapes (CDR text type == 1 only)
   - Rejection of self-cycles and target shapes already in source chain
   - Rejection of source shapes that are not the ending frame (IsLast must be True)
   - Rejection of target shapes that are not the first frame (IsFirst must be True)
   - Rejection of target shapes that are not empty (Empty must be True)
   - Rejection of target shapes that belong to multi-frame foreign chains
   - Unlink preflight rejection of standalone frames (no-op guard)
3. Pure readback state inspection:
   - Frame chain order, StaticIDs, IsFirst, IsLast, Overflow, text content
   - Story and text run read callbacks
4. Apply and verification for text.link_frames:
   - Invokes v21 Text.Frame.LinkTo(target_shape) with exact shape
   - Verifies chain length increase, target FrameShape StaticID, story text preservation
   - Rejection of no-op or corrupt transitions
5. Apply and verification for text.unlink_frame:
   - Native UnLink mocks were disproved by the actual v21 host.
   - The replacement adapter has native first/middle/last Undo/Redo evidence.
   - Exact UTF-16 allocation and every native rich-style field stay protected.
"""
from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

# Ensure server module is discoverable
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "server") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "server"))

from core.contract_base import Target, Model
from core.text_flow import (
    LinkFrames,
    UnlinkFrame,
    TEXT_FLOW_OPERATIONS,
    TEXT_FLOW_OP_NAMES,
    preflight_link_frames,
    preflight_unlink_frame,
    read_text_flow_state,
    apply_link_frames,
    apply_unlink_frame,
    verify_link_frames,
    verify_unlink_frame,
)


# ---------------------------------------------------------------------------
# Mock CorelDRAW COM Objects for Paragraph Text and TextFrame Chains
# ---------------------------------------------------------------------------
class MockStory:
    def __init__(self, text: str = ""):
        self.Text = text

    def __str__(self) -> str:
        return self.Text


class MockTextRange:
    def __init__(self, text: str = ""):
        self.Text = text

    def __str__(self) -> str:
        return self.Text


class MockTextFrames:
    def __init__(self, frames: list[MockTextFrame] | None = None):
        self._frames = list(frames or [])

    @property
    def Count(self) -> int:
        return len(self._frames)

    def Item(self, index: int) -> MockTextFrame:
        # 1-based indexing as in CorelDRAW COM
        if 1 <= index <= len(self._frames):
            return self._frames[index - 1]
        raise IndexError(f"TextFrames item index {index} out of range 1..{len(self._frames)}")

    def __call__(self, index: int) -> MockTextFrame:
        return self.Item(index)

    @property
    def First(self) -> MockTextFrame:
        if not self._frames:
            raise IndexError("TextFrames collection is empty")
        return self._frames[0]

    @property
    def Last(self) -> MockTextFrame:
        if not self._frames:
            raise IndexError("TextFrames collection is empty")
        return self._frames[-1]

    def __len__(self) -> int:
        return len(self._frames)

    def __iter__(self):
        return iter(self._frames)


class MockTextFrame:
    def __init__(
        self,
        frame_shape: MockShape,
        text_content: str = "",
        is_empty: bool = False,
    ):
        self._frame_shape = frame_shape
        self._text_content = text_content
        self._is_empty = is_empty
        self.Next: MockTextFrame | None = None
        self.Previous: MockTextFrame | None = None
        self._range = MockTextRange(text_content)
        self.Index: int = 1

    @property
    def FrameShape(self) -> MockShape:
        return self._frame_shape

    @property
    def Range(self) -> MockTextRange:
        return self._range

    @property
    def Empty(self) -> bool:
        if self._is_empty:
            return True
        return len(self._text_content) == 0

    @property
    def IsFirst(self) -> bool:
        return self.Previous is None

    @property
    def IsLast(self) -> bool:
        return self.Next is None

    def LinkTo(self, target_shape: MockShape) -> None:
        """Emulate native Text.Frame.LinkTo(Shape)."""
        if target_shape.Locked:
            raise RuntimeError("Cannot link to a locked shape")
        if target_shape.Type != 6 or target_shape.Text.Type != 1:
            raise RuntimeError("Target shape is not paragraph text")
        target_frame = target_shape.Text.Frame
        if not target_frame.IsFirst:
            raise RuntimeError("Target frame is not the first frame in its chain")
        if not target_frame.Empty:
            raise RuntimeError("Target frame must be empty before linking")
        if not self.IsLast:
            raise RuntimeError("Source frame must be the ending frame of its chain")

        # Wire up chain links
        self.Next = target_frame
        target_frame.Previous = self

        # Re-build shared chain
        current: MockTextFrame | None = self
        while current.Previous is not None:
            current = current.Previous
        first_frame = current

        chain: list[MockTextFrame] = []
        curr: MockTextFrame | None = first_frame
        idx = 1
        while curr is not None:
            curr.Index = idx
            idx += 1
            chain.append(curr)
            curr = curr.Next

        # Update shared text collection and story
        shared_frames = MockTextFrames(chain)
        shared_story = first_frame.FrameShape.Text.Story
        for f in chain:
            f.FrameShape.Text.Frames = shared_frames
            f.FrameShape.Text.Story = shared_story
            f.FrameShape.Text.FramesInLink = len(chain)

    def UnLink(self) -> None:
        """Emulate native Text.Frame.UnLink()."""
        # Check if frame is in a chain
        if self.Previous is None and self.Next is None:
            # Standalone frame: UnLink is a no-op in CorelDRAW or returns directly
            return

        prev_frame = self.Previous
        next_frame = self.Next

        # Sever this frame's links
        if prev_frame is not None:
            prev_frame.Next = next_frame
        if next_frame is not None:
            next_frame.Previous = prev_frame

        self.Previous = None
        self.Next = None
        self.Index = 1

        # This unlinked frame becomes a standalone frame
        isolated_frames = MockTextFrames([self])
        self.FrameShape.Text.Frames = isolated_frames
        self.FrameShape.Text.FramesInLink = 1
        # In native Corel, unlinked frame gets its own story with preserved range content
        self.FrameShape.Text.Story = MockStory(self._text_content)

        # Update remaining chain if any
        remaining_start = prev_frame or next_frame
        if remaining_start is not None:
            curr: MockTextFrame | None = remaining_start
            while curr.Previous is not None:
                curr = curr.Previous
            chain: list[MockTextFrame] = []
            idx = 1
            while curr is not None:
                curr.Index = idx
                idx += 1
                chain.append(curr)
                curr = curr.Next
            rem_frames = MockTextFrames(chain)
            for f in chain:
                f.FrameShape.Text.Frames = rem_frames
                f.FrameShape.Text.FramesInLink = len(chain)


class MockText:
    def __init__(
        self,
        frame_shape: MockShape,
        text_type: int = 1,  # 1 = cdrParagraphText, 0 = cdrArtisticText
        content: str = "",
        overflow: bool = False,
    ):
        self.Type = text_type
        self.IsArtisticText = (text_type == 0)
        self.Story = MockStory(content)
        self.Overflow = overflow
        self.Frame = MockTextFrame(frame_shape, text_content=content, is_empty=(len(content) == 0))
        self.Frames = MockTextFrames([self.Frame])
        self.FramesInLink = 1


class MockShape:
    def __init__(
        self,
        static_id: int | str,
        name: str = "",
        shape_type: int = 6,  # 6 = cdrTextShape
        text_type: int = 1,   # 1 = cdrParagraphText
        content: str = "",
        locked: bool = False,
        overflow: bool = False,
    ):
        self.StaticID = str(static_id)
        self.Name = name or f"Shape_{static_id}"
        self.Type = shape_type
        self.Locked = locked
        if shape_type == 6:
            self.Text = MockText(self, text_type=text_type, content=content, overflow=overflow)
        else:
            self.Text = None


def make_chain(contents: list[str], start_id: int = 100) -> list[MockShape]:
    """Create a linked chain of paragraph text shapes."""
    shapes = []
    for i, text in enumerate(contents):
        s = MockShape(static_id=start_id + i, name=f"Frame_{i+1}", content=text)
        shapes.append(s)

    frames = [s.Text.Frame for s in shapes]
    for i in range(len(frames) - 1):
        frames[i].Next = frames[i + 1]
        frames[i + 1].Previous = frames[i]

    for idx, f in enumerate(frames, start=1):
        f.Index = idx

    full_text = "".join(contents)
    story = MockStory(full_text)
    tf_collection = MockTextFrames(frames)
    for s in shapes:
        s.Text.Frames = tf_collection
        s.Text.Story = story
        s.Text.FramesInLink = len(frames)

    return shapes


# ---------------------------------------------------------------------------
# 1. Pydantic Model Validation Tests
# ---------------------------------------------------------------------------
def test_link_frames_model_valid():
    op = LinkFrames(shape_id="101", target_shape_id="102")
    assert op.op == "text.link_frames"
    assert op.shape_id == "101"
    assert op.target_shape_id == "102"


def test_link_frames_model_requires_one_canonical_destination_field():
    op=LinkFrames(target="source_frame",target_shape_id="dest_frame")
    assert op.target_shape_id=="dest_frame"
    with pytest.raises(ValueError):
        LinkFrames(target="source_frame",next_shape_id="dest_frame")

def test_link_frames_model_missing_target_shape():
    with pytest.raises(ValueError, match="target_shape_id"):
        LinkFrames(shape_id="101")


def test_link_frames_model_missing_source_target():
    with pytest.raises(ValueError, match="nonempty shape_id or target"):
        LinkFrames(target_shape_id="102")


def test_link_frames_model_extra_fields_forbidden():
    with pytest.raises(ValueError):
        LinkFrames(shape_id="101", target_shape_id="102", extra_field="bad")


def test_unlink_frame_model_valid():
    op = UnlinkFrame(shape_id="101")
    assert op.op == "text.unlink_frame"
    assert op.shape_id == "101"

    op2 = UnlinkFrame(target="Frame1")
    assert op2.target == "Frame1"


def test_unlink_frame_model_missing_target():
    with pytest.raises(ValueError, match="nonempty shape_id or target"):
        UnlinkFrame()


def test_unlink_frame_model_extra_fields_forbidden():
    with pytest.raises(ValueError):
        UnlinkFrame(shape_id="101", extra_attr=123)


def test_operation_registry_and_names():
    assert LinkFrames in TEXT_FLOW_OPERATIONS
    assert UnlinkFrame in TEXT_FLOW_OPERATIONS
    assert "text.link_frames" in TEXT_FLOW_OP_NAMES
    assert "text.unlink_frame" in TEXT_FLOW_OP_NAMES


# ---------------------------------------------------------------------------
# 2. Preflight Validation Tests
# ---------------------------------------------------------------------------
def test_preflight_link_frames_success():
    s1 = MockShape(static_id="101", content="Paragraph text overflowing...")
    s2 = MockShape(static_id="102", content="")
    op = LinkFrames(shape_id="101", target_shape_id="102")
    info = preflight_link_frames(s1, s2, op)
    assert info["valid"] is True
    assert info["source_shape_id"] == "101"
    assert info["target_shape_id"] == "102"
    assert info["source_is_last"] is True
    assert info["target_is_first"] is True
    assert info["target_is_empty"] is True


def test_preflight_link_frames_reject_source_locked():
    s1 = MockShape(static_id="101", content="Hello", locked=True)
    s2 = MockShape(static_id="102", content="")
    with pytest.raises(ValueError, match="LOCKED_SHAPE.*Source"):
        preflight_link_frames(s1, s2)


def test_preflight_link_frames_reject_target_locked():
    s1 = MockShape(static_id="101", content="Hello")
    s2 = MockShape(static_id="102", content="", locked=True)
    with pytest.raises(ValueError, match="LOCKED_SHAPE.*Target"):
        preflight_link_frames(s1, s2)


def test_preflight_link_frames_reject_non_text_shape():
    s1 = MockShape(static_id="101", shape_type=1)  # rectangle
    s2 = MockShape(static_id="102", content="")
    with pytest.raises(ValueError, match="NON_PARAGRAPH_TEXT.*Source"):
        preflight_link_frames(s1, s2)

    s3 = MockShape(static_id="103", content="Valid text")
    s4 = MockShape(static_id="104", shape_type=2)  # ellipse
    with pytest.raises(ValueError, match="NON_PARAGRAPH_TEXT.*Target"):
        preflight_link_frames(s3, s4)


def test_preflight_link_frames_reject_artistic_text():
    s1 = MockShape(static_id="101", text_type=0, content="Artistic")  # 0 = artistic
    s2 = MockShape(static_id="102", content="")
    with pytest.raises(ValueError, match="ARTISTIC_TEXT_REJECTED.*Source"):
        preflight_link_frames(s1, s2)

    s3 = MockShape(static_id="103", text_type=1, content="Paragraph")
    s4 = MockShape(static_id="104", text_type=0, content="")
    with pytest.raises(ValueError, match="ARTISTIC_TEXT_REJECTED.*Target"):
        preflight_link_frames(s3, s4)


def test_preflight_link_frames_reject_self_cycle():
    s1 = MockShape(static_id="101", content="Hello")
    with pytest.raises(ValueError, match="CYCLE_DETECTED"):
        preflight_link_frames(s1, s1)


def test_preflight_link_frames_reject_target_already_in_source_chain():
    chain = make_chain(["Para 1", "Para 2", ""])
    # Chain is 100 -> 101 -> 102. Trying to link 102 to 100 or 101
    with pytest.raises(ValueError, match="CYCLE_DETECTED|ALREADY_IN_CHAIN"):
        preflight_link_frames(chain[2], chain[0])


def test_preflight_link_frames_reject_source_not_ending():
    chain = make_chain(["Para 1", "Para 2"])
    s_empty = MockShape(static_id="200", content="")
    # chain[0] is not ending (Next points to chain[1])
    with pytest.raises(ValueError, match="NOT_ENDING_FRAME"):
        preflight_link_frames(chain[0], s_empty)


def test_preflight_link_frames_reject_target_not_first():
    s1 = MockShape(static_id="99", content="Source")
    chain = make_chain(["", ""])
    # chain[1] is not first
    with pytest.raises(ValueError, match="NOT_FIRST_FRAME"):
        preflight_link_frames(s1, chain[1])


def test_preflight_link_frames_reject_target_nonempty():
    s1 = MockShape(static_id="101", content="Source")
    s2 = MockShape(static_id="102", content="Already contains text!")
    with pytest.raises(ValueError, match="NONEMPTY_DESTINATION"):
        preflight_link_frames(s1, s2)


def test_preflight_link_frames_reject_target_foreign_chain():
    s1 = MockShape(static_id="101", content="Source")
    chain = make_chain(["", "Other"])
    # chain[0] is first, but it is already part of a multi-frame foreign chain
    with pytest.raises(ValueError, match="FOREIGN_CHAIN_TARGET"):
        preflight_link_frames(s1, chain[0])


def test_preflight_unlink_frame_success():
    chain = make_chain(["Part 1", "Part 2", "Part 3"])
    info = preflight_unlink_frame(chain[1])
    assert info["valid"] is True
    assert info["shape_id"] == "101"
    assert info["chain_length"] == 3
    assert info["frame_index"] == 2
    assert info["is_first"] is False
    assert info["is_last"] is False


def test_preflight_unlink_frame_reject_locked():
    s = MockShape(static_id="101", content="Hello", locked=True)
    with pytest.raises(ValueError, match="LOCKED_SHAPE"):
        preflight_unlink_frame(s)


def test_preflight_unlink_frame_reject_non_paragraph():
    s = MockShape(static_id="101", shape_type=1)  # rect
    with pytest.raises(ValueError, match="NON_PARAGRAPH_TEXT"):
        preflight_unlink_frame(s)

    s2 = MockShape(static_id="102", text_type=0, content="Artistic")
    with pytest.raises(ValueError, match="ARTISTIC_TEXT_REJECTED"):
        preflight_unlink_frame(s2)


def test_preflight_unlink_frame_reject_standalone_noop():
    s = MockShape(static_id="101", content="Single standalone frame")
    with pytest.raises(ValueError, match="STANDALONE_NOOP"):
        preflight_unlink_frame(s)


# ---------------------------------------------------------------------------
# 3. State Readback Tests
# ---------------------------------------------------------------------------
def test_read_text_flow_state_standalone():
    s = MockShape(static_id="101", content="Sample content", overflow=True)
    state = read_text_flow_state(s)
    assert state["shape_id"] == "101"
    assert state["text_type"] == "paragraph"
    assert state["frame_index"] == 1
    assert state["chain_length"] == 1
    assert state["is_first"] is True
    assert state["is_last"] is True
    assert state["is_empty"] is False
    assert state["has_next"] is False
    assert state["has_previous"] is False
    assert state["next_shape_id"] is None
    assert state["previous_shape_id"] is None
    assert state["chain_shape_ids"] == ["101"]
    assert state["overflow"] is True
    assert state["frame_text"] == "Sample content"
    assert state["story_text"] == "Sample content"


def test_read_text_flow_state_chain():
    chain = make_chain(["Text A ", "Text B ", "Text C"])
    middle_state = read_text_flow_state(chain[1])
    assert middle_state["shape_id"] == "101"
    assert middle_state["frame_index"] == 2
    assert middle_state["chain_length"] == 3
    assert middle_state["is_first"] is False
    assert middle_state["is_last"] is False
    assert middle_state["has_next"] is True
    assert middle_state["has_previous"] is True
    assert middle_state["next_shape_id"] == "102"
    assert middle_state["previous_shape_id"] == "100"
    assert middle_state["chain_shape_ids"] == ["100", "101", "102"]
    assert middle_state["frame_text"] == "Text B "
    assert middle_state["story_text"] == "Text A Text B Text C"


def test_read_text_flow_state_with_callbacks():
    s = MockShape(static_id="101", content="Hello callback")
    story_cb_called = []
    runs_cb_called = []

    def mock_read_story(shape):
        story_cb_called.append(shape.StaticID)
        return "Custom story text from callback"

    def mock_read_runs(shape):
        runs_cb_called.append(shape.StaticID)
        return [{"Start": 0, "Length": 14, "Text": "Hello callback"}]

    state = read_text_flow_state(s, read_story=mock_read_story, read_runs=mock_read_runs)
    assert story_cb_called == ["101"]
    assert runs_cb_called == ["101"]
    assert state["story_text"] == "Custom story text from callback"
    assert state["text_runs"] == [{"Start": 0, "Length": 14, "Text": "Hello callback"}]


# ---------------------------------------------------------------------------
# 4. Apply & Verification: text.link_frames
# ---------------------------------------------------------------------------
def test_apply_link_frames_two_standalone():
    s1 = MockShape(static_id="101", content="First frame story content.", overflow=True)
    s2 = MockShape(static_id="102", content="", overflow=False)

    op = LinkFrames(shape_id="101", target_shape_id="102")
    receipt = apply_link_frames(s1, s2, op=op)

    assert receipt["op"] == "text.link_frames"
    assert receipt["source_shape_id"] == "101"
    assert receipt["target_shape_id"] == "102"
    assert receipt["before_chain_length"] == 1
    assert receipt["after_chain_length"] == 2
    assert receipt["chain_shape_ids"] == ["101", "102"]
    assert receipt["story_text_preserved"] is True
    assert s1.Text.Frame.Next is s2.Text.Frame
    assert s2.Text.Frame.Previous is s1.Text.Frame


def test_apply_link_frames_extend_chain():
    chain = make_chain(["Part 1 ", "Part 2 "], start_id=10)
    s3 = MockShape(static_id="12", content="")

    op = LinkFrames(shape_id="11", target_shape_id="12")
    receipt = apply_link_frames(chain[1], s3, op=op)

    assert receipt["before_chain_length"] == 2
    assert receipt["after_chain_length"] == 3
    assert receipt["chain_shape_ids"] == ["10", "11", "12"]
    assert receipt["story_text"] == "Part 1 Part 2 "


def test_verify_link_frames_detects_no_op():
    before = {
        "shape_id": "101",
        "chain_length": 1,
        "chain_shape_ids": ["101"],
        "next_shape_id": None,
        "story_text": "Same text",
    }
    after = deepcopy(before)
    op = LinkFrames(shape_id="101", target_shape_id="102")
    with pytest.raises(RuntimeError, match="NO_OP_FAILED"):
        verify_link_frames(before, after, op)


def test_verify_link_frames_detects_lost_text():
    before = {
        "shape_id": "101",
        "chain_length": 1,
        "chain_shape_ids": ["101"],
        "next_shape_id": None,
        "story_text": "Original text before link",
    }
    after = {
        "shape_id": "101",
        "chain_length": 2,
        "chain_shape_ids": ["101", "102"],
        "next_shape_id": "102",
        "story_text": "Corrupted shorter",
    }
    op = LinkFrames(shape_id="101", target_shape_id="102")
    with pytest.raises(RuntimeError, match="TEXT_PRESERVATION_FAILED"):
        verify_link_frames(before, after, op)


def test_verify_link_frames_detects_incorrect_chain_order():
    before = {
        "shape_id": "101",
        "chain_length": 1,
        "chain_shape_ids": ["101"],
        "next_shape_id": None,
        "story_text": "Full text",
    }
    after = {
        "shape_id": "101",
        "chain_length": 2,
        "chain_shape_ids": ["102", "101"],  # wrong order
        "next_shape_id": "102",
        "story_text": "Full text",
    }
    op = LinkFrames(shape_id="101", target_shape_id="102")
    with pytest.raises(RuntimeError, match="TOPOLOGY_FAILED"):
        verify_link_frames(before, after, op)


# ---------------------------------------------------------------------------
# 5. Apply & Verification: text.unlink_frame
# ---------------------------------------------------------------------------
def test_detach_interval_keeps_all_native_rich_attributes():
    from core.text_flow import slice_runs
    rows=[{'Start':0,'Length':2,'Text':'甲A','Font':'SimSun','native_styles':{'character':{'fill':{'primaryColor':'spot ink'},'latin':{'script':'2'}}}},
          {'Start':2,'Length':2,'Text':'B乙','Font':'Arial','native_styles':{'character':{'angle':'15'}}}]
    source=deepcopy(rows)
    cut=slice_runs(rows,1,3)
    assert cut==[{**rows[0],'Start':0,'Length':1,'Text':'A'},{**rows[1],'Start':1,'Length':1,'Text':'B'}]
    assert rows==source
    cut[0]['Font']='wrong'
    assert cut!=slice_runs(rows,1,3)

def test_detach_utf16_ranges_cover_astral_text_and_overflow():
    from core.text_flow import slice_runs
    rows=[{'Start':0,'Length':5,'Text':'A😀B\r','Position':0}]
    assert slice_runs(rows,1,3)==[{'Start':0,'Length':2,'Text':'😀','Position':0}]
    assert slice_runs(rows,3,5)==[{'Start':0,'Length':2,'Text':'B\r','Position':0}]
    with pytest.raises(UnicodeDecodeError):slice_runs(rows,2,3)

@pytest.mark.parametrize('start,count',[(0,2),(2,2),(4,2)])
def test_head_middle_and_tail_text_allocation_preserves_the_exact_story(start,count):
    from core.text_flow import _utf16_slice,slice_runs
    text='甲A乙B丙C'
    rows=[{'Start':0,'Length':len(text),'Text':text,'Position':0}]
    cut=slice_runs(rows,start,start+count)
    prefix=slice_runs(rows,0,start);suffix=slice_runs(rows,start+count,len(text))
    assert ''.join(r['Text'] for r in prefix+cut+suffix)==text
    assert _utf16_slice(text,0,start)+_utf16_slice(text,start,start+count)+_utf16_slice(text,start+count,len(text))==text

def test_verify_unlink_frame_detects_no_op():
    before = {
        "shape_id": "51",
        "chain_length": 3,
        "chain_shape_ids": ["50", "51", "52"],
        "is_first": False,
        "is_last": False,
    }
    after = deepcopy(before)
    op = UnlinkFrame(shape_id="51")
    with pytest.raises(RuntimeError, match="NO_OP_FAILED"):
        verify_unlink_frame(before, after, op)


def test_verify_unlink_frame_detects_failed_isolation():
    before = {
        "shape_id": "51",
        "chain_length": 3,
        "chain_shape_ids": ["50", "51", "52"],
        "is_first": False,
        "is_last": False,
    }
    after = {
        "shape_id": "51",
        "chain_length": 2,  # Still chained!
        "chain_shape_ids": ["51", "52"],
        "is_first": True,
        "is_last": False,
    }
    op = UnlinkFrame(shape_id="51")
    with pytest.raises(RuntimeError, match="TOPOLOGY_FAILED"):
        verify_unlink_frame(before, after, op)


# ---------------------------------------------------------------------------
# 6. Edge Cases & Robustness Tests
# ---------------------------------------------------------------------------
def test_apply_link_frames_with_dict_op():
    s1 = MockShape(static_id="301", content="Text 1")
    s2 = MockShape(static_id="302", content="")
    raw_op = {"op": "text.link_frames", "target_shape_id": "302"}
    receipt = apply_link_frames(s1, s2, op=raw_op)
    assert receipt["after_chain_length"] == 2
    assert receipt["chain_shape_ids"] == ["301", "302"]


def test_locked_peer_prevents_detach_before_any_native_mutation():
    chain=make_chain(["Part A","Part B"],start_id=400)
    chain[1].Locked=True
    with pytest.raises(ValueError,match='LOCKED_SHAPE'):
        preflight_unlink_frame(chain[0])

def test_read_chain_shape_ids_rejects_failed_native_collection():
    s1 = MockShape(static_id="501", content="Frame 1")
    s2 = MockShape(static_id="502", content="Frame 2")
    # A failed native collection must not become a partial protection snapshot.
    s1.Text.Frames = None
    s2.Text.Frames = None
    s1.Text.Frame.Next = s2.Text.Frame
    s2.Text.Frame.Previous = s1.Text.Frame
    from core.text_flow import _get_chain_shape_ids
    with pytest.raises(RuntimeError,match='TEXT_FLOW_READBACK_FAILED'):
        _get_chain_shape_ids(s2)


def test_link_verifier_rejects_added_text_and_whitespace_destination():
    before={'shape_id':'101','chain_length':1,'chain_shape_ids':['101'],'next_shape_id':None,'story_text':'Original'}
    after={**before,'chain_length':2,'chain_shape_ids':['101','102'],'next_shape_id':'102','story_text':'Original unexpected suffix'}
    with pytest.raises(RuntimeError,match='TEXT_PRESERVATION_FAILED'):
        verify_link_frames(before,after,LinkFrames(shape_id='101',target_shape_id='102'))
    with pytest.raises(ValueError,match='NONEMPTY_DESTINATION'):
        preflight_link_frames(MockShape(static_id='101',content='Original'),MockShape(static_id='102',content='   '))


def test_text_run_readback_errors_remain_visible():
    shape=MockShape(static_id='101',content='Original')
    def failed(_):raise RuntimeError('native formatting unavailable')
    with pytest.raises(RuntimeError,match='native formatting unavailable'):
        read_text_flow_state(shape,read_runs=failed)


# ---------------------------------------------------------------------------
# Standalone Runner for Environments where Direct Pytest Discovery is Bounded
# ---------------------------------------------------------------------------
def run_all_tests() -> dict[str, Any]:
    """Execute all test_* functions in this module and return a receipt."""
    import inspect
    current_module = sys.modules[__name__]
    test_funcs = [
        (name, func)
        for name, func in inspect.getmembers(current_module, inspect.isfunction)
        if name.startswith("test_")
    ]

    results = {"total": len(test_funcs), "passed": 0, "failed": 0, "failures": []}
    for name, func in sorted(test_funcs, key=lambda x: x[0]):
        try:
            func()
            results["passed"] += 1
        except Exception as e:
            results["failed"] += 1
            results["failures"].append({"test": name, "error": f"{type(e).__name__}: {e}"})

    return results


if __name__ == "__main__":
    summary = run_all_tests()
    print(f"Test Run Summary: {summary['passed']}/{summary['total']} passed, {summary['failed']} failed")
    if summary["failed"] > 0:
        for f in summary["failures"]:
            print(f"FAILED: {f['test']} -> {f['error']}")
        sys.exit(1)
    sys.exit(0)
