"""Native Linux VisualTFT compiler producing output/* and dciot_build/private/*."""

from __future__ import annotations

from dataclasses import dataclass, field
import io
from pathlib import Path
import re
import shutil
import struct
import xml.etree.ElementTree as ET
import zlib

from PIL import Image

from visualtft_linux import ASSETS_DIR
from visualtft_linux.core.crc32_dacai import make_crc32_dacai_bytes
from visualtft_linux.core.hmi_protocol import (
    CMD_CLEAR_SCREEN,
    CMD_CONTROL_CREATE,
    CMD_DIS_AREA_IMAGE,
    CMD_DIS_FULL_IMAGE,
    CMD_DIS_TEXT,
    CMD_DIS_TEXT_REGION,
    CMD_SET_BCOLOR,
    CMD_SET_FCOLOR,
    CMD_SET_TEXT_SPACE,
    CTRL_ANIMATION,
    CTRL_BUTTON,
    CTRL_MENU,
    CTRL_RTC,
    CTRL_TEXT,
    build_frame,
    encode_gbk,
    parse_rgb_str,
    rgb888_to_rgb565,
)
from visualtft_linux.core.icon_codec import load_any_image_frames
from visualtft_linux.core.project import DrawPage, VisualTFTProject, WidgetItem, resolve_project_path

IMAGE_BASE_ADDR = 0x00B00000
FMT_RGB565_ZLIB = 0x04
FMT_RAW_PNG = 0x10
FMT_MULTIFRAME = 0x20


@dataclass
class CompiledImage:
    image_id: int
    rel_path: str
    abs_path: Path
    width: int
    height: int
    fmt: int
    frames: int
    payload: bytes


@dataclass
class CompileResult:
    success: bool
    output_dir: Path
    dciot_dir: Path
    page_count: int = 0
    image_count: int = 0
    control_count: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)


def _image_has_alpha(img: Image.Image) -> bool:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        alpha = rgba.getchannel("A")
        lo, _ = alpha.getextrema()
        return lo < 255
    return False


def _encode_rgb565_zlib(img: Image.Image) -> bytes:
    rgb = img.convert("RGB")
    raw = rgb.tobytes()
    # Fast vectorized RGB888 -> RGB565 LE conversion
    n = len(raw) // 3
    out = bytearray(n * 2)
    # Process via memoryview/int arithmetic
    r_bytes = raw[0::3]
    g_bytes = raw[1::3]
    b_bytes = raw[2::3]
    pack_into = struct.pack_into
    for i in range(n):
        v = ((r_bytes[i] & 0xF8) << 8) | ((g_bytes[i] & 0xFC) << 3) | (b_bytes[i] >> 3)
        out[i * 2] = v & 0xFF
        out[i * 2 + 1] = (v >> 8) & 0xFF
    return zlib.compress(bytes(out), level=6)


def _encode_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGBA").save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def _parse_hex_command_list(spec: str) -> bytes:
    """Parse VisualTFT custom_data_down/up strings like 'EE 82 FF FC FF FF ;'."""
    out = bytearray()
    for part in spec.split(";"):
        tokens = re.findall(r"[0-9A-Fa-f]{2}", part)
        if tokens:
            out.extend(int(t, 16) for t in tokens)
    return bytes(out)


