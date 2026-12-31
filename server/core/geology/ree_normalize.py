"""Sample normalization, batched matrices and anomalies."""
from __future__ import annotations

import math
import numpy as np
from .models import SampleGeochem
from .ree_registry import ReferenceModelRegistry, unit_conversion_factor
from collections.abc import Mapping


def normalize_sample(
    sample: SampleGeochem,
    reference_model_name: str = "Chondrite_MS95",
) -> dict[str, float | None]:
    """Normalize sample analytes against a reference model.

    Preserves missing and censored analytes as None; strictly avoids fake log values.
    """
    ref = ReferenceModelRegistry.get(reference_model_name)
    ref_comp: dict[str, float] = ref["composition"]
    target_unit: str = ref["unit"]

    normalized: dict[str, float | None] = {}
    for elem, ref_val in ref_comp.items():
        if elem not in sample.analytes:
            normalized[elem] = None
            continue
        analyte = sample.analytes[elem]
        if not analyte.is_valid_positive():
            # Preserved as None to prevent invalid logarithmic distortion
            normalized[elem] = None
        else:
            factor = unit_conversion_factor(analyte.unit or sample.unit, target_unit)
            ratio = analyte.value * factor / ref_val
            if not math.isfinite(ratio) or ratio <= 0:
                raise ValueError(f"Normalized {elem} for {sample.sample_id} is outside the finite positive range")
            normalized[elem] = ratio

    return normalized


def calculate_geochem_anomalies(
    normalized: Mapping[str, float | None],
) -> dict[str, float | None]:
    """Return None for missing, invalid or unrepresentable ratios, never a false zero."""
    def positive(value):
        if isinstance(value, bool):
            raise ValueError("Boolean is not a normalized concentration")
        return value is not None and math.isfinite(value) and value > 0

    def anomaly(element, left, right):
        value, a, b = (normalized.get(key) for key in (element, left, right))
        if not all(positive(v) for v in (value, a, b)):
            return None
        try:
            ratio = math.exp(math.log(value) - 0.5 * (math.log(a) + math.log(b)))
        except OverflowError:
            return None
        return ratio if positive(ratio) else None

    la, yb = normalized.get("La"), normalized.get("Yb")
    fractionation = la / yb if positive(la) and positive(yb) else None
    return {
        "eu_anomaly": anomaly("Eu", "Sm", "Gd"),
        "ce_anomaly": anomaly("Ce", "La", "Pr"),
        "la_yb_n": fractionation if positive(fractionation) else None,
    }


# Convenient aliases
calculate_anomalies = calculate_geochem_anomalies


def _normalized_matrix(samples, ref):
    """Build one dense sample/element matrix. NaN marks unmeasured cells only."""
    elements = ref["element_order"]
    if isinstance(samples, np.ndarray):
        values = _numeric_samples(samples, elements)
        concentrations = np.where(values > 0, values, np.nan)
    else:
        concentrations = _concentrations(samples, ref)
    reference = np.asarray([ref["composition"][e] for e in elements], dtype=float)
    with np.errstate(over="ignore", under="ignore"):
        concentrations /= reference
    invalid = np.isinf(concentrations) | (concentrations <= 0)
    if invalid.any():
        i, j = np.argwhere(invalid)[0]
        identity = i if isinstance(samples, np.ndarray) else samples[i].sample_id
        raise ValueError(f"Normalized {elements[j]} for {identity} is outside the finite positive range")
    return concentrations


def _numeric_samples(matrix, elements):
    if matrix.ndim != 2 or matrix.shape[1] != len(elements) or matrix.dtype.kind not in "fiu":
        raise ValueError("Use a numeric sample matrix in reference element order, without booleans")
    return np.asarray(matrix, dtype=float)


