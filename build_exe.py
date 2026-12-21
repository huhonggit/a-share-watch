"""使用构建环境打包单文件 EXE；最终用户不需要 Python。"""
import argparse
from app_paths import bundled_formula_paths
import hashlib
import importlib.metadata
import json
import os
import platform
import runpy
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def create_release_directory(dist, now=None):
    stamp = (now or datetime.now().astimezone()).strftime("%Y%m%d-%H%M%S")
    dist.mkdir(parents=True, exist_ok=True)
    for index in range(1, 10000):
        directory = dist / (stamp if index == 1 else f"{stamp}-{index}")
        try:
            directory.mkdir()
            return directory
        except FileExistsError:
            continue
    raise RuntimeError("当前时间的导出目录过多，请稍后重试")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cpu-affinity", type=lambda value: int(value, 0),
                        default=os.environ.get("ASHARE_BUILD_AFFINITY"),
                        help="为此构建设置 Windows 进程的 CPU 亲和性掩码，例如 0xffff0000")
    args = parser.parse_args()
    if args.cpu_affinity is not None and not 0 < args.cpu_affinity < 1 << 64:
        parser.error("--cpu-affinity 必须是非零的 64 位掩码")
    if sys.platform != "win32":
        raise SystemExit("请在 Windows 64 位环境打包")
    root = Path(__file__).resolve().parent
    try:
        version = importlib.metadata.version("PyInstaller")
    except importlib.metadata.PackageNotFoundError:
        raise SystemExit("请先运行 python -m pip install -r requirements-build.txt")
    built_at = datetime.now().astimezone()
    release = create_release_directory(root / "dist", built_at)
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
               "--noupx", "--name", "A股盯盘", "--distpath", str(release),
               "--icon", str(root / "resources" / "app.ico"),
               "--workpath", str(root / ".build" / "pyinstaller"), "--specpath", str(root / ".build"),
               # ctk-kit's compiled glass module imports Pillow modules that static analysis misses.
               "--collect-all", "ctk_kit", "--collect-submodules", "PIL", "--hidden-import", "darkdetect",
               "--add-data", f"{root / 'resources'}:resources", str(root / "app.py")]
    if args.cpu_affinity is not None:
        work_dir = root / ".build"
        work_dir.mkdir(exist_ok=True)
        hook = work_dir / "cpu_affinity_hook.py"
        hook.write_text(f"""import ctypes
from ctypes import wintypes


def apply_cpu_affinity():
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    mask_pointer = ctypes.POINTER(ctypes.c_size_t)
    kernel.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, mask_pointer, mask_pointer]
    kernel.GetProcessAffinityMask.restype = wintypes.BOOL
    kernel.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
    kernel.SetProcessAffinityMask.restype = wintypes.BOOL
    process = kernel.GetCurrentProcess()
    current, system = ctypes.c_size_t(), ctypes.c_size_t()
    if kernel.GetProcessAffinityMask(process, ctypes.byref(current), ctypes.byref(system)):
        allowed = current.value & {args.cpu_affinity:#x}
        if allowed:
            kernel.SetProcessAffinityMask(process, allowed)


apply_cpu_affinity()
""", encoding="utf-8")
        # Build workers inherit the same CPU selection as the packaged application.
        runpy.run_path(str(hook))
        command[-1:-1] = ["--runtime-hook", str(hook)]
    subprocess.run(command, cwd=root, check=True)
    exe = release / "A股盯盘.exe"
    manifest = {"file": exe.name, "built_at": built_at.isoformat(), "size": exe.stat().st_size,
                "sha256": hashlib.sha256(exe.read_bytes()).hexdigest(), "pyinstaller": version,
                "python": platform.python_version(), "architecture": platform.machine(),
                "icon_sha256": hashlib.sha256((root / "resources" / "app.ico").read_bytes()).hexdigest(),
                "radar_sha256": hashlib.sha256((root / "resources" / "大单雷达功能加强整合版.html").read_bytes()).hexdigest(),
                "formulas": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                             for path in bundled_formula_paths()}}
    if args.cpu_affinity is not None:
        manifest["cpu_affinity"] = f"{args.cpu_affinity:#x}"
    (release / "build-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"EXE: {exe}\nSize: {manifest['size']}\nSHA256: {manifest['sha256']}")


if __name__ == "__main__":
    main()
