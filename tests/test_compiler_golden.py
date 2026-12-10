"""Self-contained compiler/codec unit tests and optional golden project regression tests."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import tempfile
import unittest

from PIL import Image

from tests._fixtures import SAMPLE_ICON_PIXELS, build_minimal_project, create_sample_argb_icon
from visualtft_linux.core.compiler import FMT_MULTIFRAME, VisualTFTCompiler
from visualtft_linux.core.crc32_dacai import crc16_modbus, make_crc32_dacai, make_crc32_dacai_bytes
from visualtft_linux.core.icon_codec import ICON_MAGIC, load_icon, save_icon
from visualtft_linux.core.project import VisualTFTProject
from visualtft_linux.downloader.sd_export import export_to_sdcard, verify_dciot_private


def _env_path(var_name: str) -> Path | None:
    raw = os.environ.get(var_name, "").strip()
    return Path(raw) if raw else None


GOLDEN_PROJECT = _env_path("VISUALTFT_GOLDEN_PROJECT")
GOLDEN_ICON = _env_path("VISUALTFT_GOLDEN_ICON")


class TestCoreCodecsAndCompiler(unittest.TestCase):
    """Fully self-contained tests that run without any external project."""

    def test_dacai_crc32_and_crc16_modbus(self) -> None:
        # Reference calculation: MAKE_CRC32 processes even-indexed bytes with
        # reflected polynomial 0xEDB88320, init 0xFFFFFFFF, no final XOR.
        payload = b"ABCDEFGH"
        crc_even = make_crc32_dacai(payload)
        # Mutating odd-indexed bytes does not alter Dacai MAKE_CRC32
        payload_odd_mut = b"AxCxExGx"
        self.assertEqual(make_crc32_dacai(payload_odd_mut), crc_even)
        # Mutating even-indexed bytes must change the checksum
        payload_even_mut = b"ZBCDEFGH"
        self.assertNotEqual(make_crc32_dacai(payload_even_mut), crc_even)
        # Little-endian 4-byte wire format
        self.assertEqual(make_crc32_dacai_bytes(payload), struct.pack("<I", crc_even))
        # Empty buffer leaves init value untouched
        self.assertEqual(make_crc32_dacai(b""), 0xFFFFFFFF)
        # Standard CRC-16/MODBUS check vector ("123456789" -> 0x4B37)
        self.assertEqual(crc16_modbus(b"123456789"), 0x4B37)

    def test_argb_icon_codec_roundtrip_and_channel_order(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            icon_path = create_sample_argb_icon(Path(td) / "argb_check.icon", size=(8, 6))
            raw = icon_path.read_bytes()

            # Verify 16-byte ICON binary header
            self.assertEqual(raw[:4], ICON_MAGIC)
            width, height, bpp, frame_count = struct.unpack_from("<HHBB", raw, 4)
            self.assertEqual((width, height, bpp, frame_count), (8, 6, 32, len(SAMPLE_ICON_PIXELS)))
            self.assertEqual(len(raw), 16 + width * height * 4 * frame_count)

            # Verify first pixel raw byte order is strictly ARGB, NOT BGRA
            r0, g0, b0, a0 = SAMPLE_ICON_PIXELS[0]
            first_px = raw[16:20]
            self.assertEqual(first_px, bytes((a0, r0, g0, b0)))
            self.assertNotEqual(first_px, bytes((b0, g0, r0, a0)))

            # Verify decode -> re-encode -> decode roundtrip preserves exact RGBA pixels
            loaded = load_icon(icon_path)
            self.assertEqual((loaded.width, loaded.height, loaded.bpp, len(loaded.frames)), (8, 6, 32, 3))
            for idx, expected_rgba in enumerate(SAMPLE_ICON_PIXELS):
                self.assertEqual(loaded.frames[idx].getpixel((0, 0)), expected_rgba)
                self.assertEqual(loaded.frames[idx].getpixel((7, 5)), expected_rgba)

            out_rt = Path(td) / "argb_roundtrip.icon"
            save_icon(out_rt, loaded.frames)
            self.assertEqual(out_rt.read_bytes(), raw)

            # Verify save_icon normalizes differing frame sizes and RGB inputs cleanly
            mixed = Path(td) / "mixed.icon"
            save_icon(mixed, [Image.new("RGB", (4, 4), (10, 20, 30)), Image.new("RGBA", (8, 8), (40, 50, 60, 128))])
            reloaded = load_icon(mixed)
            self.assertEqual((reloaded.width, reloaded.height, len(reloaded.frames)), (4, 4, 2))
            self.assertEqual(reloaded.frames[0].getpixel((0, 0)), (10, 20, 30, 255))

    def test_self_contained_compile_verify_and_sd_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            prj, _ = build_minimal_project(td_p / "project")

            out_dir = td_p / "output"
            dciot_dir = td_p / "dciot_build"
            res = VisualTFTCompiler(prj).compile(output_dir=out_dir, dciot_dir=dciot_dir)

            self.assertTrue(res.success, f"Compile failed: {res.errors}")
            self.assertEqual(res.page_count, 2)
            self.assertEqual(res.image_count, 2)  # bg.png + status.icon
            self.assertEqual(res.warnings, [])
            self.assertEqual(res.errors, [])

            # Check output/ artifacts
            for name in ("DefineID.h", "controls.xml", "charset.txt"):
                p = out_dir / name
                self.assertTrue(p.exists() and p.stat().st_size > 0, f"Missing output/{name}")
            for ext in (".fidx", ".graidx", ".gwb", ".si", ".sbin", ".tftres"):
                matches = list(out_dir.glob(f"*{ext}"))
                self.assertEqual(len(matches), 1, f"Expected one *{ext} file in output/")

            # Check dciot_build/private/ artifacts
            priv = dciot_dir / "private"
            for rel in (
                "ctrlboard.ini",
                "ctrlboard.ini.crc",
                "bin/font.idx",
                "bin/image.idx",
                "bin/image.bin",
                "bin/screen.bin",
                "bin/system.bin",
                "bin/pinyin.bin",
                "truefont/truefont.ini",
                "main.lua",
            ):
                p = priv / rel
                self.assertTrue(p.exists() and p.stat().st_size > 0, f"Missing private/{rel}")

            # Verify screen.bin DC10 header & page count
            screen_bin = (priv / "bin" / "screen.bin").read_bytes()
            self.assertEqual(screen_bin[:4], b"DC10")
            page_count_hdr = struct.unpack_from("<I", screen_bin, 0x10)[0]
            self.assertEqual(page_count_hdr, 2)

            # Verify image.idx contains the 3-frame .icon entry
            image_idx = (priv / "bin" / "image.idx").read_bytes()
            self.assertEqual(len(image_idx), 2 * 16)
            entries = [struct.unpack_from("<HBIHHIB", image_idx, i * 16) for i in range(2)]
            icon_entries = [e for e in entries if e[1] == FMT_MULTIFRAME]
            self.assertEqual(len(icon_entries), 1)
            self.assertEqual(icon_entries[0][6], 3)

            # Verify ctrlboard.ini.crc matches Dacai MAKE_CRC32
            ini_bytes = (priv / "ctrlboard.ini").read_bytes()
            crc_bytes = (priv / "ctrlboard.ini.crc").read_bytes()
            self.assertEqual(crc_bytes, make_crc32_dacai_bytes(ini_bytes))

            # Verify verify_dciot_private & export_to_sdcard
            self.assertEqual(verify_dciot_private(priv), [])
            sd_root = td_p / "fake_sdcard"
            sd_root.mkdir()
            exp = export_to_sdcard(dciot_dir, sd_root)
            self.assertTrue(exp.success, exp.message)
            self.assertGreaterEqual(exp.files_copied, 10)
            self.assertEqual(verify_dciot_private(sd_root / "private"), [])

            # Tampering with ctrlboard.ini.crc must be caught by verify_dciot_private
            (priv / "ctrlboard.ini.crc").write_bytes(b"\x00\x00\x00\x00")
            issues = verify_dciot_private(priv)
            self.assertTrue(any("crc" in msg.lower() for msg in issues), f"Expected CRC issue, got: {issues}")


class TestCompilerGolden(unittest.TestCase):
    """Optional byte-level regression tests driven by VISUALTFT_GOLDEN_PROJECT."""

    @unittest.skipUnless(
        GOLDEN_PROJECT is not None and GOLDEN_PROJECT.exists(),
        "Set VISUALTFT_GOLDEN_PROJECT to run golden ctrlboard.ini CRC test",
    )
    def test_crc32_matches_golden_ctrlboard_ini(self) -> None:
        assert GOLDEN_PROJECT is not None
        priv = GOLDEN_PROJECT.parent / "dciot_build" / "private"
        if not (priv / "ctrlboard.ini").exists() or not (priv / "ctrlboard.ini.crc").exists():
            self.skipTest("Golden project does not contain dciot_build/private/ctrlboard.ini(.crc)")
        ini_bytes = (priv / "ctrlboard.ini").read_bytes()
        expected_crc = (priv / "ctrlboard.ini.crc").read_bytes()
        self.assertEqual(make_crc32_dacai_bytes(ini_bytes), expected_crc)

    @unittest.skipUnless(
        GOLDEN_ICON is not None and GOLDEN_ICON.exists(),
        "Set VISUALTFT_GOLDEN_ICON to run golden .icon roundtrip test",
    )
    def test_golden_icon_roundtrip(self) -> None:
        assert GOLDEN_ICON is not None
        icon = load_icon(GOLDEN_ICON)
        self.assertGreater(icon.width, 0)
        self.assertGreater(icon.height, 0)
        self.assertGreaterEqual(len(icon.frames), 1)
        with tempfile.TemporaryDirectory() as td:
            out_icon = Path(td) / "rt.icon"
            save_icon(out_icon, icon.frames)
            icon2 = load_icon(out_icon)
            self.assertEqual((icon2.width, icon2.height, len(icon2.frames)), (icon.width, icon.height, len(icon.frames)))

    @unittest.skipUnless(
        GOLDEN_PROJECT is not None and GOLDEN_PROJECT.exists(),
        "Set VISUALTFT_GOLDEN_PROJECT to run golden byte-level parity test",
    )
    def test_golden_compile_parity_and_sd_export(self) -> None:
        assert GOLDEN_PROJECT is not None
        prj = VisualTFTProject.load(GOLDEN_PROJECT)
        self.assertGreater(len(prj.pages), 0)

        golden = GOLDEN_PROJECT.parent / "dciot_build" / "private"
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            res = VisualTFTCompiler(prj).compile(output_dir=td_p / "output", dciot_dir=td_p / "dciot_build")
            self.assertTrue(res.success, f"Compile failed: {res.errors}")
            self.assertEqual(res.page_count, len(prj.pages))
            self.assertEqual(res.warnings, [])

            gen = td_p / "dciot_build" / "private"
            if golden.is_dir():
                for rel in ("bin/font.idx", "bin/system.bin", "bin/pinyin.bin", "truefont/truefont.ini"):
                    if (golden / rel).exists():
                        self.assertEqual((gen / rel).read_bytes(), (golden / rel).read_bytes(), f"Mismatch in {rel}")

                if (golden / "bin" / "image.idx").exists():
                    g_iidx = (golden / "bin" / "image.idx").read_bytes()
                    b_iidx = (gen / "bin" / "image.idx").read_bytes()
                    self.assertEqual(len(g_iidx), len(b_iidx))
                    for i in range(len(g_iidx) // 16):
                        g_rec = struct.unpack_from("<HBIHHIB", g_iidx, i * 16)
                        b_rec = struct.unpack_from("<HBIHHIB", b_iidx, i * 16)
                        self.assertEqual(
                            (g_rec[0], g_rec[1], g_rec[3], g_rec[4], g_rec[6]),
                            (b_rec[0], b_rec[1], b_rec[3], b_rec[4], b_rec[6]),
                        )

                if (golden / "bin" / "screen.bin").exists():
                    gs = (golden / "bin" / "screen.bin").read_bytes()
                    bs = (gen / "bin" / "screen.bin").read_bytes()
                    self.assertEqual(len(gs), len(bs))
                    self.assertEqual(gs[:0x84], bs[:0x84])
                    self.assertEqual(gs[0x88:], bs[0x88:])

            self.assertEqual(verify_dciot_private(gen), [])
            sd_root = td_p / "fake_sdcard"
            sd_root.mkdir()
            exp = export_to_sdcard(td_p / "dciot_build", sd_root)
            self.assertTrue(exp.success)
            self.assertGreaterEqual(exp.files_copied, 9)


if __name__ == "__main__":
    unittest.main()
