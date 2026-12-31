"""Windows checks apply before the first extension and after NFC normalization."""
import pytest

from core import data_merge as merge


@pytest.mark.parametrize("name", [
    "CON .foo", "COM1 .txt", "LPT1 .cdr", "Lpt²   .x", "CONIN$", "conout$", "conin$ .txt",
])
def test_reserved_devices_in_streaming_plan(name):
    with pytest.raises(merge.DataMergeError, match="reserved device|period or space"):
        merge.plan_csv_merge_streaming(
            f"value,file\nx,{name}\n", {"value": [{"page_index": 1, "target": "T"}]}, "file"
        )


@pytest.mark.parametrize("name", ["CONIN", "COM10", "CONSOLE .xtra"])
def test_device_prefix_is_not_a_device(name):
    assert merge._validate_and_normalize_filename(name, "file", 1, set()) == name + ".cdr"
