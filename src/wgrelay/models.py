"""领域模型：Rule 实体 + 值对象 + 校验。纯逻辑，无 IO。"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum

from wgrelay.errors import (
    InvalidIpAddress,
    InvalidListenAddress,
    InvalidPort,
    InvalidProtocol,
    InvalidRuleName,
    PortConflict,
)

# ═══════════════════════════════════════════════════════════
# 值对象
# ═══════════════════════════════════════════════════════════


class Protocol(str, Enum):
    TCP = "tcp"
    UDP = "udp"

    @classmethod
    def parse(cls, raw: str) -> "Protocol":
        try:
            return cls(str(raw).lower())
        except ValueError:
            raise InvalidProtocol(str(raw)) from None


@dataclass(frozen=True, slots=True)
class IpAddress:
    """IPv4 地址。"""

    value: str

    def __post_init__(self):
        try:
            ipaddress.IPv4Address(self.value)
        except ValueError:
            raise InvalidIpAddress(self.value) from None

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class ListenAddress:
    """监听地址：IP 或 CIDR。"""

    raw: str

    def __post_init__(self):
        try:
            if "/" in self.raw:
                ipaddress.IPv4Network(self.raw, strict=False)
            else:
                ipaddress.IPv4Address(self.raw)
        except ValueError:
            raise InvalidListenAddress(self.raw) from None

    @property
    def is_any(self) -> bool:
        return self.raw in ("0.0.0.0", "0.0.0.0/0")

    def __str__(self) -> str:
        return self.raw


@dataclass(frozen=True, slots=True)
class Port:
    """端口号 1-65535。"""

    value: int

    def __post_init__(self):
        if not isinstance(self.value, int) or not 1 <= self.value <= 65535:
            raise InvalidPort(self.value)

    def __int__(self) -> int:
        return self.value

    def __str__(self) -> str:
        return str(self.value)


# ═══════════════════════════════════════════════════════════
# 聚合根
# ═══════════════════════════════════════════════════════════


@dataclass
class Rule:
    """
    Rule 聚合根。

    不变量：
      - id 唯一
      - (protocol, listen_port, listen_address) 组合在启用时唯一
      - enabled 状态变更必须伴随 iptables 变更
    """

    id: int
    name: str
    protocol: Protocol
    listen: ListenAddress
    listen_port: Port
    target_ip: IpAddress
    target_port: Port
    enabled: bool = True
    description: str = ""
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)

    # ═══ 行为 ═══

    def enable(self, now: datetime) -> "Rule":
        if self.enabled:
            return self
        return replace(self, enabled=True, updated_at=now)

    def disable(self, now: datetime) -> "Rule":
        if not self.enabled:
            return self
        return replace(self, enabled=False, updated_at=now)

    def rename(self, new_name: str, now: datetime) -> "Rule":
        validate_name(new_name)
        return replace(self, name=new_name, updated_at=now)

    # ═══ 派生 ═══

    @property
    def comment(self) -> str:
        """iptables 注释，唯一标识此规则。"""
        return f"WG_RELAY_RULE_{self.id}"

    # ═══ 序列化 ═══

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "protocol": self.protocol.value,
            "listen_ip": self.listen.raw,
            "listen_port": int(self.listen_port),
            "target_ip": str(self.target_ip),
            "target_port": int(self.target_port),
            "enabled": self.enabled,
            "description": self.description,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Rule":
        return cls(
            id=int(d["id"]),
            name=str(d["name"]),
            protocol=Protocol.parse(d["protocol"]),
            listen=ListenAddress(str(d["listen_ip"])),
            listen_port=Port(int(d["listen_port"])),
            target_ip=IpAddress(str(d["target_ip"])),
            target_port=Port(int(d["target_port"])),
            enabled=bool(d.get("enabled", True)),
            description=str(d.get("description", "")),
            created_at=datetime.fromisoformat(d["created_at"]),
            updated_at=datetime.fromisoformat(d["updated_at"]),
        )


# ═══════════════════════════════════════════════════════════
# 校验
# ═══════════════════════════════════════════════════════════

_NAME_RE = re.compile(r"^[a-zA-Z0-9_\-\s\u4e00-\u9fa5]+$")


def validate_name(name: str) -> None:
    if not name or not isinstance(name, str):
        raise InvalidRuleName(str(name))
    if len(name) > 50:
        raise InvalidRuleName(name)
    if not _NAME_RE.match(name):
        raise InvalidRuleName(name)


def validate_no_conflict(new: Rule, existing: list[Rule]) -> None:
    """检查新规则与现有规则是否冲突。"""
    for r in existing:
        if r.id == new.id:
            continue
        if (
            r.protocol == new.protocol
            and r.listen_port == new.listen_port
            and _addresses_overlap(r.listen, new.listen)
        ):
            raise PortConflict(int(new.listen_port), r.id)


def _addresses_overlap(a: ListenAddress, b: ListenAddress) -> bool:
    if a.is_any or b.is_any:
        return True
    return a.raw == b.raw