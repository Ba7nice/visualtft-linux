"""Project & device hardware settings dialog (DeviceInfo.xml, UART, backlight, network)."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from visualtft_linux.core.devices import BAUDRATE_TABLE, get_device_catalog
from visualtft_linux.core.project import VisualTFTProject


class ProjectSettingsDialog(QDialog):
    def __init__(self, project: VisualTFTProject, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.setWindowTitle(f"工程与设备设置 - {project.name}")
        self.resize(560, 440)
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._build_device_tab(), "设备与串口")
        tabs.addTab(self._build_network_tab(), "网络 / WiFi (ctrlboard.ini)")
        lay.addWidget(tabs, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        ok_btn = QPushButton("应用并保存")
        ok_btn.clicked.connect(self._apply)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        row.addWidget(ok_btn)
        row.addWidget(cancel_btn)
        lay.addLayout(row)

    def _build_device_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        a = self.project.attrs

        self._name_edit = QLineEdit(self.project.name)
        form.addRow("工程名称:", self._name_edit)

        self._dev_combo = QComboBox()
        cat = get_device_catalog()
        cur_tid = self.project.device_type_id
        for dev in cat.devices:
            self._dev_combo.addItem(
                f"{dev.type_name} ({dev.width}x{dev.height}, {dev.category_label}, ID={dev.type_id})",
                dev.type_id,
            )
        idx = self._dev_combo.findData(cur_tid)
        if idx >= 0:
            self._dev_combo.setCurrentIndex(idx)
        form.addRow("串口屏型号:", self._dev_combo)

        self._startup_combo = QComboBox()
        for p in self.project.pages:
            self._startup_combo.addItem(p.name)
        self._startup_combo.setCurrentText(self.project.startup_page_name)
        form.addRow("开机画面:", self._startup_combo)

        self._baud_combo = QComboBox()
        for bidx, baud in sorted(BAUDRATE_TABLE.items()):
            self._baud_combo.addItem(f"{baud} bps", bidx)
        b_cur = self._baud_combo.findData(int(a.get("DeviceBaudRate", "3")))
        if b_cur >= 0:
            self._baud_combo.setCurrentIndex(b_cur)
        form.addRow("通信波特率:", self._baud_combo)

        self._crc_chk = QCheckBox("启用 CRC16 校验 (DeviceEnableCRC)")
        self._crc_chk.setChecked(a.get("DeviceEnableCRC", "0") == "1")
        form.addRow(self._crc_chk)

        self._bl_time = QSpinBox()
        self._bl_time.setRange(0, 65535)
        self._bl_time.setValue(int(a.get("DeviceBacklightTime", "60")))
        form.addRow("背光延时熄灭 (秒):", self._bl_time)

        self._vol = QSpinBox()
        self._vol.setRange(0, 100)
        self._vol.setValue(int(a.get("DeviceVoiceVolume", "100")))
        form.addRow("音量 (0-100):", self._vol)
        return w

    def _build_network_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        a = self.project.attrs

        self._dhcp = QCheckBox("启用 DHCP")
        self._dhcp.setChecked(a.get("DHCP", "0") == "1")
        form.addRow(self._dhcp)

        self._ip = QLineEdit(a.get("IPAddress", "192.168.1.100"))
        self._mask = QLineEdit(a.get("NetMask", "255.255.255.0"))
        self._gw = QLineEdit(a.get("Gateway", "192.168.1.1"))
        self._dns = QLineEdit(a.get("DNS", "192.168.1.1"))
        self._srv_ip = QLineEdit(a.get("ServerAddress", "192.168.1.200"))
        self._srv_port = QLineEdit(a.get("ServerPort", a.get("ServicePort", "5050")))
        self._ssid = QLineEdit(a.get("WifiSSID", ""))
        self._wpwd = QLineEdit(a.get("WifiPassword", ""))

        form.addRow("本地 IP:", self._ip)
        form.addRow("子网掩码:", self._mask)
        form.addRow("网关:", self._gw)
        form.addRow("DNS:", self._dns)
        form.addRow("远端服务器 IP:", self._srv_ip)
        form.addRow("服务器端口:", self._srv_port)
        form.addRow("WiFi SSID:", self._ssid)
        form.addRow("WiFi 密码:", self._wpwd)
        return w

    def _apply(self) -> None:
        a = self.project.attrs
        a["Name"] = self._name_edit.text().strip() or self.project.name
        a["DeviceType"] = str(self._dev_combo.currentData())
        a["StartupPage"] = self._startup_combo.currentText()
        a["DeviceBaudRate"] = str(self._baud_combo.currentData())
        a["DeviceEnableCRC"] = "1" if self._crc_chk.isChecked() else "0"
        a["DeviceBacklightTime"] = str(self._bl_time.value())
        a["DeviceVoiceVolume"] = str(self._vol.value())
        a["DHCP"] = "1" if self._dhcp.isChecked() else "0"
        a["IPAddress"] = self._ip.text().strip()
        a["NetMask"] = self._mask.text().strip()
        a["Gateway"] = self._gw.text().strip()
        a["DNS"] = self._dns.text().strip()
        a["ServerAddress"] = self._srv_ip.text().strip()
        a["ServerPort"] = self._srv_port.text().strip()
        a["ServicePort"] = self._srv_port.text().strip()
        a["WifiSSID"] = self._ssid.text().strip()
        a["WifiPassword"] = self._wpwd.text().strip()
        self.accept()
