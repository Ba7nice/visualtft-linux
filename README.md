# VisualTFT Linux (`visualtft-linux`)

面向广州大彩（GZDC）串口屏工程（`.tftprj` / `.tft`）的**原生 Linux 开源集成开发环境与命令行工具链**（Python + PyQt6）。无需 Windows 虚拟机或 Wine，即可在 Linux 上完成画面所见即所得编辑、固件编译、Linux PTY 虚拟串口屏联调以及 SD 卡 / 串口 / USB 下载烧录。

> **English Summary:** `visualtft-linux` is an unofficial, native Linux IDE, firmware compiler, virtual serial screen simulator (with Linux PTY virtual COM ports), and hardware downloader (SD card, UART serial, and libusb USB Loader) for Dacai (GZDC) VisualTFT `.tftprj` / `.tft` serial HMI projects, written in Python and PyQt6 and licensed under **GPL-3.0-or-later**. See [DISCLAIMER.md](DISCLAIMER.md) for non-affiliation and hardware flashing risk notices.

---

## 核心能力

1. **所见即所得画面编辑器（WYSIWYG IDE）**
   - 原生读写 `.tftprj`、`.tft`、`Font/fonts.xml`、`main.lua` 及 `Images/*.icon`（完整保留原厂 XML 属性与 Windows 相对路径约定，可与原厂工程双向互通）。
   - 支持画布缩放、控件拖拽与角点缩放、方向键微调、辅助对齐框、属性检查器（颜色 / 图片 / 字库 / 画面跳转选择器）、字库配置对话框、Lua 语法高亮编辑器以及内置全型号设备库（`assets/DeviceInfo.xml`）。
2. **原生固件编译器（`visualtft-linux compile`）**
   - 直接生成 `output/*`（`.fidx`、`.graidx`、`.gwb`、`.si`、`.sbin`、`.tftres`、`DefineID.h`、`controls.xml`、`charset.txt`）与 `dciot_build/private/*`（`bin/font.idx`、`bin/image.idx`、`bin/image.bin`、`bin/screen.bin`、`bin/system.bin`、`bin/pinyin.bin`、`ctrlboard.ini`、`ctrlboard.ini.crc`、`truefont/truefont.ini`、`main.lua`）。
   - 内置与大彩一致的 `MAKE_CRC32`（`ctrlboard.ini.crc`）、RGB565+zlib / PNG 图像打包以及 32-bit 多帧 `.icon` 编解码器。
   - 经多页面 M/KM 系列真实工程的黄金编译产物逐字节回归校验（`screen.bin` DC10/MJK 头与指令体、`font.idx`、`image.idx`、`system.bin`、`pinyin.bin`、`truefont.ini`、`ctrlboard.ini.crc`）。
3. **虚拟串口屏模拟器 + Linux PTY 联调（`visualtft-linux sim`）**
   - 自动创建 Linux 原生 PTY 虚拟串口 `/tmp/visualtft_vcom0 -> /dev/pts/N`，**无需 root 权限或额外虚拟串口驱动**，MCU 仿真程序、Python 脚本或串口调试工具可直接读写。
   - 同时支持绑定物理串口（`/dev/ttyUSB*`、`/dev/ttyACM*`）直连真实单片机进行联调。
   - 支持 `EE ... FF FC FF FF` 双向协议帧解析、按键切页/密码校验/弹出菜单、文本滚动（含常见 Lua `on_init()` 调用解析）、多帧 `.icon` / `.gif` 动画、实时 RTC 显示与十六进制收发监视器。
4. **物理下载与烧录（`visualtft-linux download`）**
   - **SD 卡 / U 盘导出**：自动检测 `/media` / `/run/media` / `/mnt` 移动存储，校验 `ctrlboard.ini.crc` 与关键文件完整性后导出 `private/` 目录。
   - **串口下载**：原生支持 `/dev/ttyUSB*`、`/dev/ttyACM*`，提供握手探测、Bootloader 帧封装与加速波特率分块传输。
   - **USB Loader 下载**：直接调用系统 `libusb-1.0` 驱动 USB Loader 设备（`VID_1514:PID_5534`），无需专有驱动安装包。

