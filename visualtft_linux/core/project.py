"""VisualTFT XML project, page, widget, and font data model with full round-trip fidelity."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET

from visualtft_linux import ASSETS_DIR
from visualtft_linux.core.devices import BAUDRATE_TABLE, DeviceModel, get_device_catalog


def win_to_rel_path(rel: str) -> Path:
    """Convert Windows-style relative path (e.g. 'Images\\P01.jpg') to POSIX Path."""
    cleaned = rel.strip().replace("\\", "/")
    return Path(cleaned)


def rel_to_win_path(path: str | Path) -> str:
    """Convert POSIX relative path back to Windows VisualTFT backslash convention."""
    return str(path).replace("/", "\\")


def resolve_project_path(project_dir: Path, rel: str) -> Path | None:
    """Resolve a project-relative resource path with case-insensitive fallback on Linux."""
    if not rel or not rel.strip():
        return None
    candidate = project_dir / win_to_rel_path(rel)
    if candidate.exists():
        return candidate
    # Case-insensitive walk fallback (Windows projects often differ in casing)
    parts = win_to_rel_path(rel).parts
    cur = project_dir
    for part in parts:
        nxt = cur / part
        if nxt.exists():
            cur = nxt
            continue
        if not cur.is_dir():
            return None
        low = part.lower()
        match = next((p for p in cur.iterdir() if p.name.lower() == low), None)
        if match is None:
            return None
        cur = match
    return cur if cur.exists() else None


@dataclass
class FontEntry:
    font_id: int
    font_type: int  # 2 = TrueType (ASC_CHS), 0 = ASCII dot-matrix, 1 = GBK/GB2312 dot-matrix
    name: str
    width: int
    height: int
    file_path: str = ""  # Optional for dot-matrix fonts


@dataclass
class FontConfig:
    ttf: str = "wqyMicroHei.ttf"
    fonts: list[FontEntry] = field(default_factory=list)

    def get_font(self, font_id: int) -> FontEntry | None:
        for f in self.fonts:
            if f.font_id == font_id:
                return f
        return None

    @classmethod
    def load(cls, path: Path) -> "FontConfig":
        if not path.exists():
            return cls.default()
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "gbk", "utf-8"):
            try:
                root = ET.fromstring(raw.decode(enc))
                break
            except Exception:
                continue
        else:
            return cls.default()
        ttf = root.attrib.get("ttf", "wqyMicroHei.ttf")
        fonts: list[FontEntry] = []
        for elem in root.findall("font"):
            a = elem.attrib
            fonts.append(
                FontEntry(
                    font_id=int(a.get("id", "0")),
                    font_type=int(a.get("type", "2")),
                    name=a.get("name", ""),
                    width=int(a.get("width", "8")),
                    height=int(a.get("height", "16")),
                    file_path=a.get("file", ""),
                )
            )
        fonts.sort(key=lambda x: x.font_id)
        return cls(ttf=ttf, fonts=fonts)

    @classmethod
    def default(cls) -> "FontConfig":
        default_xml = ASSETS_DIR / "font" / "truefonts.xml"
        if default_xml.exists():
            return cls.load(default_xml)
        sizes = [8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30, 32, 36, 40, 44, 48, 52, 56, 60, 64]
        return cls(
            ttf="wqyMicroHei.ttf",
            fonts=[FontEntry(i, 2, f"ASC_CHS_{h}", h // 2, h) for i, h in enumerate(sizes)],
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        root = ET.Element("fonts", {"ttf": self.ttf})
        for f in sorted(self.fonts, key=lambda x: x.font_id):
            attrs = {
                "id": str(f.font_id),
                "type": str(f.font_type),
                "name": f.name,
                "width": str(f.width),
                "height": str(f.height),
            }
            if f.file_path:
                attrs["file"] = f.file_path
            ET.SubElement(root, "font", attrs)
        ET.indent(root, space="  ")
        path.write_text(ET.tostring(root, encoding="unicode") + "\n", encoding="utf-8")


@dataclass
class WidgetItem:
    """A single <item .../> inside a .tft DrawPage."""

    attrs: dict[str, str]

    @property
    def name(self) -> str:
        return self.attrs.get("name", "")

    @name.setter
    def name(self, val: str) -> None:
        self.attrs["name"] = val

    @property
    def control_id(self) -> int:
        return int(self.attrs.get("id", "0"))

    @control_id.setter
    def control_id(self, val: int) -> None:
        self.attrs["id"] = str(val)

    @property
    def widget_type(self) -> str:
        return self.attrs.get("type", "")

    @property
    def x(self) -> int:
        return int(self.attrs.get("xOffset", "0"))

    @x.setter
    def x(self, val: int) -> None:
        self.attrs["xOffset"] = str(int(val))

    @property
    def y(self) -> int:
        return int(self.attrs.get("yOffset", "0"))

    @y.setter
    def y(self, val: int) -> None:
        self.attrs["yOffset"] = str(int(val))

    @property
    def width(self) -> int:
        return int(self.attrs.get("width", "100"))

    @width.setter
    def width(self, val: int) -> None:
        self.attrs["width"] = str(max(1, int(val)))

    @property
    def height(self) -> int:
        return int(self.attrs.get("height", "40"))

    @height.setter
    def height(self, val: int) -> None:
        self.attrs["height"] = str(max(1, int(val)))

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(float(self.attrs.get(key, str(default))))
        except ValueError:
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.attrs.get(key, str(default)))
        except ValueError:
            return default

    def get_str(self, key: str, default: str = "") -> str:
        return self.attrs.get(key, default)

    @classmethod
    def create_default(cls, widget_type: str, control_id: int, x: int = 50, y: int = 50) -> "WidgetItem":
        if widget_type == "button":
            return cls(
                {
                    "name": f"Button{control_id}",
                    "id": str(control_id),
                    "type": "button",
                    "button_type": "0",
                    "focus": "0",
                    "notify_disable": "0",
                    "key_code": "a",
                    "key_type": "0",
                    "init_state": "0",
                    "button_style": "0",
                    "longpress_delay": "0",
                    "url_down": "",
                    "url_up": "",
                    "popup_menu_id": "0",
                    "input_text_id": "0",
                    "switch": "",
                    "switch_effect": "0",
                    "switch_area": "0",
                    "switch_area_left": "0",
                    "switch_area_right": "0",
                    "switch_area_top": "0",
                    "switch_area_bottom": "0",
                    "action": "",
                    "xOffset": str(x),
                    "yOffset": str(y),
                    "width": "120",
                    "height": "48",
                    "cut_up": "0",
                    "cut_up_offset_x": "0",
                    "cut_up_offset_y": "0",
                    "cut_down": "0",
                    "cut_down_offset_x": "0",
                    "cut_down_offset_y": "0",
                    "custom_data_up": "",
                    "custom_data_down": "",
                    "external_data_up": "",
                    "external_data_down": "",
                    "external_data_delay": "100",
                    "child_screen": "0",
                    "need_login": "0",
                    "login_password": "888888",
                    "show_text_state": "0",
                    "font": "7",
                    "font_color_up": "255;255;255",
                    "font_color_down": "255;255;255",
                    "text_state_up": "",
                    "text_state_down": "",
                    "bind_variant": "",
                    "show_condition": "0",
                    "condition_variant": "",
                    "condition_value": "0",
                }
            )
        if widget_type == "text_display":
            return cls(
                {
                    "name": f"Text_Display{control_id}",
                    "id": str(control_id),
                    "type": "text_display",
                    "text": "0",
                    "tipinfo": "",
                    "font": "10",
                    "encode": "1",
                    "show_bkg_style": "0",
                    "fore_color": "255;255;255",
                    "bkg_color": "0;255;0",
                    "bkg_image_path": "",
                    "xOffset": str(x),
                    "yOffset": str(y),
                    "width": "160",
                    "height": "40",
                    "input_mode": "0",
                    "variant": "0",
                    "text_type": "0",
                    "text_len_max": "255",
                    "password": "0",
                    "focus_rect": "0",
                    "text_align": "1",
                    "text_align_v": "1",
                    "value_limit": "0",
                    "value_precision": "0",
                    "max_value": "100",
                    "min_value": "0",
                    "keyboard_init": "0",
                }
            )
        if widget_type == "text":
            return cls(
                {
                    "name": f"Text{control_id}",
                    "id": str(control_id),
                    "type": "text",
                    "multi_lang": "0",
                    "text_align": "1",
                    "text_align_v": "1",
                    "text": "标签文本",
                    "font": "10",
                    "encode": "1",
                    "show_bk": "0",
                    "fore_color": "255;255;255",
                    "bk_color": "0;0;0",
                    "xOffset": str(x),
                    "yOffset": str(y),
                    "width": "180",
                    "height": "40",
                    "row_gap": "0",
                    "col_gap": "0",
                }
            )
        if widget_type == "image":
            return cls(
                {
                    "name": f"Image{control_id}",
                    "id": str(control_id),
                    "type": "image",
                    "url": "",
                    "transparency": "0",
                    "crop": "0",
                    "xOffset": str(x),
                    "yOffset": str(y),
                    "width": "160",
                    "height": "120",
                    "filter": "0",
                    "clr_low": "0;0;0",
                    "control_enable": "0",
                    "clock": "0",
                    "angle": "0",
                    "rotate_x_offset": "0",
                    "rotate_y_offset": "0",
                    "precision": "0",
                    "angle_limit": "0",
                    "angle_max": "360",
                    "notify": "0",
                }
            )
        if widget_type == "animation":
            return cls(
                {
                    "name": f"Icon{control_id}",
                    "id": str(control_id),
                    "type": "animation",
                    "icon": "1",
                    "press_notify": "3",
                    "step": "20",
                    "frame_list": "",
                    "auto_play": "1",
                    "visible": "1",
                    "interval": "1000",
                    "xOffset": str(x),
                    "yOffset": str(y),
                    "width": "120",
                    "height": "70",
                }
            )
        if widget_type == "rtc":
            return cls(
                {
                    "name": f"RTC{control_id}",
                    "id": str(control_id),
                    "type": "rtc",
                    "format": "1",
                    "format_string": "%y-%n-%d %h:%m:%s",
                    "font": "12",
                    "fore_color": "255;255;255",
                    "input": "0",
                    "xOffset": str(x),
                    "yOffset": str(y),
                    "width": "320",
                    "height": "40",
                    "timer": "60",
                }
            )
        if widget_type == "menu":
            return cls(
                {
                    "name": f"Menu{control_id}",
                    "id": str(control_id),
                    "type": "menu",
                    "url_down": "",
                    "url_up": "",
                    "xOffset": str(x),
                    "yOffset": str(y),
                    "width": "140",
                    "height": "200",
                    "cut_up": "0",
                    "cut_up_offset_x": "0",
                    "cut_up_offset_y": "0",
                    "cut_down": "0",
                    "cut_down_offset_x": "0",
                    "cut_down_offset_y": "0",
                    "style": "0",
                    "direction": "0",
                    "notify": "0",
                    "count": "3",
                    "multi_lang": "0",
                    "options": "选项1;选项2;选项3;",
                    "menu_type": "0",
                    "font": "10",
                    "bk_color": "192;192;192",
                    "fore_color": "0;0;255",
                }
            )
        return cls(
            {
                "name": f"{widget_type}_{control_id}",
                "id": str(control_id),
                "type": widget_type,
                "xOffset": str(x),
                "yOffset": str(y),
                "width": "120",
                "height": "40",
            }
        )


@dataclass
class DrawPage:
    relative_path: str
    attrs: dict[str, str]
    items: list[WidgetItem] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.attrs.get("name", Path(self.relative_path).stem)

    @name.setter
    def name(self, val: str) -> None:
        self.attrs["name"] = val

    @property
    def width(self) -> int:
        return int(self.attrs.get("width", "1024"))

    @property
    def height(self) -> int:
        return int(self.attrs.get("height", "600"))

    @property
    def bk_transparent(self) -> bool:
        return self.attrs.get("bk_transparent", "0") == "1"

    @property
    def bk_image(self) -> str:
        return self.attrs.get("bk_image", "")

    @property
    def bk_color(self) -> str:
        return self.attrs.get("bk_color", "0;0;255")

    def next_control_id(self) -> int:
        used = {it.control_id for it in self.items}
        cid = 1
        while cid in used:
            cid += 1
        return cid

    @classmethod
    def load(cls, project_dir: Path, relative_path: str) -> "DrawPage":
        full = resolve_project_path(project_dir, relative_path)
        if full is None or not full.exists():
            return cls(
                relative_path=relative_path,
                attrs={
                    "name": Path(relative_path).stem,
                    "bk_transparent": "0",
                    "bk_color": "0;0;255",
                    "bk_image": "",
                    "size_option": "0",
                    "width": "1024",
                    "height": "600",
                },
                items=[],
            )
        raw = full.read_bytes()
        for enc in ("utf-8-sig", "gbk", "utf-8"):
            try:
                root = ET.fromstring(raw.decode(enc))
                break
            except Exception:
                continue
        else:
            raise ValueError(f"Failed to parse .tft XML: {full}")
        items = [WidgetItem(dict(elem.attrib)) for elem in root.findall("item")]
        return cls(relative_path=relative_path, attrs=dict(root.attrib), items=items)

    def save(self, project_dir: Path) -> None:
        full = project_dir / win_to_rel_path(self.relative_path)
        full.parent.mkdir(parents=True, exist_ok=True)
        root = ET.Element("DrawPage", self.attrs)
        for it in self.items:
            ET.SubElement(root, "item", it.attrs)
        full.write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")


@dataclass
class VisualTFTProject:
    project_file: Path
    attrs: dict[str, str]
    pages: list[DrawPage] = field(default_factory=list)
    font_config: FontConfig = field(default_factory=FontConfig.default)
    lua_script: str = ""

    @property
    def project_dir(self) -> Path:
        return self.project_file.parent

    @property
    def name(self) -> str:
        return self.attrs.get("Name", self.project_file.stem)

    @property
    def device_type_id(self) -> int:
        return int(self.attrs.get("DeviceType", "19021"))

    @property
    def device(self) -> DeviceModel:
        return get_device_catalog().get(self.device_type_id)

    @property
    def baudrate(self) -> int:
        idx = int(self.attrs.get("DeviceBaudRate", "3"))
        return BAUDRATE_TABLE.get(idx, 9600)

    @property
    def startup_page_name(self) -> str:
        return self.attrs.get("StartupPage", self.pages[0].name if self.pages else "")

    @property
    def startup_page_index(self) -> int:
        target = self.startup_page_name
        for i, p in enumerate(self.pages):
            if p.name == target:
                return i
        return 0

    def page_index_by_name(self, name: str) -> int | None:
        if not name:
            return None
        for i, p in enumerate(self.pages):
            if p.name == name:
                return i
        return None

    @classmethod
    def load(cls, tftprj_path: str | Path) -> "VisualTFTProject":
        p = Path(tftprj_path).resolve()
        raw = p.read_bytes()
        for enc in ("utf-8-sig", "gbk", "utf-8"):
            try:
                root = ET.fromstring(raw.decode(enc))
                break
            except Exception:
                continue
        else:
            raise ValueError(f"Unable to parse .tftprj XML: {p}")

        pages: list[DrawPage] = []
        pages_node = root.find("Pages")
        if pages_node is not None:
            for pe in pages_node.findall("Page"):
                rel = pe.attrib.get("RelativePath", "")
                if rel:
                    pages.append(DrawPage.load(p.parent, rel))

        font_xml = resolve_project_path(p.parent, "Font/fonts.xml")
        font_cfg = FontConfig.load(font_xml) if font_xml else FontConfig.default()

        lua_path = resolve_project_path(p.parent, "main.lua")
        lua_text = ""
        if lua_path and lua_path.exists():
            lua_raw = lua_path.read_bytes()
            for enc in ("utf-8-sig", "gbk", "utf-8"):
                try:
                    lua_text = lua_raw.decode(enc)
                    break
                except Exception:
                    continue

        return cls(
            project_file=p,
            attrs=dict(root.attrib),
            pages=pages,
            font_config=font_cfg,
            lua_script=lua_text,
        )

    @classmethod
    def create_new(cls, target_dir: str | Path, name: str, device_type_id: int = 19021) -> "VisualTFTProject":
        d = Path(target_dir).resolve()
        d.mkdir(parents=True, exist_ok=True)
        (d / "Images").mkdir(exist_ok=True)
        (d / "Font").mkdir(exist_ok=True)

        dev = get_device_catalog().get(device_type_id)
        prj_file = d / f"{name}.tftprj"
        page0 = DrawPage(
            relative_path="P00_主界面.tft",
            attrs={
                "name": "P00_主界面",
                "bk_transparent": "0",
                "bk_color": "15;23;42",
                "bk_image": "",
                "size_option": "0",
                "width": str(dev.width),
                "height": str(dev.height),
            },
            items=[],
        )
        prj = cls(
            project_file=prj_file,
            attrs={
                "Name": name,
                "OutputDirectory": "output\\",
                "StartupPage": "P00_主界面",
                "StartupAction": "",
                "StartupActionLoop": "1",
                "DeviceType": str(dev.type_id),
                "DeviceEnableControl": "1",
                "DeviceEnableTouchPane": "1",
                "DeviceEnableBuzzer": "2",
                "DeviceEnableCRC": "0",
                "DeviceBaudRate": "3",
                "DeviceCoordinateUpdateMode": "4",
                "DeviceControlNotify": "1",
                "DeviceScreenNotify": "1",
                "DeviceScreenRvs": "0",
                "DeviceBacklightAutoControl": "1",
                "DeviceBacklightTime": "60",
                "DeviceBacklightOn": "255",
                "DeviceBacklightOff": "0",
                "DeviceBacklightNotify": "1",
                "DeviceLockConfig": "1",
                "DeviceStartupVoice": "0",
                "DeviceVoiceVolume": "100",
                "DHCP": "0",
                "IPAddress": "192.168.1.100",
                "NetMask": "255.255.255.0",
                "Gateway": "192.168.1.1",
                "DNS": "192.168.1.1",
                "NetworkMode": "0",
                "ServerAddress": "192.168.1.200",
                "ServicePort": "5050",
                "ServerPort": "5050",
                "NetworkTransfer": "0",
                "WifiMode": "0",
                "WifiSSID": "",
                "WifiPassword": "",
                "EnableKeysound": "0",
                "Version": "1.0",
                "LUAPrecompile": "0",
            },
            pages=[page0],
            font_config=FontConfig.default(),
            lua_script="function on_init()\nend\n",
        )
        prj.save()
        return prj

    def save(self) -> None:
        self.project_dir.mkdir(parents=True, exist_ok=True)
        root = ET.Element("VisualTFT", self.attrs)
        pages_node = ET.SubElement(root, "Pages")
        for p in self.pages:
            ET.SubElement(pages_node, "Page", {"RelativePath": p.relative_path})
            p.save(self.project_dir)
        ET.SubElement(root, "Images")
        ET.SubElement(root, "Waves")
        ET.indent(root, space="  ")
        xml_body = '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
        self.project_file.write_text(xml_body, encoding="utf-8")

        self.font_config.save(self.project_dir / "Font" / "fonts.xml")
        if self.lua_script:
            (self.project_dir / "main.lua").write_text(self.lua_script, encoding="utf-8")

    def import_image(self, src_path: str | Path) -> str:
        """Copy an external image into Images/ and return its Windows-style relative path."""
        src = Path(src_path)
        images_dir = self.project_dir / "Images"
        images_dir.mkdir(parents=True, exist_ok=True)
        dst = images_dir / src.name
        if src.resolve() != dst.resolve():
            shutil.copy2(src, dst)
        return rel_to_win_path(Path("Images") / dst.name)
