"""保留窗口版 EXE 的 Python 异常及原生崩溃堆栈。"""
from __future__ import annotations

import faulthandler
import os
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

_stream = None


def install_crash_logging(directory):
    global _stream
    if _stream is not None:
        return Path(_stream.name)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone()
    path = directory / f"crash-{stamp:%Y%m%d-%H%M%S}-{os.getpid()}.log"
    stream = path.open("a", encoding="utf-8", buffering=1)
    stream.write(f"Started: {stamp.isoformat()}\nExecutable: {sys.executable}\nPython: {sys.version}\n")
    # faulthandler 直接写入文件描述符，文件必须保持打开直到进程结束。
    faulthandler.enable(file=stream, all_threads=True)
    _stream = stream

    def record_exception(kind, value, tb):
        stream.write(f"\nUnhandled exception: {datetime.now().astimezone().isoformat()}\n")
        traceback.print_exception(kind, value, tb, file=stream)
        stream.flush()

    def record_thread(args):
        stream.write(f"\nThread: {args.thread.name if args.thread else 'unknown'}\n")
        record_exception(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = record_exception
    threading.excepthook = record_thread
    return path
