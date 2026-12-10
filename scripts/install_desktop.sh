#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
MIME_DIR="$HOME/.local/share/mime/packages"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"

mkdir -p "$BIN_DIR" "$APP_DIR" "$MIME_DIR" "$ICON_DIR"

# 1. Install executable launcher script in ~/.local/bin/visualtft-linux
cat > "$BIN_DIR/visualtft-linux" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$REPO_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m visualtft_linux "\$@"
EOF
chmod +x "$BIN_DIR/visualtft-linux"

# 2. Install SVG icon
cp "$REPO_DIR/assets/icons/visualtft-linux.svg" "$ICON_DIR/visualtft-linux.svg"

# 3. Register MIME type for *.tftprj
cat > "$MIME_DIR/visualtft-project.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-visualtft-project">
    <comment>VisualTFT Serial Screen Project</comment>
    <comment xml:lang="zh_CN">VisualTFT 串口屏工程</comment>
    <glob pattern="*.tftprj"/>
    <sub-class-of type="application/xml"/>
  </mime-type>
</mime-info>
EOF

# 4. Install .desktop application entry
cat > "$APP_DIR/visualtft-linux.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=VisualTFT Linux IDE
GenericName=Serial Screen IDE
Comment=Native Linux IDE, compiler, simulator, and downloader for Dacai VisualTFT
Comment[zh_CN]=大彩串口屏原生 Linux 集成开发环境（编辑、编译、模拟、下载）
Exec=$BIN_DIR/visualtft-linux %f
Icon=visualtft-linux
Terminal=false
Categories=Development;Electronics;IDE;
MimeType=application/x-visualtft-project;
StartupNotify=true
EOF
chmod +x "$APP_DIR/visualtft-linux.desktop"

# 5. Update desktop & MIME databases
update-mime-database "$HOME/.local/share/mime" 2>/dev/null || true
update-desktop-database "$APP_DIR" 2>/dev/null || true
xdg-mime default visualtft-linux.desktop application/x-visualtft-project 2>/dev/null || true
gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo "已安装 VisualTFT Linux 桌面集成:"
echo "  命令行启动器: $BIN_DIR/visualtft-linux"
echo "  应用菜单快捷方式: $APP_DIR/visualtft-linux.desktop"
echo "  .tftprj 文件关联: application/x-visualtft-project -> visualtft-linux.desktop"
echo ""
echo "如需免 sudo 使用 USB Loader (VID_1514:PID_5534)，可执行："
echo '  echo '\''SUBSYSTEM=="usb", ATTR{idVendor}=="1514", ATTR{idProduct}=="5534", MODE="0666", GROUP="plugdev"'\'' | sudo tee /etc/udev/rules.d/99-visualtft-loader.rules && sudo udevadm control --reload-rules && sudo udevadm trigger'
