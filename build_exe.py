"""使用构建环境打包单文件 EXE；最终用户不需要 Python。"""
import hashlib
import importlib.metadata
import json
import platform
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
               "--add-data", f"{root / 'resources'}:resources", str(root / "app.py")]
    subprocess.run(command, cwd=root, check=True)
    exe = release / "A股盯盘.exe"
    manifest = {"file": exe.name, "built_at": built_at.isoformat(), "size": exe.stat().st_size,
                "sha256": hashlib.sha256(exe.read_bytes()).hexdigest(), "pyinstaller": version,
                "python": platform.python_version(), "architecture": platform.machine(),
                "icon_sha256": hashlib.sha256((root / "resources" / "app.ico").read_bytes()).hexdigest(),
                "radar_sha256": hashlib.sha256((root / "resources" / "大单雷达功能加强整合版.html").read_bytes()).hexdigest(),
                "formulas": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                             for path in (root / "resources" / "formulas").glob("*.txt")}}
    (release / "build-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"EXE: {exe}\nSize: {manifest['size']}\nSHA256: {manifest['sha256']}")


if __name__ == "__main__":
    main()
