"""Locate and read the default TongdaXin watchlist."""
import os
import re
from pathlib import Path

from engine import normalize_code, read_text

WATCHLIST = Path("T0002", "blocknew", "ZXG.blk")
INSTALL_NAMES = ("new_tdx", "tdx", "通达信", "TdxW")


def candidate_tdx_roots():
    if home := os.environ.get("TDX_HOME"):
        yield Path(home).expanduser()
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if base := os.environ.get(variable):
            yield from (Path(base) / name for name in INSTALL_NAMES)
    for drive in ("C:/", "D:/"):
        parent = Path(drive)
        yield from (parent / name for name in INSTALL_NAMES)
        try:
            yield from sorted((parent / "XNG").iterdir())
        except OSError:
            continue


def detect_watchlist_root():
    return next((root for root in candidate_tdx_roots() if (root / WATCHLIST).is_file()), None)


def read_watchlist(root):
    path = Path(root) / WATCHLIST
    if not path.is_file():
        raise ValueError(f"所选目录缺少 {WATCHLIST}，请选择通达信根目录。")
    return parse_watchlist(read_text(path))


def parse_watchlist(text):
    codes, skipped = {}, 0
    for line in text.splitlines():
        value = line.strip()
        if not value:
            continue
        match = re.fullmatch(r"([012])([0-9]{6})", value)
        if match:
            value = {"0": "sz", "1": "sh", "2": "bj"}[match[1]] + match[2]
        try:
            codes[normalize_code(value)] = None
        except ValueError:
            skipped += 1
    return list(codes), skipped
