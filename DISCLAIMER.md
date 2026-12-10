# 免责声明与合规说明 / Disclaimer & Legal Notice

Copyright (C) 2026 Ba7nice. Licensed under the [GNU General Public License v3.0 or later](LICENSE).

---

## 中文说明

### 1. 非官方社区工具与商标声明

本项目（`visualtft-linux`）是由社区独立开发的开源工具，与**广州大彩光电科技有限公司（Guangzhou Dacai Optoelectronic Technology Co., Ltd.）**没有任何隶属、合作、授权或官方背书关系。

文中所提及的 `VisualTFT`、`大彩`、`GZDC`、`DCIoT` 及相关产品型号名称、商标、服务标志与标识均归其原权利人所有，在本项目中仅用于说明文件格式与硬件协议的兼容性。

### 2. “按现状提供”与无担保声明（AS IS / NO WARRANTY）

本软件依据 **GNU General Public License v3.0（GPL-3.0-or-later）** 开源，严格按照**“现状（AS IS）”**提供，不附带任何明示或默示的担保，包括但不限于适销性、特定用途适用性及不侵权的默示担保。

**硬件烧录与生产使用风险提示：**
- 本工具涉及串口屏固件编译、SD 卡/U 盘导出、串口（UART）下载、USB Loader 下载以及串口波特率分频参数配置等底层操作。
- 不同批次硬件、不同主控固件版本或不当的烧录/波特率配置可能导致屏幕显示异常、通信中断、配置丢失，甚至**设备无法启动或变砖（brick）**等风险。
- 在任何生产环境、工业现场或关键任务设备上使用之前，**务必先在非关键样机上完成充分验证并做好原厂工程与备份**。
- 在适用法律允许的最大范围内，作者及项目贡献者在任何情况下均不对因使用或无法使用本软件而导致的任何直接、间接、附带、特殊、惩罚性或后果性损害（包括硬件损坏、数据丢失、停机损失或商业损失）承担任何责任。

### 3. 第三方资产说明与版权移除机制（Notice & Takedown）

1. **开源字体资产**：
   - `assets/font/truefont/wqymicrohei.ttf` 为**文泉驿微米黑（WenQuanYi Micro Hei）**开源字体，采用 **Apache License 2.0 / GPLv3 with Font Exception** 双重许可，版权归文泉驿项目及其上游作者所有。
2. **兼容配置与参考二进制资产**：
   - 仓库内 `assets/` 目录下包含用于工程兼容与固件编译的设备描述表、指令配置表、输入法/键盘资源及默认配置文件。
   - **版权移除（Notice & Takedown）**：若任何权利人认为本仓库 `assets/` 目录中的任何兼容数据、配置文件或二进制资源涉及版权、商标或其他合法权益争议，请通过 [GitHub Issues](https://github.com/Ba7nice/visualtft-linux/issues) 联系项目维护者并提供相关权属说明，维护者将在核实后第一时间予以移除或替换。

---

## English Notice

### 1. Unofficial Community Tool & Trademarks

`visualtft-linux` is an independent, unofficial open-source community project. It is **not affiliated with, endorsed by, sponsored by, or officially connected to Guangzhou Dacai Optoelectronic Technology Co., Ltd. (广州大彩光电科技有限公司)**.

`VisualTFT`, `大彩`, `GZDC`, `DCIoT`, and all related product names, model numbers, and trademarks are the property of their respective owners and are referenced solely to describe compatibility.

### 2. Provided "AS IS" — No Warranty & Limitation of Liability

This software is distributed under the **GNU General Public License v3.0 or later (GPL-3.0-or-later)** on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied, including without limitation any warranties of merchantability, fitness for a particular purpose, or non-infringement.

**Hardware Flashing & Production Risk Warning:**
- Compiling display firmware, configuring UART baud-rate divisors, exporting SD card packages, and flashing hardware over Serial (UART) or USB Loader carry inherent risks of display malfunction, communication failure, configuration corruption, or **bricking the target hardware**.
- Always back up existing firmware/projects and thoroughly test generated images on non-critical prototype hardware before deploying to production or field equipment.
- In no event shall the author(s) or contributor(s) be liable for any direct, indirect, incidental, special, exemplary, or consequential damages (including hardware damage, data loss, or business interruption) arising in any way out of the use of this software.

### 3. Third-Party Assets & Notice and Takedown

1. **Open-Source Font**:
   - `assets/font/truefont/wqymicrohei.ttf` is **WenQuanYi Micro Hei**, dual-licensed under the **Apache License 2.0** and **GPLv3 with Font Exception**.
2. **Compatibility Data & Binary Assets**:
   - Files under `assets/` provide device metadata, protocol descriptors, keyboard/input resources, and default configuration templates for format compatibility.
   - **Notice & Takedown**: If any rights holder believes that any compatibility data or binary asset in `assets/` infringes their copyright or other legal rights, please open an issue at [GitHub Issues](https://github.com/Ba7nice/visualtft-linux/issues) with details of the claim. The maintainer will promptly review and remove or replace the contested material.
