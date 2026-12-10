"""Codec for Dacai VisualTFT .icon multi-frame image containers.

Binary format (verified against sample project .icon files):
- Offset 0..3:  ASCII magic b"ICON"
- Offset 4..5:  uint16 LE width
- Offset 6..7:  uint16 LE height
- Offset 8:     uint8 bpp (typically 32 = 0x20, ARGB)
- Offset 9:     uint8 frame_count
- Offset 10..15: reserved (6 zero bytes)
- Offset 16..:  frame_count * width * height * (bpp // 8) raw pixel bytes (ARGB for 32bpp)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import struct

from PIL import Image

ICON_MAGIC = b"ICON"


@dataclass
class DacaiIcon:
    width: int
    height: int
    bpp: int
    frames: list[Image.Image]


def load_icon(path: str | Path) -> DacaiIcon:
    data = Path(path).read_bytes()
    if len(data) < 16 or data[:4] != ICON_MAGIC:
        raise ValueError(f"Not a valid Dacai .icon file: {path}")
    width, height, bpp, frame_count = struct.unpack_from("<HHBB", data, 4)
    if bpp not in (16, 24, 32):
        raise ValueError(f"Unsupported .icon bpp={bpp} in {path}")

    bytes_per_px = bpp // 8
    frame_size = width * height * bytes_per_px
    frames: list[Image.Image] = []
    offset = 16
    for _ in range(frame_count):
        raw = data[offset : offset + frame_size]
        if len(raw) < frame_size:
            raw = raw.ljust(frame_size, b"\x00")
        if bpp == 32:
            img = Image.frombytes("RGBA", (width, height), raw, "raw", "ARGB")
        elif bpp == 24:
            img = Image.frombytes("RGB", (width, height), raw, "raw", "BGR").convert("RGBA")
        else:
            # 16-bit RGB565 LE
            pixels = bytearray(width * height * 4)
            for idx in range(width * height):
                v = struct.unpack_from("<H", raw, idx * 2)[0]
                r = ((v >> 11) & 0x1F) * 255 // 31
                g = ((v >> 5) & 0x3F) * 255 // 63
                b = (v & 0x1F) * 255 // 31
                p = idx * 4
                pixels[p : p + 4] = bytes((r, g, b, 255))
            img = Image.frombytes("RGBA", (width, height), bytes(pixels))
        frames.append(img)
        offset += frame_size

    return DacaiIcon(width=width, height=height, bpp=bpp, frames=frames)


def save_icon(path: str | Path, frames: list[Image.Image]) -> None:
    if not frames:
        raise ValueError("Cannot save empty .icon")
    width, height = frames[0].size
    out = bytearray(struct.pack("<4sHHBB6s", ICON_MAGIC, width, height, 32, len(frames), b"\x00" * 6))
    for frame in frames:
        rgba = frame.convert("RGBA")
        if rgba.size != (width, height):
            rgba = rgba.resize((width, height), Image.Resampling.LANCZOS)
        # Convert RGBA -> ARGB
        r, g, b, a = rgba.split()
        argb = Image.merge("RGBA", (a, r, g, b))
        out.extend(argb.tobytes())
    Path(path).write_bytes(bytes(out))


def load_any_image_frames(path: str | Path) -> list[Image.Image]:
    """Load a regular image (.jpg/.png/.bmp), animated .gif, or Dacai .icon as RGBA frames."""
    p = Path(path)
    if p.suffix.lower() == ".icon":
        return load_icon(p).frames
    with Image.open(p) as img:
        n_frames = getattr(img, "n_frames", 1)
        if n_frames <= 1:
            return [img.convert("RGBA").copy()]
        frames: list[Image.Image] = []
        for i in range(n_frames):
            img.seek(i)
            frames.append(img.convert("RGBA").copy())
        return frames
