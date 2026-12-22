"""CLI and GUI entry point for VisualTFT Linux."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from visualtft_linux.core.compiler import VisualTFTCompiler
from visualtft_linux.core.project import VisualTFTProject
from visualtft_linux.downloader.sd_export import export_to_sdcard
from visualtft_linux.downloader.serial_dl import SerialDownloader
from visualtft_linux.downloader.usb_dl import UsbDownloader


def _run_compile(args: argparse.Namespace) -> int:
    prj = VisualTFTProject.load(args.project)
    out_dir = Path(args.output) if args.output else None
    dc_dir = Path(args.dciot) if args.dciot else None
    res = VisualTFTCompiler(prj).compile(output_dir=out_dir, dciot_dir=dc_dir)
    for line in res.logs:
        print(line)
    for w in res.warnings:
        print(f"[WARN] {w}", file=sys.stderr)
    for e in res.errors:
        print(f"[ERR ] {e}", file=sys.stderr)
    return 0 if res.success else 1


def _run_download(args: argparse.Namespace) -> int:
    prj = VisualTFTProject.load(args.project)
    res = VisualTFTCompiler(prj).compile()
    if not res.success:
        print("编译失败:", "; ".join(res.errors), file=sys.stderr)
        return 1
    private_dir = res.dciot_dir / "private"

    if args.sd:
        r = export_to_sdcard(res.dciot_dir, Path(args.sd))
        print(r.message)
        return 0 if r.success else 1
    if args.serial:
        baud = args.baud if args.baud > 0 else prj.baudrate
        dl = SerialDownloader(args.serial, baudrate=baud)
        ok, msg = dl.download_directory(
            private_dir,
            block_size=prj.device.block_size,
            dl_baudrate=args.dl_baud,
            on_log=print,
        )
        print(msg)
        return 0 if ok else 1
    if args.usb:
        dl = UsbDownloader()
        ok, msg = dl.download_directory(private_dir, on_log=print)
        print(msg)
        return 0 if ok else 1
    print("请指定下载方式: --sd <路径> | --serial <串口> | --usb", file=sys.stderr)
    return 2


def _run_gui(
    project_path: Path | None = None,
    simulator_only: bool = False,
    *,
    compile_first: bool = False,
    pty_link: str | None = "/tmp/visualtft_vcom0",
) -> int:
    from PyQt6.QtWidgets import QApplication
    from visualtft_linux.ide.main_window import MainWindow
    from visualtft_linux.simulator.window import SimulatorWindow

    app = QApplication(sys.argv)
    app.setApplicationName("VisualTFT Linux")
    if simulator_only:
        if not project_path:
            print("sim/vscreen 模式需要指定 .tftprj 工程文件路径", file=sys.stderr)
            return 2
        prj = VisualTFTProject.load(project_path)
        private_dir: Path | None = None
        if compile_first:
            res = VisualTFTCompiler(prj).compile()
            for line in res.logs:
                print(line)
            for w in res.warnings:
                print(f"[WARN] {w}", file=sys.stderr)
            for e in res.errors:
                print(f"[ERR ] {e}", file=sys.stderr)
            if not res.success:
                return 1
            private_dir = res.dciot_dir / "private"
            print(f"[VSCREEN] 编译完成，已烧录产物到虚拟屏: {private_dir}")
        else:
            cand = prj.project_dir / "dciot_build" / "private"
            if cand.exists():
                private_dir = cand
        win = SimulatorWindow(
            prj,
            pty_link=pty_link,
            compiled_private_dir=private_dir,
        )
        win.show()
    else:
        win = MainWindow(initial_project=project_path)
        win.show()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # Support direct launch: `visualtft-linux` or `visualtft-linux /path/to/foo.tftprj`
    if not argv:
        return _run_gui(None)
    if argv[0] not in ("compile", "sim", "vscreen", "download", "-h", "--help"):
        return _run_gui(Path(argv[0]))

    parser = argparse.ArgumentParser(prog="visualtft-linux", description="Native Linux IDE & Toolchain for Dacai VisualTFT")
    sub = parser.add_subparsers(dest="cmd")

    p_comp = sub.add_parser("compile", help="编译 .tftprj 工程生成 output 与 dciot_build/private")
    p_comp.add_argument("project", help=".tftprj 工程文件路径")
    p_comp.add_argument("--output", help="自定义 output 输出目录")
    p_comp.add_argument("--dciot", help="自定义 dciot_build 输出目录")

    p_sim = sub.add_parser("sim", help="直接启动虚拟串口屏模拟器 (带 Lua 5.1 VM 与 Linux PTY)")
    p_sim.add_argument("project", help=".tftprj 工程文件路径")
    p_sim.add_argument("--compile", action="store_true", help="启动前先重新编译工程")
    p_sim.add_argument("--pty-link", default="/tmp/visualtft_vcom0", help="虚拟串口软链路径 (空串禁用)")

    p_vscr = sub.add_parser("vscreen", help="编译并烧录到 PC 虚拟串口屏 (等同官方 VisualTFT 烧录到虚拟屏)")
    p_vscr.add_argument("project", help=".tftprj 工程文件路径")
    p_vscr.add_argument("--no-compile", action="store_true", help="跳过重新编译，直接加载已有 dciot_build/private")
    p_vscr.add_argument("--pty-link", default="/tmp/visualtft_vcom0", help="虚拟串口软链路径 (空串禁用)")

    p_dl = sub.add_parser("download", help="编译并下载到 SD 卡 / 串口 / USB")
    p_dl.add_argument("project", help=".tftprj 工程文件路径")
    p_dl.add_argument("--sd", help="导出 dciot_build/private 到 SD 卡/U盘挂载根目录")
    p_dl.add_argument("--serial", help="Linux 串口设备路径 (如 /dev/ttyUSB0)")
    p_dl.add_argument("--baud", type=int, default=0, help="当前通信波特率 (默认读取工程配置，如 9600)")
    p_dl.add_argument("--dl-baud", type=int, default=460800, help="下载加速波特率 (默认 460800)")
    p_dl.add_argument("--usb", action="store_true", help="通过 USB Loader (1514:5534) 下载")

    ns = parser.parse_args(argv)
    if ns.cmd == "compile":
        return _run_compile(ns)
    if ns.cmd == "sim":
        link = ns.pty_link.strip() or None
        return _run_gui(Path(ns.project), simulator_only=True, compile_first=ns.compile, pty_link=link)
    if ns.cmd == "vscreen":
        link = ns.pty_link.strip() or None
        return _run_gui(Path(ns.project), simulator_only=True, compile_first=not ns.no_compile, pty_link=link)
    if ns.cmd == "download":
        return _run_download(ns)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
