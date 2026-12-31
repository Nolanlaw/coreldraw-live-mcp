"""Geological input validation, planner loading and reference snapshots."""
from concurrent.futures import ThreadPoolExecutor
import math
from pathlib import Path
import subprocess
import sys
from textwrap import dedent
from threading import Barrier, RLock

import pytest

from core.geology.models import REESeriesConfig, RoseDiagramConfig, StereonetConfig, StratigraphicColumnConfig


@pytest.mark.parametrize("kind", ["ree", "spider"])
@pytest.mark.parametrize("field", ["plot_width_mm", "plot_height_mm", "origin_x", "origin_y", "log_min", "log_max"])
@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan])
def test_nonfinite_plot_fields_fail_at_construction(kind, field, value):
    with pytest.raises(ValueError, match="finite number|dimensions"):
        REESeriesConfig(diagram_type=kind, **{field: value})


@pytest.mark.parametrize("field", ["plot_width_mm", "plot_height_mm"])
def test_plot_extents_are_positive_but_origins_can_be_signed(field):
    assert REESeriesConfig(origin_x=-10, origin_y=0).origin_x == -10
    for value in (0, -1):
        with pytest.raises(ValueError, match="dimensions"):
            REESeriesConfig(**{field: value})


@pytest.mark.parametrize("config,fields", [
    (RoseDiagramConfig, ("origin_x", "origin_y", "radius_mm")),
    (StereonetConfig, ("origin_x", "origin_y", "radius_mm")),
    (StratigraphicColumnConfig, (
        "origin_x", "origin_y", "column_width_mm", "scale_mm_per_unit", "ruler_tick_interval",
        "header_height_mm", "page_width_mm", "page_height_mm", "margin_mm",
    )),
])
def test_other_planners_validate_dimensions_before_layout(config, fields):
    for field in fields:
        with pytest.raises(ValueError, match="finite"):
            config(**{field: math.inf})


def test_cold_package_and_rose_dispatch_only_load_required_modules():
    # Test collection in the parent interpreter has already loaded other planners.
    probe = dedent("""
        import sys
        import core.geology as geology

        def modules():
            return {name for name in sys.modules if name.startswith('core.geology.')}

        assert not modules(), modules()
        assert 'numpy' not in sys.modules
        assert 'build_ree_series_plan' in dir(geology)
        from tools.geology import build_plan
        assert not modules(), modules()

        plan = build_plan({'kind': 'rose', 'azimuths': [0, 45, 360]})
        assert plan.total_operations and plan.metadata['observation_count'] == 3
        assert 'core.geology.rose_diagram' in modules()
        assert not any(name.startswith(('core.geology.ree_', 'core.geology.column_',
                                        'core.geology.stratigraphic_column', 'core.geology.stereo'))
                       for name in modules()), modules()
        assert 'core.vendor.mplstereonet_math' not in sys.modules
        assert geology.build_rose_diagram_plan is sys.modules['core.geology.rose_diagram'].build_rose_diagram_plan
        assert geology.build_ree_series_plan is sys.modules['core.geology.ree_series'].build_ree_series_plan
    """)
    result = subprocess.run(
        [sys.executable, "-s", "-B", "-X", "utf8", "-c", probe],
        cwd=Path(__file__).resolve().parents[1] / "server",
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_reference_lookups_and_registration_hold_the_same_reentrant_lock(monkeypatch):
    from core.geology import ReferenceModelRegistry as registry, ree_registry, ree_series

    assert registry is ree_series.ReferenceModelRegistry is ree_registry.ReferenceModelRegistry
    lock = registry._lock
    assert isinstance(lock, type(RLock()))
    lookups = []

    class CheckedTable(dict):
        def __contains__(self, name):
            # Check ownership at the lookup itself, independent of thread scheduling.
            assert lock._is_owned()
            lookups.append(name)
            return super().__contains__(name)

    monkeypatch.setattr(registry, "_registry", CheckedTable(registry._registry))
    assert registry.get("Chondrite_MS95")["composition"]["La"] > 0
    registry.register_custom("laboratory", {"La": 2.0})
    assert set(lookups) == {"Chondrite_MS95", "laboratory"}
    with lock:
        assert ree_series.ReferenceModelRegistry.get("laboratory")["composition"] == {"La": 2.0}


def test_concurrent_registrations_publish_one_complete_snapshot_per_name(monkeypatch):
    from core.geology import ReferenceModelRegistry as registry

    initial = registry._registry
    monkeypatch.setattr(registry, "_registry", initial)
    barrier = Barrier(8, timeout=10)

    def register(i):
        name = f"concurrent-{i % 4}"
        barrier.wait()
        try:
            registry.register_custom(name, {"La": i, "Ce": 2 * i}, source=f"lab-{i}")
        except ValueError as exc:
            assert "existing models" in str(exc)
            return None
        return name, i

    with ThreadPoolExecutor(max_workers=8) as pool:
        winners = [row for row in pool.map(register, range(1, 9)) if row is not None]
    assert len(winners) == 4
    assert set(registry._registry) - set(initial) == {f"concurrent-{i}" for i in range(4)}
    for name, i in winners:
        ref = registry.get(name)
        assert ref["source"] == f"lab-{i}"
        assert ref["composition"] == {"La": i, "Ce": 2 * i}
        ref["composition"].clear()
        assert registry.get(name)["composition"]["La"] == i
