"""Self-contained synthetic VisualTFT project fixtures for unit tests."""

from __future__ import annotations

from pathlib import Path
from PIL import Image

from visualtft_linux.core.icon_codec import save_icon
from visualtft_linux.core.project import DrawPage, VisualTFTProject, WidgetItem

# Distinct RGBA pixels per frame so ARGB vs BGRA channel swaps are immediately caught.
SAMPLE_ICON_PIXELS: tuple[tuple[int, int, int, int], ...] = (
    (0x11, 0x22, 0x33, 0x80),  # Frame 0: semi-transparent
    (0xFE, 0x40, 0x10, 0xC0),  # Frame 1: semi-transparent warm tone
    (0x05, 0x77, 0xEE, 0xFF),  # Frame 2: opaque cool tone
)


def create_sample_argb_icon(icon_path: Path, size: tuple[int, int] = (16, 12)) -> Path:
    """Create a 3-frame 32-bit ARGB .icon file with deterministic pixel colors."""
    icon_path.parent.mkdir(parents=True, exist_ok=True)
    frames = [Image.new("RGBA", size, color) for color in SAMPLE_ICON_PIXELS]
    save_icon(icon_path, frames)
    return icon_path


def build_minimal_project(root_dir: Path) -> tuple[VisualTFTProject, Path]:
    """Build a minimal valid 2-page VisualTFT project inside root_dir.

    Includes:
    - Page 0 (P00_Home): PNG background, static text, rolling text_display (id=2),
      navigation button (id=3 -> P01_Detail), 3-frame ARGB .icon animation (id=4), RTC (id=5).
    - Page 1 (P01_Detail): solid background, 3-frame ARGB .icon animation (id=2),
      text_display (id=3), popup menu trigger button (id=4), menu (id=5).
    - main.lua: on_init() setting text roll speed 40 on screen 0 control 2.
    """
    prj = VisualTFTProject.create_new(root_dir, "demo_hmi", device_type_id=19021)

    images_dir = root_dir / "Images"
    bg_path = images_dir / "bg.png"
    Image.new("RGB", (32, 24), (18, 36, 72)).save(bg_path, format="PNG")

    icon_path = create_sample_argb_icon(images_dir / "status.icon", size=(16, 12))

    page0 = DrawPage(
        relative_path="P00_Home.tft",
        attrs={
            "name": "P00_Home",
            "bk_transparent": "0",
            "bk_color": "15;23;42",
            "bk_image": "Images\\bg.png",
            "size_option": "0",
            "width": "1024",
            "height": "600",
        },
        items=[
            WidgetItem.create_default("text", control_id=1, x=20, y=20),
            WidgetItem.create_default("text_display", control_id=2, x=20, y=80),
            WidgetItem.create_default("button", control_id=3, x=220, y=80),
            WidgetItem.create_default("animation", control_id=4, x=400, y=80),
            WidgetItem.create_default("rtc", control_id=5, x=20, y=160),
        ],
    )
    page0.items[0].attrs["text"] = "Demo HMI"
    page0.items[1].attrs["text"] = "0.00"
    page0.items[2].attrs["switch"] = "P01_Detail"
    page0.items[2].attrs["text_state_up"] = "Detail"
    page0.items[3].attrs["frame_list"] = "Images\\status.icon"
    page0.items[3].attrs["width"] = "16"
    page0.items[3].attrs["height"] = "12"

    page1 = DrawPage(
        relative_path="P01_Detail.tft",
        attrs={
            "name": "P01_Detail",
            "bk_transparent": "0",
            "bk_color": "20;40;60",
            "bk_image": "",
            "size_option": "0",
            "width": "1024",
            "height": "600",
        },
        items=[
            WidgetItem.create_default("animation", control_id=2, x=60, y=60),
            WidgetItem.create_default("text_display", control_id=3, x=200, y=60),
            WidgetItem.create_default("button", control_id=4, x=200, y=140),
            WidgetItem.create_default("menu", control_id=5, x=360, y=140),
        ],
    )
    page1.items[0].attrs["frame_list"] = "Images\\status.icon"
    page1.items[0].attrs["width"] = "16"
    page1.items[0].attrs["height"] = "12"
    page1.items[1].attrs["text"] = "INIT"
    page1.items[2].attrs["button_type"] = "4"
    page1.items[2].attrs["popup_menu_id"] = "5"
    page1.items[2].attrs["input_text_id"] = "3"
    page1.items[3].attrs["options"] = "ModeA;ModeB;ModeC;"

    # Remove initial default page file created by create_new if unused
    old_page = root_dir / "P00_主界面.tft"
    if old_page.exists():
        old_page.unlink()

    prj.pages = [page0, page1]
    prj.attrs["StartupPage"] = "P00_Home"
    prj.lua_script = "function on_init()\n    set_text_roll(0, 2, 40)\nend\n"
    prj.save()

    return VisualTFTProject.load(prj.project_file), icon_path
