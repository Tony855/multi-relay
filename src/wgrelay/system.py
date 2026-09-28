"""系统信息：CPU/内存/磁盘/网络/服务状态。"""

from __future__ import annotations

import shutil
import socket
import subprocess
import time
from collections import deque
from dataclasses import dataclass

import psutil


@dataclass
class SystemStatus:
    cpu_percent: float
    memory_percent: float
    memory_total_gb: float
    memory_used_gb: float
    disk_percent: float
    disk_total_gb: float
    disk_used_gb: float
    uptime_seconds: float
    uptime_human: str


@dataclass
class InterfaceStatus:
    name: str
    is_up: bool
    ip: str
    upload_bps: float
    download_bps: float
    total_upload: int
    total_download: int


class SystemInfo:
    """系统信息采集。"""

    def __init__(self):
        self._last_net: dict[str, tuple[float, int, int]] = {}
        self._net_history: dict[str, tuple[deque, deque]] = {}

    # ═══ 静态信息 ═══

    def get_status(self) -> SystemStatus:
        cpu = psutil.cpu_percent(interval=0.3)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        uptime = time.monotonic()
        try:
            with open("/proc/uptime") as f:
                uptime = float(f.readline().split()[0])
        except Exception:
            pass

        return SystemStatus(
            cpu_percent=round(cpu, 1),
            memory_percent=round(mem.percent, 1),
            memory_total_gb=round(mem.total / 1024**3, 2),
            memory_used_gb=round(mem.used / 1024**3, 2),
            disk_percent=round(disk.percent, 1),
            disk_total_gb=round(disk.total / 1024**3, 2),
            disk_used_gb=round(disk.used / 1024**3, 2),
            uptime_seconds=uptime,
            uptime_human=self._format_uptime(uptime),
        )

    # ═══ 网络接口 ═══

    def get_interface(self, name: str) -> InterfaceStatus | None:
        addrs = psutil.net_if_addrs()
        io = psutil.net_io_counters(pernic=True)
        if name not in io:
            return None

        now = time.monotonic()
        counters = io[name]

        if name not in self._last_net:
            self._last_net[name] = (now, counters.bytes_sent, counters.bytes_recv)
            self._net_history[name] = (deque(maxlen=10), deque(maxlen=10))
            return InterfaceStatus(
                name=name, is_up=True, ip=self._get_ip(addrs.get(name, [])),
                upload_bps=0.0, download_bps=0.0,
                total_upload=counters.bytes_sent,
                total_download=counters.bytes_recv,
            )

        last_ts, last_up, last_down = self._last_net[name]
        dt = now - last_ts
        if dt <= 0:
            dt = 1.0
        du = max(0, counters.bytes_sent - last_up)
        dd = max(0, counters.bytes_recv - last_down)
        up_bps = (du * 8) / dt
        down_bps = (dd * 8) / dt

        up_hist, down_hist = self._net_history[name]
        up_hist.append(up_bps)
        down_hist.append(down_bps)
        avg_up = sum(up_hist) / len(up_hist)
        avg_down = sum(down_hist) / len(down_hist)

        self._last_net[name] = (now, counters.bytes_sent, counters.bytes_recv)

        return InterfaceStatus(
            name=name, is_up=True, ip=self._get_ip(addrs.get(name, [])),
            upload_bps=avg_up, download_bps=avg_down,
            total_upload=counters.bytes_sent,
            total_download=counters.bytes_recv,
        )

    # ═══ 服务状态 ═══

    @staticmethod
    def service_active(name: str) -> bool:
        if not shutil.which("systemctl"):
            return False
        r = subprocess.run(
            ["systemctl", "is-active", name],
            capture_output=True, text=True, check=False,
        )
        return r.stdout.strip() == "active"

    # ═══ 内部 ═══

    @staticmethod
    def _get_ip(addrs) -> str:
        for a in addrs:
            if a.family == socket.AF_INET:
                return a.address
        return ""

    @staticmethod
    def _format_uptime(seconds: float) -> str:
        d = int(seconds // 86400)
        h = int((seconds % 86400) // 3600)
        m = int((seconds % 3600) // 60)
        if d > 0:
            return f"{d}天{h}小时"
        if h > 0:
            return f"{h}小时{m}分钟"
        return f"{m}分钟"