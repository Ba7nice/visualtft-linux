"""Dacai VisualTFT checksum algorithms.

Verified byte-for-byte against VisualTFT.exe MAKE_CRC32 (VA 0x004a4a90).
"""

from __future__ import annotations

import struct


def make_crc32_dacai(data: bytes, init: int = 0xFFFFFFFF) -> int:
    """Compute Dacai MAKE_CRC32 checksum (used for ctrlboard.ini.crc).

    VisualTFT's MAKE_CRC32 increments the loop index twice per iteration
    (processing even-indexed bytes data[0], data[2], data[4], ...) using
    reflected polynomial 0xEDB88320, initial value 0xFFFFFFFF, and no final XOR.
    """
    crc = init & 0xFFFFFFFF
    for i in range(0, len(data), 2):
        crc ^= data[i]
        for _ in range(8):
            mask = -(crc & 1) & 0xFFFFFFFF
            crc = (crc >> 1) ^ (0xEDB88320 & mask)
    return crc & 0xFFFFFFFF


def make_crc32_dacai_bytes(data: bytes) -> bytes:
    """Return 4-byte little-endian MAKE_CRC32 digest (exact ctrlboard.ini.crc format)."""
    return struct.pack("<I", make_crc32_dacai(data))


def crc16_modbus(data: bytes) -> int:
    """Standard CRC-16/MODBUS (polynomial 0xA001, init 0xFFFF) used by HMI CRC mode."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF
