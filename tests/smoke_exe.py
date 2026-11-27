"""只复制 EXE，验证独立运行、移动，以及外部同名公式不能覆盖内置文件。"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


FORMULA_NAMES = ("分时备份.txt", "银河分时.txt", "抓板起爆分时.txt", "金牛副.txt", "突破.txt")


def create_external_formulas(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name in FORMULA_NAMES:
        (directory / name).write_text("INVALID EXTERNAL FORMULA", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path)
    args = parser.parse_args()
    if args.exe is None:
        dist = Path(__file__).resolve().parents[1] / "dist"
        candidates = [path for path in dist.glob("*/A股盯盘.exe") if (path.parent / "build-manifest.json").is_file()]
        if not candidates:
            parser.error("未找到打包结果，请先运行 build_exe.py")
        args.exe = max(candidates, key=lambda path: path.stat().st_mtime_ns)
    manifest = json.loads((args.exe.parent / "build-manifest.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="AShareWatch-portable-") as temporary:
        directory = Path(temporary)
        exe = directory / "A股盯盘.exe"
        shutil.copy2(args.exe, exe)
        home = directory / "clean-user"
        home.mkdir()
        create_external_formulas(home / "Desktop")
        create_external_formulas(directory / "formulas")
        environment = dict(os.environ)
        environment.update(USERPROFILE=str(home), HOME=str(home), LOCALAPPDATA=str(home / "AppData" / "Local"),
                           APPDATA=str(home / "AppData" / "Roaming"),
                           PYTHONHOME=str(directory / "python-not-installed"), PYTHONPATH=str(directory / "no-source"),
                           TCL_LIBRARY=str(directory / "no-tcl"), TK_LIBRARY=str(directory / "no-tk"),
                           PATH=os.environ.get("SystemRoot", r"C:\Windows") + r"\System32")
        report = directory / "self-test.json"
        result = subprocess.run([str(exe), "--self-test", str(report)], cwd=directory, env=environment,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
        if not report.exists():
            raise RuntimeError(f"EXE 没有生成自检报告，退出码 {result.returncode}")
        data = json.loads(report.read_text(encoding="utf-8"))
        output = Path(__file__).resolve().parents[1] / ".test-output" / "frozen-report.json"
        output.parent.mkdir(exist_ok=True)
        output.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        if (result.returncode or not data.get("success") or not data.get("frozen")
                or not data["checks"].get("bundled_formulas_only")
                or data.get("formula_file_sha256") != manifest["formulas"]):
            raise RuntimeError(json.dumps(data, ensure_ascii=False))
        first_checks = data["checks"]
        from smoke_radar import webview_smoke
        radar_report = webview_smoke([str(exe)], directory / "radar-test", environment)
        embedded_html = Path(radar_report["resource"])
        # 单文件进程退出后临时资源目录已释放，页面能完成渲染/查询即证明独立 EXE 已内置该资源。
        assert radar_report["frozen"] and embedded_html.name == "大单雷达功能加强整合版.html"
        assert radar_report["html_sha256"] == manifest["radar_sha256"]
        before = hashlib.sha256(exe.read_bytes()).hexdigest()
        # 先在系统临时目录启动，再实际移到项目磁盘的中文/空格目录，原位置不保留副本。
        with tempfile.TemporaryDirectory(prefix="moved-exe-", dir=output.parent) as moved_temporary:
            moved_directory = Path(moved_temporary) / "移动后的 中文目录"
            moved_directory.mkdir()
            create_external_formulas(moved_directory / "formulas")
            moved_exe = moved_directory / "A股盯盘.exe"
            shutil.move(str(exe), str(moved_exe))
            if exe.exists() or hashlib.sha256(moved_exe.read_bytes()).hexdigest() != before:
                raise RuntimeError("EXE 移动或校验失败")
            relocated_report = Path(moved_temporary) / "relocated-self-test.json"
            result = subprocess.run([str(moved_exe), "--self-test", str(relocated_report)], cwd=directory,
                env=environment, creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
            if not relocated_report.exists():
                raise RuntimeError(f"移动后 EXE 没有生成自检报告，退出码 {result.returncode}")
            data = json.loads(relocated_report.read_text(encoding="utf-8"))
            data["original_checks"] = first_checks
            data["radar_checks"] = radar_report
            data["relocation_checks"] = {"source_drive": exe.drive, "destination_drive": moved_exe.drive,
                "cross_drive": exe.drive.lower() != moved_exe.drive.lower(),
                "original_location_removed": not exe.exists(), "exe_sha256_unchanged": True}
            output.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            if (result.returncode or not data.get("success") or not data["checks"].get("embedded_executable_icon")
                    or not data["checks"].get("bundled_formulas_only")
                    or data.get("formula_file_sha256") != manifest["formulas"]):
                raise RuntimeError(json.dumps(data, ensure_ascii=False))
        print("EXE SMOKE PASSED: embedded Python/Tk/formulas/SQLite, independent directory, public quotes, parallel pools, persistent history, settings, Windows popup")
        print("RELOCATION SMOKE PASSED: moved EXE, original removed, Chinese/spaces path, embedded EXE icon, persistent taskbar/window/tray icons")
        print("FORMULA SMOKE PASSED: desktop and EXE-neighbor files ignored, embedded formula hashes match build manifest")
        print("RADAR SMOKE PASSED: embedded HTML/WebView2 dependencies, automatic stock query, resizing and restart in isolated EXE")
        print(f"Report: {output}")


if __name__ == "__main__":
    main()