def _concentrations(samples, ref):
    elements = ref["element_order"]
    target = ref["unit"]
    factors = {target: 1.0}
    rows = []
    for sample in samples:
        row = []
        get = sample.analytes.get
        for element in elements:
            assay = get(element)
            if assay is not None and isinstance(assay.value, bool):
                raise ValueError("Boolean is not an assay concentration")
            if assay is None or not assay.is_valid_positive():
                row.append(math.nan)
                continue
            unit = assay.unit or sample.unit
            if unit not in factors:
                factors[unit] = unit_conversion_factor(unit, target)
            row.append(assay.value * factors[unit])
        rows.append(row)
    return np.asarray(rows, dtype=float).reshape(-1, len(elements))


def _records(matrix, elements):
    """Detach JSON-compatible dictionaries, restoring missing values to None."""
    data = matrix.astype(object)
    data[~np.isfinite(matrix)] = None
    return [dict(zip(elements, row)) for row in data.tolist()]


def normalize_samples_batch(
    samples: list[SampleGeochem] | np.ndarray, reference_model_name: str = "Chondrite_MS95",
) -> list[dict[str, float | None]] | np.ndarray:
    """Normalize samples or an M×E matrix in reference order and units.

    Sample objects yield dictionaries with None for missing values. Numeric
    arrays yield a separate matrix with NaN for missing or nonpositive assays.
    """
    if not isinstance(samples, np.ndarray) and not samples:
        return []
    ref = ReferenceModelRegistry.get(reference_model_name)
    matrix = _normalized_matrix(samples, ref)
    return matrix if isinstance(samples, np.ndarray) else _records(matrix, ref["element_order"])


_ANOMALY_ELEMENTS = ("Eu", "Sm", "Gd", "Ce", "La", "Pr", "Yb")
_ANOMALIES = ("eu_anomaly", "ce_anomaly", "la_yb_n")


def _anomaly_columns(matrix, columns):
    missing = np.full(len(matrix), np.nan)
    return np.column_stack([matrix[:, columns[e]] if e in columns else missing for e in _ANOMALY_ELEMENTS])


def _anomaly_matrix(values):
    # Sanitize before taking logs: negative pairs must never cancel each other.
    values = np.where(np.isfinite(values) & (values > 0), values, np.nan)
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        eu, sm, gd, ce, la, pr = np.log(values[:, :6]).T
        result = np.column_stack((
            np.exp(eu - 0.5 * (sm + gd)),
            np.exp(ce - 0.5 * (la + pr)),
            values[:, 4] / values[:, 6],
        ))
    result[~np.isfinite(result) | (result <= 0)] = np.nan
    return result


def calculate_geochem_anomalies_batch(
    normalized: list[Mapping[str, float | None]] | np.ndarray, reference_model_name: str = "Chondrite_MS95",
) -> list[dict[str, float | None]] | np.ndarray:
    """Evaluate Eu/Eu*, Ce/Ce* and La/Yb in order, preserving the input representation."""
    if isinstance(normalized, np.ndarray):
        elements = ReferenceModelRegistry.get(reference_model_name)["element_order"]
        matrix = _numeric_samples(normalized, elements)
        return _anomaly_matrix(_anomaly_columns(matrix, {e: i for i, e in enumerate(elements)}))
    rows = [[row.get(e) for e in _ANOMALY_ELEMENTS] for row in normalized]
    if not rows:
        return []
    if any(isinstance(v, (bool, np.bool_)) for row in rows for v in row):
        raise ValueError("Boolean is not a normalized concentration")
    return _records(_anomaly_matrix(np.asarray(rows, dtype=float)), _ANOMALIES)


def normalize_geochem_series(
    samples: list[SampleGeochem],
    reference_model_name: str = "Chondrite_MS95",
) -> list[dict[str, float | None]]:
    """Normalize a series of samples against the reference model."""
    return normalize_samples_batch(samples, reference_model_name)


# ---------------------------------------------------------------------------
# CorelDRAW Batch Plan Generation
# ---------------------------------------------------------------------------