---

## 实机验证说明

本项目已在 **DC10600KM070**（M/KM 系列 7 寸 1024×600，DeviceType `19021`）真机上完成编译产物烧录与串口通信验证，并在代码层面固化了两项关键修正：

- **DC10600KM070 波特率分频实测表（`core/devices.py`）**：
  - 索引 `0..8`（`1200..230400`）与 `10`（`921600`）在实机上可稳定通信（`921600` 经压力测试通过）；
  - 索引 `9` 标称 `460800`（实机分频实测约 `437500`）；
  - 索引 `11..13` 在 `DC10600KM070` 上实测频率分别偏至约 `1093750`、`1600000`、`2187500`，与标准 `1000000` / CH340 兼容性存在偏差，因此工程下拉表默认收敛至 `0..10`（最高 `921600`）以避免选配不可用波特率。
- **32-bit `.icon` 像素通道序修正（`core/icon_codec.py`）**：
  - 确认 32bpp `.icon` 帧载荷的字节序为 **ARGB**（而非 BGRA），编解码器已按 ARGB 双向对齐并加入单元测试锁定，避免半透明图标在 IDE 预览、模拟器与编译后真机画面中出现红蓝通道互换或透明通道错位。

---

## 环境要求与安装

### 系统与依赖要求

- **操作系统**：Linux（Ubuntu / Debian / Arch / Fedora 等桌面或无头 CI 环境）
- **Python**：`>= 3.10`
- **Python 依赖**：`PyQt6 >= 6.4`、`Pillow >= 9.0`、`pyserial >= 3.5`、`lxml >= 4.9`
- **系统可选依赖**：使用 USB Loader 下载需系统已安装 `libusb-1.0`（Debian/Ubuntu：`sudo apt install libusb-1.0-0`）

### 安装步骤

```bash
# 1. 克隆仓库并进入目录
git clone https://github.com/Ba7nice/visualtft-linux.git
cd visualtft-linux

# 2. 以可编辑模式安装（注册 visualtft-linux 命令行入口）
pip install -e .

# 3. （可选）安装桌面菜单快捷方式、SVG 图标与 .tftprj 双击文件关联
bash scripts/install_desktop.sh
```

### 串口与 USB 权限配置（Linux）

- **串口权限（`dialout` 组）**：使用物理串口调试或 `--serial` 下载时，将当前用户加入 `dialout`（Arch 系为 `uucp`）用户组并重新登录：
  ```bash
  sudo usermod -aG dialout "$USER"
  ```
- **USB Loader udev 规则（免 `sudo` 使用 `VID_1514:PID_5534`）**：
  ```bash
  echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="1514", ATTR{idProduct}=="5534", MODE="0666", GROUP="plugdev"' \
    | sudo tee /etc/udev/rules.d/99-visualtft-loader.rules
  sudo udevadm control --reload-rules && sudo udevadm trigger
  ```

---

## CLI 命令大全

```bash
# 启动空白图形 IDE
visualtft-linux

# 启动图形 IDE 并直接打开指定工程
visualtft-linux /path/to/project.tftprj

# 命令行编译工程（默认输出到工程目录下的 output/ 与 dciot_build/）
visualtft-linux compile /path/to/project.tftprj

# 编译并指定自定义输出目录
visualtft-linux compile /path/to/project.tftprj --output /tmp/out --dciot /tmp/dciot

# 直接启动虚拟串口屏模拟器（自动创建 Linux PTY /tmp/visualtft_vcom0）
visualtft-linux sim /path/to/project.tftprj

# 编译并导出到 SD 卡 / U 盘根目录（生成 <挂载点>/private/）
visualtft-linux download /path/to/project.tftprj --sd /media/$USER/SDCARD

# 编译并通过串口下载（--baud 默认读取工程配置，--dl-baud 默认 460800）
visualtft-linux download /path/to/project.tftprj --serial /dev/ttyUSB0 --baud 115200 --dl-baud 460800

# 编译并通过 USB Loader (1514:5534) 下载
visualtft-linux download /path/to/project.tftprj --usb

# 查看完整帮助
visualtft-linux --help
```

