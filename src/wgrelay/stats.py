"""流量采集：后台线程，定期读 iptables counters。"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass

from wgrelay.iptables import IptablesGateway
from wgrelay.store import RuleStore


@dataclass
class RuleStats:
    """单条规则的实时统计。"""

    rule_id: int
    packets: int = 0
    bytes: int = 0
    current_bps: float = 0.0      # 平滑速率（bps）
    instant_bps: float = 0.0      # 瞬时速率（bps）
    max_bps_10s: float = 0.0      # 10 秒内峰值

    @property
    def total_bytes(self) -> int:
        return self.bytes


class TrafficCollector:
    """
    后台线程采集流量。

    每 interval 秒读一次 iptables counters，计算差分。
    """

    def __init__(
        self,
        iptables: IptablesGateway,
        store: RuleStore,
        interval: float = 1.0,
        history_size: int = 60,
    ):
        self._ipt = iptables
        self._store = store
        self._interval = interval
        self._history_size = history_size

        self._lock = threading.Lock()
        self._stats: dict[int, RuleStats] = {}
        self._history: dict[int, deque[float]] = {}
        self._last: dict[int, tuple[float, int, int]] = {}  # rule_id → (ts, pkts, bytes)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ═══ 生命周期 ═══

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="traffic-collector")
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    # ═══ 查询 ═══

    def snapshot(self) -> dict[int, RuleStats]:
        """返回当前所有规则的统计快照。"""
        with self._lock:
            return {k: RuleStats(**vars(v)) for k, v in self._stats.items()}

    def get(self, rule_id: int) -> RuleStats | None:
        with self._lock:
            s = self._stats.get(rule_id)
            return RuleStats(**vars(s)) if s else None

    # ═══ 内部 ═══

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._collect_once()
            except Exception:
                # 采集失败不影响主循环
                pass
            self._stop.wait(self._interval)

    def _collect_once(self) -> None:
        now = time.monotonic()
        rules = self._store.all()

        with self._lock:
            for rule in rules:
                if not rule.enabled:
                    continue
                rule_id = rule.id
                try:
                    pkts, bytes_ = self._ipt.counters(rule.comment)
                except Exception:
                    continue

                # 初始化
                if rule_id not in self._stats:
                    self._stats[rule_id] = RuleStats(rule_id=rule_id)
                    self._history[rule_id] = deque(maxlen=self._history_size)
                    self._last[rule_id] = (now, pkts, bytes_)
                    continue

                last_ts, last_pkts, last_bytes = self._last[rule_id]
                dt = now - last_ts
                if dt <= 0:
                    continue

                db = max(0, bytes_ - last_bytes)
                instant_bps = (db * 8) / dt

                hist = self._history[rule_id]
                hist.append(instant_bps)
                avg_bps = sum(hist) / len(hist) if hist else 0.0

                s = self._stats[rule_id]
                s.packets = pkts
                s.bytes = bytes_
                s.instant_bps = instant_bps
                s.current_bps = avg_bps
                s.max_bps_10s = max(s.max_bps_10s * 0.9, instant_bps)

                self._last[rule_id] = (now, pkts, bytes_)

            # 清理已删除规则
            valid_ids = {r.id for r in rules}
            for dead in set(self._stats) - valid_ids:
                self._stats.pop(dead, None)
                self._history.pop(dead, None)
                self._last.pop(dead, None)


# ═══ 格式化工具 ═══

def format_bits(bps: float) -> str:
    if bps >= 1_000_000_000:
        return f"{bps / 1_000_000_000:.2f} Gbps"
    if bps >= 1_000_000:
        return f"{bps / 1_000_000:.2f} Mbps"
    if bps >= 1_000:
        return f"{bps / 1_000:.2f} Kbps"
    return f"{bps:.2f} bps"


def format_bytes(n: int) -> str:
    if n >= 1024**3:
        return f"{n / 1024**3:.2f} GB"
    if n >= 1024**2:
        return f"{n / 1024**2:.2f} MB"
    if n >= 1024:
        return f"{n / 1024:.2f} KB"
    return f"{n} B"