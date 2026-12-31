"""Immutable reference loading, registry and units."""
from __future__ import annotations

import json
import hashlib
import threading
import math
from pathlib import Path
from types import MappingProxyType
from typing import Any


REE_ORDER = ('La', 'Ce', 'Pr', 'Nd', 'Sm', 'Eu', 'Gd', 'Tb', 'Dy', 'Ho', 'Er', 'Tm', 'Yb', 'Lu')
SPIDER_ORDER = ('Cs', 'Rb', 'Ba', 'Th', 'U', 'Nb', 'Ta', 'K', 'La', 'Ce', 'Pb', 'Pr', 'Sr', 'Nd',
                'P', 'Sm', 'Zr', 'Hf', 'Eu', 'Ti', 'Gd', 'Tb', 'Dy', 'Y', 'Ho', 'Er', 'Tm', 'Yb', 'Lu')


def _reference(composition, order, source, unit, convention, **metadata):
    # Hash exactly the concentrations used for normalization, independent of file formatting.
    table = {element: composition[element] for element in order}
    encoded = json.dumps(table, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf8")
    return MappingProxyType({
        "source": source, "unit": unit, "description": convention, "convention": convention,
        "composition": MappingProxyType(table), "element_order": tuple(order),
        "composition_sha256": hashlib.sha256(encoded).hexdigest(), **metadata,
    })


def _load_references():
    raw = json.loads(Path(__file__).with_name("reference_compositions.json").read_text(encoding="utf8"))
    models = {}
    for name, info in raw["references"].items():
        order = SPIDER_ORDER if name in ("PM_SM89", "PM_SM89_Plotting") else REE_ORDER
        models[name] = _reference(info["composition"], order, info["reference"], info["unit"],
                                  info["convention"], provenance=info["source"], doi=info.get("doi"))
    return MappingProxyType(models)


class ReferenceModelRegistry:
    """Immutable snapshots, with detached mutable copies for callers and JSON export."""
    _lock = threading.RLock()
    _registry = _load_references()

    @classmethod
    def get(cls, name: str) -> dict[str, Any]:
        with cls._lock:
            if name not in cls._registry:
                available = ", ".join(cls._registry)
                raise KeyError(f"Unknown reference model '{name}'. Available models: {available}")
            ref = cls._registry[name]
        return {**ref, "composition": dict(ref["composition"]), "element_order": list(ref["element_order"])}

    @classmethod
    def register_custom(
        cls,
        name: str,
        composition: dict[str, float],
        source: str = "Custom / Main adapter",
        unit: str = "ppm",
        element_order: list[str] | None = None,
    ) -> None:
        """Register a separately named, explicitly sourced custom reference."""
        with cls._lock:
            if not name.strip() or name in cls._registry:
                raise ValueError('Choose a new reference name; existing models are immutable')
            if not source.strip() or not composition or any(
                isinstance(v, bool) or not math.isfinite(v) or v <= 0 for v in composition.values()
            ):
                raise ValueError('A reference needs a source and positive finite concentrations')
            unit_conversion_factor(unit, 'ppm')
            if element_order is not None and (len(element_order) != len(composition) or set(element_order) != set(composition)):
                raise ValueError('Element order must contain each reference element exactly once')
            ref = _reference(composition, element_order or list(composition), source, unit, f"{name} ({source})")
            cls._registry = MappingProxyType({**cls._registry, name: ref})


CHONDRITE_MS95 = CHONDRITE_MS95_REE = ReferenceModelRegistry._registry["Chondrite_MS95"]["composition"]
PM_SM89 = PM_SM89_SPIDER = ReferenceModelRegistry._registry["PM_SM89"]["composition"]
CHONDRITE_SM89 = ReferenceModelRegistry._registry["Chondrite_SM89"]["composition"]
CHONDRITE_BOYNTON84 = ReferenceModelRegistry._registry["Chondrite_Boynton84"]["composition"]
PM_SM89_PLOTTING = ReferenceModelRegistry._registry["PM_SM89_Plotting"]["composition"]


# ---------------------------------------------------------------------------
# Normalization & Anomaly Computations
# ---------------------------------------------------------------------------

def unit_conversion_factor(sample_unit: str, target_unit: str = "ppm") -> float:
    """Return multiplier to convert sample unit to reference unit (default ppm)."""
    factors={'ppm':1.0,'ppb':0.001,'wt%':10000.0,'%':10000.0,'wt_percent':10000.0}
    s,t=sample_unit.strip().lower(),target_unit.strip().lower()
    if s not in factors or t not in factors:
        raise ValueError(f"Unsupported unit conversion from '{sample_unit}' to '{target_unit}'")
    return factors[s]/factors[t]
