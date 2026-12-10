"""Device catalog loaded from VisualTFT DeviceInfo.xml."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import xml.etree.ElementTree as ET

from visualtft_linux import ASSETS_DIR

# Baudrate index mapping used in .tftprj DeviceBaudRate and screen.bin MJK header.
# Empirically verified on DC10600KM070 (DeviceType=19021):
#   0..7: 1200..115200 (exact)
#   8: 230400 (exact)
#   9: 460800 (measured ~437500 on DC10600KM070)
#   10: 921600 (measured 921600 on DC10600KM070, 99/100 stress)
#   11: ~1093750 (+9.4% off 1M on DC10600KM070, unusable at 1000000)
#   12: ~1600000 on DC10600KM070
#   13: ~2187500 on DC10600KM070 (unusable on CH340)
BAUDRATE_TABLE: dict[int, int] = {
    0: 1200,
    1: 2400,
    2: 4800,
    3: 9600,
    4: 19200,
    5: 38400,
    6: 57600,
    7: 115200,
    8: 230400,
    9: 460800,
    10: 921600,
}

CATEGORY_NAMES: dict[int, str] = {
    0: "基本型 (Basic)",
    1: "物联网型 (IoT)",
    2: "串口屏增强型",
    3: "X系列",
    5: "F系列 (F-Series)",
    12: "M/KM系列 (M-Series)",
    13: "S系列 (S-Series)",
    14: "DX系列",
}


@dataclass(frozen=True)
class DeviceModel:
    type_name: str
    category: int
    type_id: int
    screen_size: str
    width: int
    height: int
    color_depth: int = 16
    block_size: int = 2048
    flash_font_mb: int = 1
    flash_res_mb: int = 15
    image_download_type: int = 5
    digital_keyboard_id: int = 5
    full_keyboard_id: int = 13
    support_sdcard: bool = True
    support_audio: bool = True
    support_rtc: bool = True

    @property
    def category_label(self) -> str:
        return CATEGORY_NAMES.get(self.category, f"Category {self.category}")

    @property
    def is_m_series(self) -> bool:
        return self.category in (12, 13, 14)


class DeviceCatalog:
    def __init__(self, xml_path: Path | None = None) -> None:
        self.xml_path = xml_path or (ASSETS_DIR / "DeviceInfo.xml")
        self.by_id: dict[int, DeviceModel] = {}
        self.by_name: dict[str, DeviceModel] = {}
        self.devices: list[DeviceModel] = []
        self._load()

    def _load(self) -> None:
        if not self.xml_path.exists():
            return
        raw = self.xml_path.read_bytes()
        # Handle UTF-8 BOM or GBK gracefully
        for enc in ("utf-8-sig", "gbk", "utf-8"):
            try:
                text = raw.decode(enc)
                root = ET.fromstring(text)
                break
            except Exception:
                continue
        else:
            return

        for elem in root.iter("Device"):
            a = elem.attrib
            try:
                dev = DeviceModel(
                    type_name=a.get("TypeName", "Unknown"),
                    category=int(a.get("Category", "12")),
                    type_id=int(a.get("TypeID", "0")),
                    screen_size=a.get("ScreenSize", "7.0"),
                    width=int(a.get("ScreenResolutionWidth", "1024")),
                    height=int(a.get("ScreenResolutionHeight", "600")),
                    color_depth=int(a.get("ColorDepth", "16")),
                    block_size=int(a.get("BlockSize", "2048")),
                    flash_font_mb=int(a.get("FlashSizeOfFont", "1")),
                    flash_res_mb=int(a.get("FlashSizeOfRes", "15")),
                    image_download_type=int(a.get("ImageDownloadType", "5")),
                    digital_keyboard_id=int(a.get("DigitalKeyboardID", "5")),
                    full_keyboard_id=int(a.get("FullKeyboardID", "13")),
                    support_sdcard=a.get("SupportSDCard", "1") == "1",
                    support_audio=a.get("SupportAudio", "1") == "1",
                    support_rtc=a.get("SupportRTC", "1") == "1",
                )
            except ValueError:
                continue
            self.devices.append(dev)
            self.by_id[dev.type_id] = dev
            self.by_name[dev.type_name] = dev

    def get(self, type_id: int) -> DeviceModel:
        if type_id in self.by_id:
            return self.by_id[type_id]
        return DeviceModel(
            type_name=f"DC_CUSTOM_{type_id}",
            category=12,
            type_id=type_id,
            screen_size="7.0",
            width=1024,
            height=600,
        )


_CATALOG: DeviceCatalog | None = None


def get_device_catalog() -> DeviceCatalog:
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = DeviceCatalog()
    return _CATALOG