---

## 运行测试

### 1. 自包含单元测试（无需外部工程）

仓库内置完全自包含的单元测试，临时构造最小合法 `.tftprj` / `.tft` 与 32-bit ARGB `.icon` 资产，覆盖 CRC32/CRC16、ARGB `.icon` 字节序往返、完整编译器输出与校验、SD 卡导出、HMI 协议帧解析、`SimulatorEngine` + Linux PTY 回路，以及 `QT_QPA_PLATFORM=offscreen` 离屏 PyQt6 IDE/模拟器冒烟渲染：

```bash
python3 -m unittest discover -s tests -v
```

### 2. 本地黄金工程逐字节回归测试（可选）

如果你本机持有原厂 VisualTFT 编译生成的参考工程（包含 `dciot_build/private/`），可通过环境变量触发逐字节回归比对：

```bash
VISUALTFT_GOLDEN_PROJECT=/path/to/your_project.tftprj \
  python3 -m unittest discover -s tests -v

# 如需同时对某个真实 .icon 文件做编解码往返校验，可额外指定：
VISUALTFT_GOLDEN_PROJECT=/path/to/your_project.tftprj \
VISUALTFT_GOLDEN_ICON=/path/to/your_project/Images/sample.icon \
  python3 -m unittest discover -s tests -v
```

未设置上述环境变量时，黄金工程回归用例会自动跳过（`skipped`），不影响自包含单测执行。

---

## 目录结构

```text
visualtft-linux/
├── visualtft_linux/
│   ├── __main__.py              # CLI 与 GUI 启动入口
│   ├── core/
│   │   ├── project.py           # .tftprj / .tft / fonts.xml / main.lua 数据模型
│   │   ├── compiler.py          # 原生固件编译器 (output/* & dciot_build/private/*)
│   │   ├── devices.py           # DeviceInfo.xml 设备库与波特率映射表
│   │   ├── hmi_protocol.py      # EE...FF FC FF FF 协议编解码与流解析器
│   │   ├── icon_codec.py        # 32-bit ARGB .icon 多帧图标编解码器
│   │   └── crc32_dacai.py       # MAKE_CRC32 (ctrlboard.ini.crc) & CRC16-MODBUS
│   ├── ide/                     # PyQt6 WYSIWYG 编辑器、画布、属性面板与工具对话框
│   ├── simulator/               # 虚拟串口屏状态机、Linux PTY 虚拟串口与模拟窗口
│   └── downloader/              # SD 卡导出、串口下载、USB Loader (libusb) 与下载界面
├── assets/                      # 设备库、指令定义、开源字体、键盘资源与 SVG 图标
├── scripts/install_desktop.sh   # Linux 桌面快捷方式与 .tftprj MIME 关联安装脚本
├── tests/                       # 自包含单元测试与环境变量驱动的黄金回归测试
├── pyproject.toml               # Python 打包配置
├── LICENSE                      # GNU General Public License v3.0 官方全文
└── DISCLAIMER.md                # 非官方声明、硬件烧录风险与版权移除说明
```

---

## 开源协议与免责声明

- **开源协议**：本项目因 GUI 依赖 PyQt6，整体采用 **GNU General Public License v3.0 or later（GPL-3.0-or-later）** 许可发布。Copyright (C) 2026 Ba7nice。完整协议正文见 [LICENSE](LICENSE)。
- **免责声明**：本项目为非官方社区开源工具，与广州大彩光电科技有限公司无任何隶属或授权关系；软件按“现状（AS IS）”提供，烧录硬件存在显示异常或变砖风险，生产部署前请务必在样机上充分验证。详情及第三方资产/版权移除说明请阅读 [DISCLAIMER.md](DISCLAIMER.md)。
