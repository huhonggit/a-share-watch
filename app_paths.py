"""源代码及独立 EXE 共用的内置资源定位。"""
import hashlib
import os
import shutil
import sqlite3
from contextlib import closing
import tempfile
from pathlib import Path

FORMULA_NAMES = ("分时备份.txt", "银河分时.txt")
BOARD_FORMULA_NAME = "抓板起爆分时.txt"
DAILY_FORMULA_NAMES = ("金牛副.txt",)


LEGACY_DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "AShareWatch"
DATA_DIR = Path("D:/AShareWatch") if os.name == "nt" else LEGACY_DATA_DIR


def prepare_data_directory(target=DATA_DIR, legacy=LEGACY_DATA_DIR):
    """Copy the previous profile into a staged directory before the first launch."""
    if target == legacy or target.exists() or not legacy.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        return
    with tempfile.TemporaryDirectory(prefix="AShareWatch-migrate-", dir=target.parent) as temporary:
        staged = Path(temporary) / target.name
        staged.mkdir()
        for name in ("settings.json", "state.json", "stock_catalog.json", "radar-window.json"):
            source = legacy / name
            if source.is_file():
                shutil.copy2(source, staged / name)
        if (legacy / "alerts").is_dir():
            shutil.copytree(legacy / "alerts", staged / "alerts")
        database = legacy / "history.sqlite3"
        if database.is_file():
            with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as old:
                with closing(sqlite3.connect(staged / database.name)) as new:
                    old.backup(new)
        staged.rename(target)


def resource_path(name):
    return Path(__file__).resolve().parent / "resources" / name


def persistent_icon_path(data_dir=None):
    """把内置图标写入固定用户目录，避免任务栏引用单文件 EXE 的临时解压路径。"""
    source = resource_path("app.ico")
    temporary = None
    try:
        content = source.read_bytes()
        directory = (Path(data_dir) if data_dir is not None else
                     DATA_DIR) / "icons"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"app-{hashlib.sha256(content).hexdigest()[:16]}.ico"
        if target.is_file() and target.read_bytes() == content:
            return target
        with tempfile.NamedTemporaryFile(dir=directory, prefix="app-", suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(content)
        os.replace(temporary, target)
        return target
    except OSError:
        # 用户目录不可写时仍保留内置图标，不让图标缓存故障阻断盯盘。
        return source
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def bundled_formula_paths():
    return default_formula_paths(FORMULA_NAMES + DAILY_FORMULA_NAMES + (BOARD_FORMULA_NAME,))


def board_formula_path():
    return resource_path("formulas") / BOARD_FORMULA_NAME


def default_formula_paths(names=FORMULA_NAMES):
    """仅使用项目内置公式；打包后路径指向 EXE 解压出的资源。"""
    return tuple(resource_path("formulas") / name for name in names)


def default_daily_formula_paths():
    return default_formula_paths(DAILY_FORMULA_NAMES)
