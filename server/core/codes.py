"""Machine-readable code symbol models and pure geometry calculations.

Supports QR Code, Code 128, EAN-13, and Code 39.
No SVG/raster/native operations or side effects.
Contiguous black modules on a row are grouped into rectangles.
Main turns returned rectangles into compound native curve paths.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
from typing import Any, Literal
from pydantic import Field, model_validator

try:
    from core.contract_base import Model
except ImportError:
    from server.core.contract_base import Model

VALID_CODE39_CHARS = frozenset("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-. $/+%")


class CodeSymbol(Model):
    """Typed specification for generating standard machine-readable code symbols."""

    op: Literal["shape.create_code"] = "shape.create_code"
    kind: Literal["qrcode", "code128", "ean13", "code39"]
    name: str = Field(min_length=1, description="Nonempty name for the code symbol")
    layer: str = Field(default="", description="Target layer name in document; default empty")
    data: str = Field(
        min_length=1,
        max_length=4096,
        description="Data to encode; nonempty, max 4096 Unicode code points",
    )
    x: float = Field(description="Page top-left x in mm")
    y: float = Field(description="Page top-left y in mm")
    module_width_mm: float = Field(default=0.35, gt=0, description="Module width in mm, finite > 0")
    bar_height_mm: float = Field(
        default=15.0,
        gt=0,
        description="Bar height in mm for 1D barcodes; ignored for QR codes where modules are square",
    )
    quiet_zone_modules: int = Field(
        default=10,
        ge=0,
        le=100,
        description="Quiet zone margin in modules; QR >= 4, 1D >= 10",
    )
    error_correction: Literal["L", "M", "Q", "H"] = Field(
        default="M",
        description="QR error correction level; only valid for kind='qrcode'",
    )
    code39_checksum: bool = Field(
        default=False,
        description="Whether to append checksum for Code 39; only valid for kind='code39'",
    )

    @model_validator(mode="after")
    def validate_code_symbol(self) -> "CodeSymbol":
        if self.kind == "qrcode":
            if self.quiet_zone_modules < 4:
                raise ValueError(
                    f"QR code quiet_zone_modules must be at least 4, got {self.quiet_zone_modules}"
                )
            if self.code39_checksum:
                raise ValueError("code39_checksum is only supported for kind='code39'")
        else:
            if self.quiet_zone_modules < 10:
                raise ValueError(
                    f"{self.kind} quiet_zone_modules must be at least 10, got {self.quiet_zone_modules}"
                )
            # Typed operations are normalized to dictionaries and validated
            # again before native execution. Their default M must round-trip.
            if self.error_correction != "M":
                raise ValueError(
                    f"error_correction is only supported for kind='qrcode', not for {self.kind!r}"
                )
            if self.kind != "code39" and self.code39_checksum:
                raise ValueError(
                    f"code39_checksum is only supported for kind='code39', not for {self.kind!r}"
                )

        if self.kind == "ean13":
            if not self.data.isascii() or not self.data.isdigit():
                raise ValueError(f"EAN-13 data must contain only numeric digits, got {self.data!r}")
            if len(self.data) not in (12, 13):
                raise ValueError(
                    f"EAN-13 data must be 12 or 13 digits, got length {len(self.data)}"
                )
        elif self.kind == "code39":
            invalid = [c for c in self.data if c not in VALID_CODE39_CHARS]
            if invalid:
                raise ValueError(
                    f"Code 39 data contains invalid characters (lowercase or unsupported symbols): {invalid!r}"
                )
            if len(self.data) > 128:
                raise ValueError(
                    f"Code 39 data length exceeds maximum of 128 characters: {len(self.data)}"
                )
        elif self.kind == "code128":
            if len(self.data) > 128:
                raise ValueError(
                    f"Code 128 data length exceeds maximum of 128 characters: {len(self.data)}"
                )
            try:
                self.data.encode("ascii")
            except UnicodeEncodeError as e:
                raise ValueError(f"Code 128 data contains non-ASCII characters: {e}")

        return self


def code_geometry(op: dict[str, Any] | CodeSymbol) -> dict[str, Any]:
    """Calculate machine-readable code symbol geometry and black rectangles.

    Args:
        op: A CodeSymbol model instance or raw dictionary matching CodeSymbol.

    Returns:
        A dictionary containing:
            kind: Symbol kind ('qrcode', 'code128', 'ean13', 'code39')
            encoded_data: Canonical encoded data string
            matrix_size: [columns, rows]
            module_width_mm: Physical module width in mm
            width_mm: Total width in mm including quiet zones
            height_mm: Total height in mm (square for QR, bar_height_mm for 1D)
            quiet_zone_modules: Applied quiet zone margin in modules
            black_rectangles: List of [x_mm, y_mm, width_mm, height_mm] in page coordinates
            encoding_source: {"package": str, "version": str}
            pattern_sha256: Hex digest of canonical binary module pattern
    """
    if isinstance(op, dict):
        symbol = CodeSymbol.model_validate(op)
    elif isinstance(op, CodeSymbol):
        symbol = op
    else:
        raise TypeError(f"op must be dict or CodeSymbol, got {type(op).__name__}")

    if symbol.kind == "qrcode":
        return _generate_qr_geometry(symbol)
    return _generate_1d_geometry(symbol)


def _generate_qr_geometry(symbol: CodeSymbol) -> dict[str, Any]:
    try:
        import qrcode
        import qrcode.constants
    except ImportError as e:
        raise ImportError(
            "qrcode package is required for QR code generation. Install it with: pip install qrcode[pil]"
        ) from e

    try:
        pkg_version = importlib.metadata.version("qrcode")
    except Exception:
        pkg_version = getattr(qrcode, "__version__", "unknown")

    ec_map = {
        "L": qrcode.constants.ERROR_CORRECT_L,
        "M": qrcode.constants.ERROR_CORRECT_M,
        "Q": qrcode.constants.ERROR_CORRECT_Q,
        "H": qrcode.constants.ERROR_CORRECT_H,
    }

    qr = qrcode.QRCode(
        version=None,
        error_correction=ec_map[symbol.error_correction],
        box_size=1,
        border=symbol.quiet_zone_modules,
    )
    qr.add_data(symbol.data.encode("utf-8"))
    try:
        qr.make(fit=True)
    except Exception as e:
        raise ValueError(f"QR code capacity exceeded or failed to encode: {e}") from e

    matrix = qr.get_matrix()
    rows = len(matrix)
    cols = len(matrix[0]) if rows > 0 else 0

    canonical_pattern = "\n".join("".join("1" if cell else "0" for cell in row) for row in matrix)
    pattern_sha256 = hashlib.sha256(canonical_pattern.encode("ascii")).hexdigest()

    mod_w = symbol.module_width_mm
    width_mm = round(cols * mod_w, 6)
    height_mm = round(rows * mod_w, 6)

    top_x = symbol.x
    top_y = symbol.y
    rectangles: list[list[float]] = []

    for r, row in enumerate(matrix):
        row_y = round(top_y + r * mod_w, 6)
        c = 0
        while c < cols:
            if row[c]:
                c_start = c
                while c < cols and row[c]:
                    c += 1
                run_len = c - c_start
                rect_x = round(top_x + c_start * mod_w, 6)
                rect_w = round(run_len * mod_w, 6)
                rectangles.append([rect_x, row_y, rect_w, round(mod_w, 6)])
            else:
                c += 1

    return {
        "kind": "qrcode",
        "encoded_data": symbol.data,
        "matrix_size": [cols, rows],
        "module_width_mm": symbol.module_width_mm,
        "width_mm": width_mm,
        "height_mm": height_mm,
        "quiet_zone_modules": symbol.quiet_zone_modules,
        "black_rectangles": rectangles,
        "encoding_source": {"package": "qrcode", "version": pkg_version},
        "pattern_sha256": pattern_sha256,
    }


def _generate_1d_geometry(symbol: CodeSymbol) -> dict[str, Any]:
    try:
        import barcode
        from barcode import get_barcode_class
    except ImportError as e:
        raise ImportError(
            "python-barcode package is required for 1D barcode generation. Install it with: pip install python-barcode"
        ) from e

    try:
        pkg_version = importlib.metadata.version("python-barcode")
    except Exception:
        pkg_version = getattr(barcode, "__version__", "unknown")

    if symbol.kind == "ean13":
        bc_cls = get_barcode_class("ean13")
        try:
            bc = bc_cls(symbol.data)
        except Exception as e:
            raise ValueError(f"Failed to create EAN-13 barcode: {e}") from e
        encoded_data = bc.get_fullcode()
        # EAN13 accepts 12 digits and calculates check digit; when 13 digits supplied require exact library fullcode equality, reject wrong checksum rather than silently correcting.
        if len(symbol.data) == 13 and symbol.data != encoded_data:
            raise ValueError(
                f"Invalid EAN-13 checksum: supplied 13th digit is {symbol.data[-1]!r}, but calculated checksum is {encoded_data[-1]!r}"
            )
    elif symbol.kind == "code39":
        bc_cls = get_barcode_class("code39")
        try:
            bc = bc_cls(symbol.data, add_checksum=symbol.code39_checksum)
        except Exception as e:
            raise ValueError(f"Failed to create Code 39 barcode: {e}") from e
        base_code = bc.code[:-1] if symbol.code39_checksum else bc.code
        if base_code != symbol.data:
            raise ValueError(
                f"Code 39 data was silently transformed from {symbol.data!r} to {base_code!r}"
            )
        encoded_data = bc.get_fullcode()
    elif symbol.kind == "code128":
        bc_cls = get_barcode_class("code128")
        try:
            bc = bc_cls(symbol.data)
        except Exception as e:
            raise ValueError(f"Failed to create Code 128 barcode: {e}") from e
        encoded_data = bc.get_fullcode()
    else:
        raise ValueError(f"Unsupported barcode kind: {symbol.kind!r}")

    build_result = bc.build()
    raw_pattern = build_result[0]

    quiet_zone = "0" * symbol.quiet_zone_modules
    full_row = quiet_zone + raw_pattern + quiet_zone
    cols = len(full_row)
    rows = 1

    pattern_sha256 = hashlib.sha256(full_row.encode("ascii")).hexdigest()

    mod_w = symbol.module_width_mm
    bar_h = round(symbol.bar_height_mm, 6)
    width_mm = round(cols * mod_w, 6)
    height_mm = bar_h

    top_x = symbol.x
    top_y = symbol.y
    rectangles: list[list[float]] = []

    c = 0
    while c < cols:
        if full_row[c] == "1":
            c_start = c
            while c < cols and full_row[c] == "1":
                c += 1
            run_len = c - c_start
            rect_x = round(top_x + c_start * mod_w, 6)
            rect_w = round(run_len * mod_w, 6)
            rectangles.append([rect_x, top_y, rect_w, bar_h])
        else:
            c += 1

    return {
        "kind": symbol.kind,
        "encoded_data": encoded_data,
        "matrix_size": [cols, rows],
        "module_width_mm": symbol.module_width_mm,
        "width_mm": width_mm,
        "height_mm": height_mm,
        "quiet_zone_modules": symbol.quiet_zone_modules,
        "black_rectangles": rectangles,
        "encoding_source": {"package": "python-barcode", "version": pkg_version},
        "pattern_sha256": pattern_sha256,
    }


__all__ = ["CodeSymbol", "code_geometry"]
