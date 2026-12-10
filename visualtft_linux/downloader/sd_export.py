"""SD card / USB flash drive exporter for Dacai dciot_build/private firmware."""

from __future__ import annotations

from dataclasses import dataclass
import getpass
from pathlib import Path
import shutil

from visualtft_linux.core.crc32_dacai import make_crc32_dacai_bytes


@dataclass
class SdExportResult:
    success: bool
    target_dir: Path
    files_copied: int
    total_bytes: int
    message: str


def detect_removable_mounts() -> list[Path]:
    """Detect mounted removable SD cards / USB drives under /media and /run/media."""
    user = getpass.getuser()
    roots = [Path("/media") / user, Path("/run/media") / user, Path("/mnt")]
    mounts: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if child.is_dir() and child.is_mount():
                mounts.append(child)
    return mounts


def verify_dciot_private(private_dir: Path) -> list[str]:
    """Verify required files and ctrlboard.ini.crc integrity in dciot_build/private."""
    issues: list[str] = []
    required = [
        "ctrlboard.ini",
        "ctrlboard.ini.crc",
        "bin/font.idx",
        "bin/image.idx",
        "bin/image.bin",
        "bin/screen.bin",
        "bin/system.bin",
    ]
    for rel in required:
        if not (private_dir / rel).exists():
            issues.append(f"缺少必要文件: {rel}")

    ini_p = private_dir / "ctrlboard.ini"
    crc_p = private_dir / "ctrlboard.ini.crc"
    if ini_p.exists() and crc_p.exists():
        expected = make_crc32_dacai_bytes(ini_p.read_bytes())
        actual = crc_p.read_bytes()
        if actual != expected:
            issues.append(f"ctrlboard.ini.crc 校验不一致 (实际={actual.hex()}, 期望={expected.hex()})")
    return issues


def export_to_sdcard(dciot_build_dir: Path, target_root: Path) -> SdExportResult:
    """Copy dciot_build/private to <target_root>/private (Dacai M-series SD/U-disk root layout)."""
    src_private = dciot_build_dir / "private"
    issues = verify_dciot_private(src_private)
    if issues:
        return SdExportResult(
            success=False,
            target_dir=target_root,
            files_copied=0,
            total_bytes=0,
            message="编译产物校验失败: " + "; ".join(issues),
        )

    dst_private = target_root / "private"
    if dst_private.exists():
        shutil.rmtree(dst_private)
    shutil.copytree(src_private, dst_private)

    count = 0
    total = 0
    for p in dst_private.rglob("*"):
        if p.is_file():
            count += 1
            total += p.stat().st_size

    return SdExportResult(
        success=True,
        target_dir=dst_private,
        files_copied=count,
        total_bytes=total,
        message=f"成功导出 {count} 个文件 ({total / 1024:.1f} KiB) 到 {dst_private}",
    )