class VisualTFTCompiler:
    def __init__(self, project: VisualTFTProject) -> None:
        self.project = project
        self.warnings: list[str] = []
        self.errors: list[str] = []
        self.logs: list[str] = []

    def compile(
        self,
        output_dir: Path | None = None,
        dciot_dir: Path | None = None,
    ) -> CompileResult:
        prj = self.project
        out_dir = output_dir or (prj.project_dir / "output")
        dc_dir = dciot_dir or (prj.project_dir / "dciot_build")
        private_dir = dc_dir / "private"
        bin_dir = private_dir / "bin"
        out_dir.mkdir(parents=True, exist_ok=True)
        bin_dir.mkdir(parents=True, exist_ok=True)

        self.logs.append(f"开始编译工程: {prj.name} ({prj.device.type_name}, {prj.device.width}x{prj.device.height})")

        # 1. Collect & encode images
        images, image_key_to_id = self._collect_and_encode_images()
        image_idx_bytes, image_bin_bytes = self._pack_images(images)
        self.logs.append(f"图片资源打包完成: {len(images)} 项, {len(image_bin_bytes):,} 字节")

        # 2. Build font.idx
        font_idx_bytes = self._build_font_idx()
        self.logs.append(f"字库索引生成完成: {len(prj.font_config.fonts)} 项 ({len(font_idx_bytes)} 字节)")

        # 3. Build screen.bin + control statistics
        screen_bin_bytes, ctrl_counts = self._build_screen_bin(image_key_to_id)
        total_ctrls = sum(ctrl_counts.values())
        self.logs.append(
            f"画面指令编译完成: {len(prj.pages)} 页, {total_ctrls} 个控件 ({len(screen_bin_bytes):,} 字节)"
        )

        # 4. System resource (system.bin) & pinyin.bin
        system_bin_bytes = self._load_system_bin()
        pinyin_bin_bytes = self._load_pinyin_bin()

        # 5. Build ctrlboard.ini & ctrlboard.ini.crc
        ctrlboard_ini_bytes = self._build_ctrlboard_ini()
        ctrlboard_crc_bytes = make_crc32_dacai_bytes(ctrlboard_ini_bytes)

        # 6. Write output/* files
        stem = prj.name
        (out_dir / f"{stem}.fidx").write_bytes(font_idx_bytes)
        (out_dir / f"{stem}.graidx").write_bytes(image_idx_bytes)
        (out_dir / f"{stem}.gwb").write_bytes(image_bin_bytes)
        (out_dir / f"{stem}.si").write_bytes(screen_bin_bytes)
        (out_dir / f"{stem}.sbin").write_bytes(system_bin_bytes)
        (out_dir / f"{stem}.pwi").write_bytes(b"")
        (out_dir / f"{stem}.tftres").write_text(self._build_tftres_xml(images), encoding="utf-8")
        (out_dir / "controls.xml").write_text(self._build_controls_xml(ctrl_counts), encoding="utf-8")
        (out_dir / "DefineID.h").write_bytes(self._build_define_id_h().encode("gbk", errors="replace"))
        (out_dir / "charset.txt").write_bytes(self._build_charset_txt().encode("gbk", errors="replace"))

        # 7. Write dciot_build/private/* files
        (bin_dir / "font.idx").write_bytes(font_idx_bytes)
        (bin_dir / "image.idx").write_bytes(image_idx_bytes)
        (bin_dir / "image.bin").write_bytes(image_bin_bytes)
        (bin_dir / "screen.bin").write_bytes(screen_bin_bytes)
        (bin_dir / "system.bin").write_bytes(system_bin_bytes)
        (bin_dir / "pinyin.bin").write_bytes(pinyin_bin_bytes)
        (private_dir / "ctrlboard.ini").write_bytes(ctrlboard_ini_bytes)
        (private_dir / "ctrlboard.ini.crc").write_bytes(ctrlboard_crc_bytes)

        # 8. Copy main.lua
        lua_src = resolve_project_path(prj.project_dir, "main.lua")
        if lua_src and lua_src.exists():
            shutil.copy2(lua_src, private_dir / "main.lua")
        elif prj.lua_script:
            (private_dir / "main.lua").write_text(prj.lua_script, encoding="utf-8")

        # 9. Copy TrueType font assets to output/truefont and dciot_build/private/truefont
        self._copy_truefont(out_dir / "truefont")
        self._copy_truefont(private_dir / "truefont")

        self.logs.append(f"dciot_build 固件目录已生成: {private_dir}")

        return CompileResult(
            success=len(self.errors) == 0,
            output_dir=out_dir,
            dciot_dir=dc_dir,
            page_count=len(prj.pages),
            image_count=len(images),
            control_count=total_ctrls,
            warnings=list(self.warnings),
            errors=list(self.errors),
            logs=list(self.logs),
        )

    # ------------------------------------------------------------------
    # Images
    # ------------------------------------------------------------------
    def _collect_and_encode_images(self) -> tuple[list[CompiledImage], dict[tuple[str, int, int, bool], int]]:
        prj = self.project
        images: list[CompiledImage] = []
        key_to_id: dict[tuple[str, int, int, bool], int] = {}

        def register(rel: str, w: int, h: int, force_opaque: bool = False) -> int:
            if not rel or not rel.strip():
                return 0xFFFF
            norm = rel.strip().replace("/", "\\").lower()
            key = (norm, w, h, force_opaque)
            if key in key_to_id:
                return key_to_id[key]
            abs_p = resolve_project_path(prj.project_dir, rel)
            if abs_p is None or not abs_p.exists():
                self.warnings.append(f"未找到图片资源: {rel}")
                return 0xFFFF
            img_id = len(images)
            compiled = self._encode_single_image(img_id, rel, abs_p, w, h, force_opaque)
            images.append(compiled)
            key_to_id[key] = img_id
            return img_id

        for page in prj.pages:
            if not page.bk_transparent and page.bk_image:
                register(page.bk_image, page.width, page.height, force_opaque=True)
            for it in page.items:
                t = it.widget_type
                if t == "image":
                    url = it.get_str("url")
                    if url:
                        is_popup_bg = page.bk_transparent and (
                            url.strip().replace("/", "\\").lower() == page.bk_image.strip().replace("/", "\\").lower()
                            or (it.width >= 400 and it.height >= 200 and it == page.items[0])
                        )
                        register(url, it.width, it.height, force_opaque=is_popup_bg)
                elif t == "button":
                    for attr_name in ("url_up", "url_down"):
                        u = it.get_str(attr_name)
                        if u:
                            register(u, it.width, it.height, force_opaque=False)
                elif t == "menu":
                    for attr_name in ("url_up", "url_down"):
                        u = it.get_str(attr_name)
                        if u:
                            register(u, it.width, it.height, force_opaque=False)
                elif t == "text_display":
                    u = it.get_str("bkg_image_path")
                    if u:
                        register(u, it.width, it.height, force_opaque=False)
                elif t == "animation":
                    u = it.get_str("frame_list")
                    if u:
                        register(u, it.width, it.height, force_opaque=False)

        return images, key_to_id

    def _encode_single_image(
        self,
        img_id: int,
        rel_path: str,
        abs_path: Path,
        w: int,
        h: int,
        force_opaque: bool,
    ) -> CompiledImage:
        suffix = abs_path.suffix.lower()
        if suffix in (".icon", ".gif"):
            frames = load_any_image_frames(abs_path)
            if len(frames) > 1 or suffix == ".icon":
                is_icon = suffix == ".icon"
                sub_blobs: list[bytes] = []
                sub_fmt = FMT_RAW_PNG if is_icon else FMT_RGB565_ZLIB
                for fr in frames:
                    resized = fr.resize((w, h), Image.Resampling.LANCZOS) if fr.size != (w, h) else fr
                    blob = _encode_png(resized) if is_icon else _encode_rgb565_zlib(resized)
                    sub_blobs.append(blob)
                header_size = len(sub_blobs) * 16
                sub_idx = bytearray()
                sub_data = bytearray()
                cursor = header_size
                for blob in sub_blobs:
                    sub_idx.extend(struct.pack("<HBIHHIB", 0, sub_fmt, cursor, w, h, len(blob), 0))
                    sub_data.extend(blob)
                    cursor += len(blob)
                payload = bytes(sub_idx + sub_data)
                return CompiledImage(
                    image_id=img_id,
                    rel_path=rel_path,
                    abs_path=abs_path,
                    width=w,
                    height=h,
                    fmt=FMT_MULTIFRAME,
                    frames=len(sub_blobs),
                    payload=payload,
                )

        with Image.open(abs_path) as im:
            has_alpha = (not force_opaque) and _image_has_alpha(im)
            resized = im.resize((w, h), Image.Resampling.LANCZOS) if im.size != (w, h) else im
            if has_alpha:
                fmt = FMT_RAW_PNG
                payload = _encode_png(resized)
            else:
                fmt = FMT_RGB565_ZLIB
                payload = _encode_rgb565_zlib(resized)
        return CompiledImage(
            image_id=img_id,
            rel_path=rel_path,
            abs_path=abs_path,
            width=w,
            height=h,
            fmt=fmt,
            frames=1,
            payload=payload,
        )

    def _pack_images(self, images: list[CompiledImage]) -> tuple[bytes, bytes]:
        idx_buf = bytearray()
        bin_buf = bytearray()
        offset = 0
        for img in images:
            addr = IMAGE_BASE_ADDR + offset
            idx_buf.extend(
                struct.pack(
                    "<HBIHHIB",
                    img.image_id,
                    img.fmt,
                    addr,
                    img.width,
                    img.height,
                    len(img.payload),
                    img.frames,
                )
            )
            bin_buf.extend(img.payload)
            offset += len(img.payload)
        return bytes(idx_buf), bytes(bin_buf)

    # ------------------------------------------------------------------
    # Fonts
    # ------------------------------------------------------------------
    def _build_font_idx(self) -> bytes:
        buf = bytearray()
        for f in sorted(self.project.font_config.fonts, key=lambda x: x.font_id):
            buf.extend(struct.pack("<BBBBI", f.font_id, f.font_type, f.width, f.height, 0))
        return bytes(buf)

    def _copy_truefont(self, dst_dir: Path) -> None:
        dst_dir.mkdir(parents=True, exist_ok=True)
        ttf_name = self.project.font_config.ttf or "wqyMicroHei.ttf"
        ttf_lower = ttf_name.lower()
        (dst_dir / "truefont.ini").write_bytes(f"[setting]\r\r\nfont0={ttf_lower}\r\r\n".encode("ascii"))

        # Search in project truefont, project Font, then bundled assets
        candidates = [
            resolve_project_path(self.project.project_dir, f"Font/{ttf_name}"),
            resolve_project_path(self.project.project_dir, f"dciot_build/private/truefont/{ttf_lower}"),
            resolve_project_path(self.project.project_dir, f"output/truefont/{ttf_lower}"),
            ASSETS_DIR / "font" / "truefont" / ttf_lower,
            ASSETS_DIR / "font" / "truefont" / "wqymicrohei.ttf",
        ]
        for c in candidates:
            if c is not None and c.exists():
                dst_ttf = dst_dir / ttf_lower
                if c.resolve() != dst_ttf.resolve():
                    shutil.copy2(c, dst_ttf)
                return

    # ------------------------------------------------------------------
    # screen.bin ("DC10")
    # ------------------------------------------------------------------
    def _build_screen_bin(
        self,
        image_key_to_id: dict[tuple[str, int, int, bool], int],
    ) -> tuple[bytes, dict[int, int]]:
        prj = self.project
        page_blobs: list[bytes] = []
        extra_blobs: list[bytes] = []
        ctrl_counts: dict[int, int] = {}

        # Extra[0] is always startup page switch command (0xB2 <startup_page_id:u16be>)
        startup_idx = prj.startup_page_index
        extra_blobs.append(build_frame(struct.pack(">BH", 0xB2, startup_idx)))

        def lookup_img(rel: str, w: int, h: int, force_opaque: bool = False) -> int:
            if not rel or not rel.strip():
                return 0xFFFF
            return image_key_to_id.get((rel.strip().replace("/", "\\").lower(), w, h, force_opaque), 0xFFFF)

        for page in prj.pages:
            pbuf = bytearray()
            # Background instruction
            if not page.bk_transparent:
                if page.bk_image:
                    bg_id = lookup_img(page.bk_image, page.width, page.height, force_opaque=True)
                    if bg_id != 0xFFFF:
                        pbuf.extend(build_frame(struct.pack(">BHB", CMD_DIS_FULL_IMAGE, bg_id, 0)))
                else:
                    bk565 = rgb888_to_rgb565(*parse_rgb_str(page.bk_color, (0, 0, 255)))
                    pbuf.extend(build_frame(struct.pack(">BH", CMD_SET_BCOLOR, bk565)))
                    pbuf.extend(build_frame(bytes([CMD_CLEAR_SCREEN])))

            for it in page.items:
                t = it.widget_type
                if t == "image":
                    u = it.get_str("url")
                    is_popup_bg = page.bk_transparent and (
                        u.strip().replace("/", "\\").lower() == page.bk_image.strip().replace("/", "\\").lower()
                        or (it.width >= 400 and it.height >= 200 and it == page.items[0])
                    )
                    img_id = lookup_img(u, it.width, it.height, force_opaque=is_popup_bg)
                    if img_id != 0xFFFF:
                        mask = 1  # mask_enable=1 matches VisualTFT output
                        pbuf.extend(
                            build_frame(
                                struct.pack(">BHHHB", CMD_DIS_AREA_IMAGE, it.x, it.y, img_id, mask)
                            )
                        )
                elif t == "text":
                    pbuf.extend(self._compile_static_text(it))
                elif t == "button":
                    ctrl_counts[CTRL_BUTTON] = ctrl_counts.get(CTRL_BUTTON, 0) + 1
                    pbuf.extend(self._compile_button(it, lookup_img, extra_blobs))
                elif t == "text_display":
                    ctrl_counts[CTRL_TEXT] = ctrl_counts.get(CTRL_TEXT, 0) + 1
                    pbuf.extend(self._compile_text_display(it, lookup_img))
                elif t == "animation":
                    ctrl_counts[CTRL_ANIMATION] = ctrl_counts.get(CTRL_ANIMATION, 0) + 1
                    pbuf.extend(self._compile_animation(it, lookup_img))
                elif t == "rtc":
                    ctrl_counts[CTRL_RTC] = ctrl_counts.get(CTRL_RTC, 0) + 1
                    pbuf.extend(self._compile_rtc(it))
                elif t == "menu":
                    ctrl_counts[CTRL_MENU] = ctrl_counts.get(CTRL_MENU, 0) + 1
                    pbuf.extend(self._compile_menu(it, lookup_img))
                else:
                    self.warnings.append(f"页面 {page.name} 控件 {it.name} 类型 '{t}' 暂以基础占位编译")

            page_blobs.append(bytes(pbuf))

        # Assemble DC10 binary layout
        header_size = 0x88
        page_table_size = len(page_blobs) * 8
        extra_table_off = header_size + page_table_size
        extra_table_size = len(extra_blobs) * 8
        payload_off = extra_table_off + extra_table_size

        page_table = bytearray()
        extra_table = bytearray()
        payload = bytearray()
        cursor = payload_off

        for blob in page_blobs:
            page_table.extend(struct.pack("<II", len(blob), cursor))
            payload.extend(blob)
            cursor += len(blob)

        for blob in extra_blobs:
            extra_table.extend(struct.pack("<II", len(blob), cursor))
            payload.extend(blob)
            cursor += len(blob)

        total_size = cursor
        payload_size = len(payload)

        # Build 0x88-byte header
        hdr = bytearray(header_size)
        hdr[0:4] = b"DC10"
        struct.pack_into(
            "<IIIIIIIIIII",
            hdr,
            0x0C,
            1,  # version/flags
            len(page_blobs),
            page_table_size,
            header_size,
            len(extra_blobs),
            extra_table_size,
            extra_table_off,
            payload_size,
            payload_off,
            0,
            total_size,
        )

        # Build MJK system config block at 0x58..0x87
        a = prj.attrs
        coord_mode = int(a.get("DeviceCoordinateUpdateMode", "4")) & 0xFF
        baud_idx = int(a.get("DeviceBaudRate", "3")) & 0xFF
        # Flags byte at 0x5D: buzzer/touch/control/crc
        buzzer = int(a.get("DeviceEnableBuzzer", "2")) & 0x03
        touch = int(a.get("DeviceEnableTouchPane", "1")) & 0x01
        ctrl_en = int(a.get("DeviceEnableControl", "1")) & 0x01
        crc_en = int(a.get("DeviceEnableCRC", "0")) & 0x01
        sys_flags = (buzzer << 1) if buzzer else 0
        if crc_en:
            sys_flags |= 0x80
        if not touch:
            sys_flags |= 0x40
        ctrl_notify = int(a.get("DeviceControlNotify", "1")) & 0xFF
        screen_notify = int(a.get("DeviceScreenNotify", "1")) & 0xFF
        bl_time = int(a.get("DeviceBacklightTime", "60")) & 0xFFFF
        bl_off = int(a.get("DeviceBacklightOff", "0")) & 0xFF
        bl_on = int(a.get("DeviceBacklightOn", "255")) & 0xFF
        bl_auto = int(a.get("DeviceBacklightAutoControl", "1")) & 0x01
        bl_notify = int(a.get("DeviceBacklightNotify", "1")) & 0x01
        lock_cfg = int(a.get("DeviceLockConfig", "1")) & 0x01
        misc_mask = (0x80 if lock_cfg else 0) | (0x10 if bl_notify else 0) | (0x01 if bl_auto else 0)
        startup_loop = int(a.get("StartupActionLoop", "1")) & 0xFF
        compat_rot = int(a.get("CompatibleScreenRotate", "1")) & 0xFF
        fast_ref = int(a.get("FastRefreshScreen", "0")) & 0xFF
        sliding_range = int(a.get("EnableSlidingRange", "1")) & 0xFF

        hdr[0x58:0x5B] = b"MJK"
        hdr[0x5B] = coord_mode
        hdr[0x5C] = baud_idx
        hdr[0x5D] = sys_flags
        hdr[0x5E] = ctrl_notify
        hdr[0x5F] = screen_notify
        struct.pack_into("<H", hdr, 0x60, bl_time)
        hdr[0x62] = bl_off
        hdr[0x63] = bl_on
        hdr[0x64] = misc_mask
        hdr[0x65] = startup_loop
        hdr[0x66] = compat_rot
        hdr[0x67] = fast_ref
        hdr[0x68] = sliding_range
        # Store deterministic signature/checksum at 0x84..0x87
        struct.pack_into("<I", hdr, 0x84, zlib.crc32(bytes(payload)) & 0xFFFFFFFF)

        return bytes(hdr + page_table + extra_table + payload), ctrl_counts

    def _compile_static_text(self, it: WidgetItem) -> bytes:
        out = bytearray()
        fore565 = rgb888_to_rgb565(*parse_rgb_str(it.get_str("fore_color"), (255, 255, 255)))
        out.extend(build_frame(struct.pack(">BH", CMD_SET_FCOLOR, fore565)))

        align_h = it.get_int("text_align", 0)
        align_v = it.get_int("text_align_v", 0)
        align_byte = ((align_v & 0x03) << 2) | (align_h & 0x03)
        out.extend(
            build_frame(struct.pack(">BBHHB", CMD_DIS_TEXT_REGION, 1, it.width, it.height, align_byte))
        )
        col_gap = it.get_int("col_gap", 0) & 0xFF
        row_gap = it.get_int("row_gap", 0) & 0xFF
        out.extend(build_frame(struct.pack(">BBB", CMD_SET_TEXT_SPACE, col_gap, row_gap)))

        show_bk = it.get_int("show_bk", 0) & 0xFF
        font_id = it.get_int("font", 0) & 0xFF
        txt_bytes = encode_gbk(it.get_str("text", ""))
        out.extend(
            build_frame(struct.pack(">BHHBB", CMD_DIS_TEXT, it.x, it.y, show_bk, font_id) + txt_bytes)
        )
        return bytes(out)

    def _compile_button(
        self,
        it: WidgetItem,
        lookup_img,
        extra_blobs: list[bytes],
    ) -> bytes:
        img_up = lookup_img(it.get_str("url_up"), it.width, it.height, False)
        img_down = lookup_img(it.get_str("url_down"), it.width, it.height, False)
        cut_up_x = it.get_int("cut_up_offset_x", 0)
        cut_up_y = it.get_int("cut_up_offset_y", 0)
        cut_down_x = it.get_int("cut_down_offset_x", 0)
        cut_down_y = it.get_int("cut_down_offset_y", 0)

        btn_type = it.get_int("button_type", 0) & 0xFF
        need_login = it.get_int("need_login", 0) & 0x01
        notify_disable = it.get_int("notify_disable", 0) & 0x01
        input_text_id = it.get_int("input_text_id", 0) & 0xFF

        if btn_type == 4:
            target_id = it.get_int("popup_menu_id", 0) & 0xFFFF
        else:
            sw = it.get_str("switch", "")
            idx = self.project.page_index_by_name(sw)
            target_id = idx if idx is not None else 0xFFFF

        flags1 = 0x10 if need_login else 0x00
        notify_flags = 0x02 if notify_disable else 0x00

        payload = bytearray(
            struct.pack(
                ">BHBHHHHHHHHHHBHBBB",
                CMD_CONTROL_CREATE,
                it.control_id,
                CTRL_BUTTON,
                it.x,
                it.y,
                it.width,
                it.height,
                img_up,
                cut_up_x,
                cut_up_y,
                img_down,
                cut_down_x,
                cut_down_y,
                btn_type,
                target_id,
                flags1,
                input_text_id,
                notify_flags,
            )
        )

        if btn_type == 1:
            custom_down = _parse_hex_command_list(it.get_str("custom_data_down", ""))
            delay_10ms = max(0, it.get_int("external_data_delay", 100) // 10)
            action_blob = custom_down + build_frame(struct.pack(">BH", 0xB4, delay_10ms))
            if action_blob in extra_blobs:
                extra_idx = extra_blobs.index(action_blob)
            else:
                extra_idx = len(extra_blobs)
                extra_blobs.append(action_blob)
            payload.extend(struct.pack("<HH", extra_idx, 2))

        if need_login:
            pwd_val = it.get_int("login_password", 888888) & 0xFFFFFFFF
            payload.extend(struct.pack(">I", pwd_val))

        return build_frame(bytes(payload))

    def _compile_text_display(self, it: WidgetItem, lookup_img) -> bytes:
        font_id = it.get_int("font", 10) & 0xFF
        show_bkg_style = it.get_int("show_bkg_style", 0) & 0xFF
        bkg_565 = rgb888_to_rgb565(*parse_rgb_str(it.get_str("bkg_color"), (0, 255, 0)))
        bkg_img_id = lookup_img(it.get_str("bkg_image_path"), it.width, it.height, False)
        fore_565 = rgb888_to_rgb565(*parse_rgb_str(it.get_str("fore_color"), (255, 255, 255)))

        value_limit = it.get_int("value_limit", 0) & 0x01
        password = it.get_int("password", 0) & 0x01
        focus_rect = it.get_int("focus_rect", 0) & 0x01
        opt_flags = (value_limit << 2) | (password << 1) | focus_rect

        input_mode = it.get_int("input_mode", 0) & 0xFF
        text_type = it.get_int("text_type", 0) & 0x0F
        value_prec = it.get_int("value_precision", 0) & 0x0F
        type_byte = (value_prec << 4) | text_type

        align_h = it.get_int("text_align", 0) & 0x03
        align_v = it.get_int("text_align_v", 0) & 0x03
        align_byte = (align_v << 2) | align_h

        text_len_max = it.get_int("text_len_max", 255) & 0xFF
        txt_bytes = encode_gbk(it.get_str("text", ""))[:255]
        max_val = it.get_float("max_value", 100.0)
        min_val = it.get_float("min_value", 0.0)

        payload = (
            struct.pack(
                ">BHBHHHHBBHHHBBBBBB",
                CMD_CONTROL_CREATE,
                it.control_id,
                CTRL_TEXT,
                it.x,
                it.y,
                it.width,
                it.height,
                font_id,
                show_bkg_style,
                bkg_565,
                bkg_img_id,
                fore_565,
                opt_flags,
                input_mode,
                type_byte,
                align_byte,
                text_len_max,
                len(txt_bytes),
            )
            + txt_bytes
            + b"\x00"
            + struct.pack("<dd", max_val, min_val)
        )
        return build_frame(payload)

    def _compile_animation(self, it: WidgetItem, lookup_img) -> bytes:
        img_id = lookup_img(it.get_str("frame_list"), it.width, it.height, False)
        is_icon = it.get_int("icon", 0) == 1
        auto_play = it.get_int("auto_play", 1) == 1
        flags = 0x08 if is_icon else (0x01 if auto_play else 0x00)
        interval_ticks = it.get_int("interval", 1000) // 10
        visible = it.get_int("visible", 1) & 0xFF
        press_notify = it.get_int("press_notify", 3) & 0xFF
        step = it.get_int("step", 20) & 0xFF

        payload = struct.pack(
            ">BHBHHHHHBHBBBB",
            CMD_CONTROL_CREATE,
            it.control_id,
            CTRL_ANIMATION,
            it.x,
            it.y,
            it.width,
            it.height,
            img_id,
            flags,
            interval_ticks,
            0,  # initial frame
            visible,
            press_notify,
            step,
        )
        return build_frame(payload)

    def _compile_rtc(self, it: WidgetItem) -> bytes:
        fmt = it.get_int("format", 1) & 0xFF
        font_id = it.get_int("font", 14) & 0xFF
        fore565 = rgb888_to_rgb565(*parse_rgb_str(it.get_str("fore_color"), (255, 255, 255)))
        inp = it.get_int("input", 0) & 0xFF
        timer_val = it.get_int("timer", 60) & 0xFFFF

        payload = struct.pack(
            ">BHBHHHHBBBBHBBBB",
            CMD_CONTROL_CREATE,
            it.control_id,
            CTRL_RTC,
            it.x,
            it.y,
            it.width,
            it.height,
            0,  # show_bk
            fmt,
            0,  # mode
            font_id,
            fore565,
            inp,
            0,
            0,
            0,
        ) + struct.pack("<H", timer_val)
        return build_frame(payload)

    def _compile_menu(self, it: WidgetItem, lookup_img) -> bytes:
        menu_type = it.get_int("menu_type", 0) & 0xFF
        font_id = it.get_int("font", 10) & 0xFF
        bk565 = rgb888_to_rgb565(*parse_rgb_str(it.get_str("bk_color"), (192, 192, 192)))
        fore565 = rgb888_to_rgb565(*parse_rgb_str(it.get_str("fore_color"), (0, 0, 255)))
        img_up = lookup_img(it.get_str("url_up"), it.width, it.height, False)
        img_down = lookup_img(it.get_str("url_down"), it.width, it.height, False)
        cut_up_x = it.get_int("cut_up_offset_x", 0)
        cut_up_y = it.get_int("cut_up_offset_y", 0)
        cut_down_x = it.get_int("cut_down_offset_x", 0)
        cut_down_y = it.get_int("cut_down_offset_y", 0)
        style = it.get_int("style", 0) & 0x03
        notify = it.get_int("notify", 0) & 0xFF
        direction = it.get_int("direction", 0) & 0xFF
        menu_flags = ((notify & 0x03) << 1) | style

        opts = [o for o in it.get_str("options", "").split(";") if o]
        count = len(opts)
        vis_count = it.get_int("count", count) or count

        payload = bytearray(
            struct.pack(
                ">BHBHHHHBBHHHHHHHHBBBB",
                CMD_CONTROL_CREATE,
                it.control_id,
                CTRL_MENU,
                it.x,
                it.y,
                it.width,
                it.height,
                menu_type,
                font_id,
                bk565,
                fore565,
                img_up,
                cut_up_x,
                cut_up_y,
                img_down,
                cut_down_x,
                cut_down_y,
                menu_flags,
                direction,
                count & 0xFF,
                vis_count & 0xFF,
            )
        )
        for opt in opts:
            b = encode_gbk(opt)[:255]
            payload.append(len(b))
            payload.extend(b)
        return build_frame(bytes(payload))

    # ------------------------------------------------------------------
    # System resources, ctrlboard.ini, metadata
    # ------------------------------------------------------------------
    def _load_system_bin(self) -> bytes:
        dev = self.project.device
        # Prefer matching bundled keyboard pack; fallback to project's existing system.bin
        candidates = [
            ASSETS_DIR / "system_bins" / f"system_kb_{dev.digital_keyboard_id}_{dev.full_keyboard_id}.bin",
            self.project.project_dir / "dciot_build" / "private" / "bin" / "system.bin",
            ASSETS_DIR / "system_bins" / "system_kb_5_13.bin",
        ]
        for c in candidates:
            if c.exists():
                return c.read_bytes()
        return b""

    def _load_pinyin_bin(self) -> bytes:
        p = ASSETS_DIR / "font" / "PINYIN.bin"
        if p.exists():
            return p.read_bytes()
        p2 = self.project.project_dir / "dciot_build" / "private" / "bin" / "pinyin.bin"
        return p2.read_bytes() if p2.exists() else b""

    def _build_ctrlboard_ini(self) -> bytes:
        a = self.project.attrs
        dev = self.project.device
        dhcp = "y" if a.get("DHCP", "0") == "1" else "n"
        ipaddr = a.get("IPAddress", "192.168.1.100")
        netmask = a.get("NetMask", "255.255.255.0")
        gw = a.get("Gateway", "192.168.1.1")
        dns = a.get("DNS", "192.168.1.1")
        server_port = a.get("ServerPort", a.get("ServicePort", "5050"))
        remote_ip = a.get("ServerAddress", "192.168.1.200")
        net_transfer = a.get("NetworkTransfer", "0")
        net_mode = a.get("NetworkMode", "0")
        baud = self.project.baudrate
        keysound = a.get("EnableKeysound", "0")
        volume = a.get("DeviceVoiceVolume", "100")
        wifi_mode = a.get("WifiMode", "0")
        ssid = a.get("WifiSSID", "")
        pwd = a.get("WifiPassword", "")

        lines = [
            "[tcpip]",
            f"dhcp={dhcp}",
            f"ipaddr={ipaddr}",
            f"netmask={netmask}",
            f"gw={gw}",
            f"dns={dns}",
            f"server_port={server_port}",
            f"remote_ip={remote_ip}",
            f"network_transfer={net_transfer}",
            f"network_mode={net_mode}",
            "",
            "[ctrlboard]",
            f"lcd_width={dev.width}",
            f"lcd_height={dev.height}",
            f"baudrate={baud}",
            f"enable_keysound={keysound}",
            f"audiolevel={volume}",
            "",
            "[wifi]",
            f"wifi_mode={wifi_mode}",
            f"ssid={ssid}",
            f"password={pwd}",
            "secumode=0",
            "",
        ]
        # Match Windows VisualTFT CRLF line endings
        return ("\r\n".join(lines) + "\r\n").encode("ascii", errors="ignore")

    def _build_tftres_xml(self, images: list[CompiledImage]) -> str:
        root = ET.Element("Resource")
        pages_el = ET.SubElement(root, "pages")
        for idx, p in enumerate(self.project.pages):
            ET.SubElement(pages_el, "page", {"name": p.name, "id": str(idx)})
        imgs_el = ET.SubElement(root, "images")
        for img in images:
            ET.SubElement(
                imgs_el,
                "image",
                {
                    "id": str(img.image_id),
                    "url": str(img.abs_path),
                    "effect_width": str(img.width),
                    "effect_height": str(img.height),
                },
            )
        ET.SubElement(root, "waves")
        ET.indent(root, space="    ")
        return ET.tostring(root, encoding="unicode") + "\n"

    def _build_controls_xml(self, ctrl_counts: dict[int, int]) -> str:
        total = sum(ctrl_counts.values())
        root = ET.Element("controls", {"count": str(total)})
        for ctype in sorted(ctrl_counts):
            ET.SubElement(root, "control", {"type": str(ctype), "count": str(ctrl_counts[ctype])})
        return ET.tostring(root, encoding="unicode")

    def _build_define_id_h(self) -> str:
        lines: list[str] = []
        for idx, page in enumerate(self.project.pages):
            lines.append(f"//画面【{page.name}】对应的画面ID")
            lines.append(f"#define  _SCREEN_{page.name.upper():<54} {idx}")
            lines.append("")

        prefix_map = {
            "button": "_BTN",
            "text_display": "_TXT",
            "animation": "_ICON",
            "rtc": "_RTC",
            "menu": "_MENU",
        }
        for page in self.project.pages:
            ctrl_items = [it for it in page.items if it.widget_type in prefix_map]
            if not ctrl_items:
                continue
            lines.append(f"//画面【{page.name}】中各控件对应的控件ID")
            for it in ctrl_items:
                pfx = prefix_map[it.widget_type]
                sym = f"{pfx}_{page.name.upper()}_{it.name.upper()}"
                lines.append(f"#define  {sym:<60} {it.control_id}")
            lines.append("")
        return "\r\n".join(lines) + "\r\n"

    def _build_charset_txt(self) -> str:
        base = (
            'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'
            '`1234567890-=[];\',./~!@#$%^&*()_+{}:"<>? 年月日时分秒星期一二三四五六日\r\n'
        )
        seen = set(base)
        extra: list[str] = []
        for p in self.project.pages:
            for it in p.items:
                for field_name in ("text", "options", "text_state_up", "text_state_down"):
                    for ch in it.get_str(field_name, ""):
                        if ch not in seen and ch not in ("\r", "\n", ";"):
                            seen.add(ch)
                            extra.append(ch)
        return base + "".join(extra)
