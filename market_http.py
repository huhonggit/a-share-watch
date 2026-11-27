"""腾讯公开行情三入口轮换；参考 a-stock-data 的 K 线入口与冷却策略。

本地改写为标准库实现，便于单文件 EXE 分发。来源及许可证见 resources/licenses。
"""
from __future__ import annotations

import json
import http.client
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit


TENCENT_HOSTS = (
    "https://web.ifzq.gtimg.cn",
    "https://proxy.finance.qq.com/ifzqgtimg",
    "https://ifzq.gtimg.cn",
)


def read_response(url, *, headers=None):
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/", **(headers or {})})
    with urllib.request.urlopen(request, timeout=5) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("行情响应超过 2 MB")
    return raw


def read_json(url, *, headers=None):
    raw = read_response(url, headers=headers)
    payload = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("行情响应应为 JSON 对象")
    return payload


class TencentGateway:
    """网络、空数据和格式错误均回退；冷却期间不重复冲击故障入口。"""

    def __init__(self, transport=read_json, clock=time.monotonic):
        self.transport, self.clock = transport, clock
        self.failures = {}
        self.lock = threading.Lock()

    def fetch(self, path, parser, kind="minute"):
        errors, waits = [], []
        for host in TENCENT_HOSTS:
            key = (kind, host)
            with self.lock:
                until, reason = self.failures.get(key, (0, ""))
            remaining = until - self.clock()
            domain = urlsplit(host).hostname
            if remaining > 0:
                waits.append(remaining)
                errors.append(f"{domain} 冷却 {int(remaining) + 1} 秒（{reason}）")
                continue
            try:
                payload = self.transport(host + path)
                if not isinstance(payload, dict):
                    raise ValueError("行情响应应为 JSON 对象")
                if payload.get("msg") == "param error":
                    raise ValueError("行情参数不受支持")
                result = parser(payload)
            except (ValueError, KeyError, TypeError, IndexError, OSError, http.client.HTTPException) as error:
                if isinstance(error, urllib.error.HTTPError):
                    reason = f"HTTP {error.code}"
                    if error.code == 429:
                        reason += " 请求受限，请调大轮询间隔"
                elif isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError)):
                    reason = "连接失败或超时"
                elif isinstance(error, UnicodeError):
                    reason = "响应编码异常"
                else:
                    reason = str(error)[:160] or type(error).__name__
                cooldown = 120
                if isinstance(error, urllib.error.HTTPError) and error.code == 429:
                    retry = error.headers.get("Retry-After", "") if error.headers else ""
                    if retry.isdigit():
                        cooldown = max(cooldown, min(int(retry), 3600))
                with self.lock:
                    self.failures[key] = (self.clock() + cooldown, reason)
                errors.append(f"{domain}：{reason}")
                waits.append(cooldown)
                continue
            with self.lock:
                self.failures.pop(key, None)
            return result, domain
        retry = int(min(waits)) + 1 if waits else 120
        raise ValueError(f"腾讯行情三个入口均不可用，约 {retry} 秒后重试；" + "；".join(errors))


GATEWAY = TencentGateway()
