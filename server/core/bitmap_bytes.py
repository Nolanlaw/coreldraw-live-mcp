"""Canonical rows and BMP palettes."""
from __future__ import annotations

import struct
import tempfile
from .bitmap_models import CDR_FILTERS
from pathlib import Path
from typing import Any


def _tile_events(img):
    width, height = int(img.Width), int(img.Height)
    tiles = img.Tiles
    count = int(tiles.Count)
    if width <= 0 or height <= 0 or count <= 0:
        raise RuntimeError('PIXEL_READBACK_FAILED: empty native image or tile collection')
    events = {0: [], height: []}
    bpp = None
    for i in range(1, count + 1):
        tile = tiles.Item(i)
        left, bottom, w, h = int(tile.Left), int(tile.Bottom), int(tile.Width), int(tile.Height)
        pixel_bytes, stride = int(tile.BytesPerPixel), int(tile.BytesPerLine)
        if bpp is None:
            bpp = pixel_bytes
        if (pixel_bytes != bpp or bpp < 0 or w <= 0 or h <= 0 or left < 0 or bottom < 0
                or left + w > width or bottom + h > height):
            raise RuntimeError('PIXEL_READBACK_FAILED: invalid native tile bounds or pixel format')
        span = w * bpp if bpp else (w + 7) // 8
        raw = memoryview(tile.PixelData).cast('B')
        if stride < span or len(raw) < (h - 1) * stride + span:
            raise RuntimeError('PIXEL_READBACK_FAILED: truncated native pixel buffer')
        events.setdefault(bottom, []).append((i, (left, bottom, w, stride, span, raw)))
        events.setdefault(bottom + h, []).append((i, None))
    return width, events, bpp


def _canonical_image_rows(img: Any):
    """Yield bottom-up logical rows, excluding tile padding and unused bits.

    Only a tile boundary can change the horizontal partition. Validate and
    prepare slices once for the whole vertical span between successive events.
    """
    width, events, bpp = _tile_events(img)
    row_size = width * bpp if bpp else (width + 7) // 8
    active = {}
    boundaries = sorted(events)
    for first, stop in zip(boundaries, boundaries[1:]):
        for i, record in events[first]:
            if record is None:
                del active[i]
            else:
                active[i] = record
        covered = 0
        strips = []
        packed = []
        for left, bottom, w, stride, span, raw in sorted(active.values(), key=lambda item: item[0]):
            if left != covered:
                raise RuntimeError('PIXEL_READBACK_FAILED: missing or overlapping native tile pixels')
            covered += w
            data = raw[(first - bottom) * stride:]
            if bpp or not ((left | w) & 7):
                strips.append((data, stride, span, left * bpp if bpp else left // 8))
            else:
                bit_offset = left & 7
                size = (bit_offset + w + 7) // 8
                packed.append((data, stride, span, left // 8, size, (-w) & 7, (-(bit_offset + w)) & 7))
        if covered != width:
            raise RuntimeError('PIXEL_READBACK_FAILED: incomplete native image row')
        if not packed and len(strips) > 1 and stop - first >= 16:
            # Copy many horizontal slices at once, respecting the native
            # stride (even if the final source row has no trailing padding).
            import numpy as np
            block_rows = min(stop - first, max(1, (1 << 20) // row_size))
            block = np.empty((block_rows, row_size), dtype=np.uint8)
            views = [(np.ndarray((stop - first, span), np.uint8, data, strides=(stride, 1)), dest, span)
                     for data, stride, span, dest in strips]
            for y in range(0, stop - first, block_rows):
                n = min(block_rows, stop - first - y)
                for view, dest, span in views:
                    block[:n, dest:dest + span] = view[y:y + n]
                for row in block[:n]:
                    yield row.tobytes()
            continue
        if not packed:
            # Each memoryview slice contributes its bytes directly to the
            # final row. No intermediate full-row bytearray or padding copy.
            for y in range(stop - first):
                yield b''.join([data[y * stride:y * stride + span] for data, stride, span, _ in strips])
            continue

        if not strips and row_size <= 128:
            # A narrow monochrome row fits in a small Python integer. Build
            # it from ordered MSB-first strips, ignoring each tile's pad bits.
            chunks = [(data, stride, span, 8 * span - skip, skip)
                      for data, stride, span, _, _, skip, _ in packed]
            for y in range(stop - first):
                value = 0
                for data, stride, span, bits, skip in chunks:
                    start = y * stride
                    value = (value << bits) | (int.from_bytes(data[start:start + span], 'big') >> skip)
                yield (value << ((-width) & 7)).to_bytes(row_size, 'big')
            continue
        for y in range(stop - first):
            row = bytearray(row_size)
            for data, stride, span, dest in strips:
                start = y * stride
                row[dest:dest + span] = data[start:start + span]
            for data, stride, span, dest, size, skip, shift in packed:
                start = y * stride
                # Native bits are MSB first. Discard the source's low padding,
                # shift the entire strip in C and retain the preceding tail.
                bits = int.from_bytes(data[start:start + span], 'big') >> skip
                chunk = (bits << shift).to_bytes(size, 'big')
                row[dest] |= chunk[0]
                row[dest + 1:dest + size] = chunk[1:]
            yield bytes(row)


def _extract_canonical_image_bytes(img: Any) -> bytes:
    return b''.join(_canonical_image_rows(img))


def _palette_size_from_bmp(data:bytes,img:Any) -> int:
    """Read the defined palette size and prove native indices were not remapped."""
    if len(data)<54 or data[:2]!=b'BM':raise RuntimeError('PIXEL_READBACK_FAILED: invalid palette metadata export')
    offset,header=struct.unpack_from('<I',data,10)[0],struct.unpack_from('<I',data,14)[0]
    width,height=struct.unpack_from('<ii',data,18)
    bits=struct.unpack_from('<H',data,28)[0];compression=struct.unpack_from('<I',data,30)[0]
    count=struct.unpack_from('<I',data,46)[0] or 256
    if (header!=40 or bits!=8 or compression!=0 or width!=int(img.Width) or abs(height)!=int(img.Height)
            or not 1<=count<=256 or offset<54+4*count):
        raise RuntimeError('PIXEL_READBACK_FAILED: palette export changed native image representation')
    stride=(width+3)&~3
    if len(data)<offset+stride*abs(height):raise RuntimeError('PIXEL_READBACK_FAILED: truncated palette metadata export')
    rows=range(abs(height)) if height>0 else range(abs(height)-1,-1,-1)
    actual=b''.join(data[offset+y*stride:offset+y*stride+width] for y in rows)
    expected=_extract_canonical_image_bytes(img)
    if actual!=expected or any(value>=count for value in expected):
        raise RuntimeError('PIXEL_READBACK_FAILED: palette export remapped original pixel indices')
    return count


def _native_palette_size(shape:Any,img:Any,colors:list|None=None) -> int:
    """Obtain the defined count from a native, index-preserving BMP export.

    Alpha/duotone images use an owned temporary document with the detached
    native image and no softmask. Restore the previous active document/page;
    original documents, selections, pixels and undo stacks stay untouched.
    """
    root=Path(__file__).resolve().parents[2]/'output'/'.palette-readback'
    root.mkdir(parents=True,exist_ok=True)
    bitmap=shape.Bitmap
    with tempfile.TemporaryDirectory(prefix='defined-',dir=root) as directory:
        filename=Path(directory)/'palette.bmp'
        if int(bitmap.Mode)==3 and not bool(bitmap.Transparent):
            bitmap.SaveAs(str(filename),CDR_FILTERS['.bmp'],0).Finish()
        else:
            from core.connection import get_connection
            app=get_connection().app;active=app.ActiveDocument
            active_page=active.ActivePage if active is not None else None
            scratch=app.CreateDocument()
            try:
                temporary=scratch.ActiveLayer.CreateBitmap2(0,0,10,10,img.GetCopy(),None)
                temporary.Bitmap.SaveAs(str(filename),CDR_FILTERS['.bmp'],0).Finish()
            finally:
                scratch.Dirty=False;scratch.Close()
                if active is not None:
                    active.Activate();active_page.Activate()
        data=filename.read_bytes();count=_palette_size_from_bmp(data,img)
        if colors is not None:
            # BMP's RGBQUAD table is the native defined indexed-color table.
            # Do not rewrite copy pixels to query it: v21's Pixel(0,0) can
            # retain an old cached color after PixelData assignment.
            for index in range(count):
                blue,green,red,_=struct.unpack_from('<BBBB',data,54+4*index)
                colors.append(f'RGB255,USER,{red},{green},{blue},100,00000000-0000-0000-0000-000000000000')
        return count
