"""所有用例：每个用例一个类，execute() 单一入口。

用例 = 事务边界。负责：校验 → iptables → 持久化 → 审计。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from wgrelay.errors import RuleNotFound
from wgrelay.iptables import IptablesGateway
from wgrelay.logging import AuditLog, Logger
from wgrelay.models import (
    IpAddress,
    ListenAddress,
    Port,
    Protocol,
    Rule,
    validate_name,
    validate_no_conflict,
)
from wgrelay.stats import TrafficCollector
from wgrelay.store import RuleStore
from wgrelay.system import SystemInfo


# ═══════════════════════════════════════════════════════════
# 命令对象
# ═══════════════════════════════════════════════════════════


@dataclass
class AddRuleCmd:
    name: str
    protocol: str
    listen_ip: str
    listen_port: int
    target_ip: str
    target_port: int
    enabled: bool = True
    description: str = ""


@dataclass
class UpdateRuleCmd:
    rule_id: int
    name: str | None = None
    protocol: str | None = None
    listen_ip: str | None = None
    listen_port: int | None = None
    target_ip: str | None = None
    target_port: int | None = None
    enabled: bool | None = None
    description: str | None = None


# ═══════════════════════════════════════════════════════════
# 用例
# ═══════════════════════════════════════════════════════════


class AddRule:
    def __init__(self, store: RuleStore, ipt: IptablesGateway,
                 log: Logger, audit: AuditLog):
        self._store, self._ipt, self._log, self._audit = store, ipt, log, audit

    def execute(self, cmd: AddRuleCmd, actor: str = "system") -> int:
        now = datetime.utcnow()
        rule = Rule(
            id=self._store.next_id(),
            name=cmd.name,
            protocol=Protocol.parse(cmd.protocol),
            listen=ListenAddress(cmd.listen_ip),
            listen_port=Port(cmd.listen_port),
            target_ip=IpAddress(cmd.target_ip),
            target_port=Port(cmd.target_port),
            enabled=cmd.enabled,
            description=cmd.description,
            created_at=now,
            updated_at=now,
        )
        validate_name(rule.name)
        validate_no_conflict(rule, self._store.all())

        # 事务：先 iptables，后持久化；持久化失败回滚 iptables
        applied = False
        if rule.enabled:
            self._ipt.apply(rule)
            applied = True
        try:
            self._store.add(rule)
        except Exception:
            if applied:
                try:
                    self._ipt.remove(rule)
                except Exception:
                    self._log.error("rollback.failed", rule_id=rule.id)
            raise

        self._log.info("rule.added", rule_id=rule.id, actor=actor)
        self._audit.record(actor, "add", "rule", rule.id)
        return rule.id


class UpdateRule:
    def __init__(self, store: RuleStore, ipt: IptablesGateway,
                 log: Logger, audit: AuditLog):
        self._store, self._ipt, self._log, self._audit = store, ipt, log, audit

    def execute(self, cmd: UpdateRuleCmd, actor: str = "system") -> None:
        rule = self._store.get(cmd.rule_id)
        if not rule:
            raise RuleNotFound(cmd.rule_id)

        now = datetime.utcnow()
        new = Rule(
            id=rule.id,
            name=cmd.name if cmd.name is not None else rule.name,
            protocol=Protocol.parse(cmd.protocol) if cmd.protocol else rule.protocol,
            listen=ListenAddress(cmd.listen_ip) if cmd.listen_ip else rule.listen,
            listen_port=Port(cmd.listen_port) if cmd.listen_port else rule.listen_port,
            target_ip=IpAddress(cmd.target_ip) if cmd.target_ip else rule.target_ip,
            target_port=Port(cmd.target_port) if cmd.target_port else rule.target_port,
            enabled=cmd.enabled if cmd.enabled is not None else rule.enabled,
            description=cmd.description if cmd.description is not None else rule.description,
            created_at=rule.created_at,
            updated_at=now,
        )
        validate_name(new.name)
        validate_no_conflict(new, self._store.all())

        # 事务：先删旧 iptables，加新 iptables，再持久化
        self._ipt.remove(rule)
        applied = False
        if new.enabled:
            self._ipt.apply(new)
            applied = True
        try:
            self._store.update(new)
        except Exception:
            if applied:
                try:
                    self._ipt.remove(new)
                except Exception:
                    pass
            if rule.enabled:
                try:
                    self._ipt.apply(rule)
                except Exception:
                    self._log.error("rollback.failed", rule_id=rule.id)
            raise

        self._log.info("rule.updated", rule_id=rule.id, actor=actor)
        self._audit.record(actor, "update", "rule", rule.id)


class DeleteRule:
    def __init__(self, store: RuleStore, ipt: IptablesGateway,
                 log: Logger, audit: AuditLog):
        self._store, self._ipt, self._log, self._audit = store, ipt, log, audit

    def execute(self, rule_id: int, actor: str = "system") -> None:
        rule = self._store.get(rule_id)
        if not rule:
            raise RuleNotFound(rule_id)

        self._ipt.remove(rule)
        self._store.delete(rule_id)

        self._log.info("rule.deleted", rule_id=rule_id, actor=actor)
        self._audit.record(actor, "delete", "rule", rule_id)


class ToggleRule:
    def __init__(self, store: RuleStore, ipt: IptablesGateway,
                 log: Logger, audit: AuditLog):
        self._store, self._ipt, self._log, self._audit = store, ipt, log, audit

    def execute(self, rule_id: int, enabled: bool, actor: str = "system") -> None:
        rule = self._store.get(rule_id)
        if not rule:
            raise RuleNotFound(rule_id)

        if rule.enabled == enabled:
            return  # 幂等

        now = datetime.utcnow()
        new = rule.enable(now) if enabled else rule.disable(now)

        # 1. 先改 iptables（这是可回滚的）
        if enabled:
            self._ipt.apply(new)
        else:
            self._ipt.remove(rule)

        # 2. 再改 store；失败时回滚 iptables
        try:
            self._store.update(new)
        except Exception:
            try:
                if enabled:
                    self._ipt.remove(new)
                else:
                    self._ipt.apply(rule)
            except Exception:
                self._log.error("rollback.failed", rule_id=rule_id,
                                action="toggle")
            raise

        self._log.info("rule.toggled", rule_id=rule_id,
                       enabled=enabled, actor=actor)
        self._audit.record(actor, "toggle", "rule", rule_id,
                           enabled=enabled)


class ListRules:
    def __init__(self, store: RuleStore):
        self._store = store

    def execute(self) -> list[Rule]:
        return self._store.all()


class ReloadRules:
    def __init__(self, store: RuleStore, ipt: IptablesGateway,
                 log: Logger, audit: AuditLog):
        self._store, self._ipt, self._log, self._audit = store, ipt, log, audit

    def execute(self, actor: str = "system") -> None:
        self._ipt.ensure_chains()
        self._ipt.flush_rules()
        for rule in self._store.all():
            if rule.enabled:
                self._ipt.apply(rule)
        self._ipt.save()
        self._log.info("rules.reloaded", actor=actor)
        self._audit.record(actor, "reload", "rules")


class GetStats:
    def __init__(self, collector: TrafficCollector):
        self._collector = collector

    def execute(self, rule_id: int | None = None):
        if rule_id is not None:
            return self._collector.get(rule_id)
        return self._collector.snapshot()


class HealthCheck:
    def __init__(
        self,
        system: SystemInfo,
        store: RuleStore | None = None,
        ipt: IptablesGateway | None = None,
    ):
        self._system = system
        self._store = store
        self._ipt = ipt

    def execute(self) -> dict:
        import time
        result: dict = {
            "ok": True,
            "ts": time.time(),
            "cpu_percent": self._system.get_status().cpu_percent,
            "web_active": self._system.service_active("wg-relay-web"),
            "nginx_active": self._system.service_active("nginx"),
        }

        if self._store is not None:
            try:
                rules = self._store.all()
                result["rule_count"] = len(rules)
                result["rule_enabled_count"] = sum(
                    1 for r in rules if r.enabled
                )
            except Exception as e:
                result["ok"] = False
                result["store_error"] = str(e)

        if self._ipt is not None:
            try:
                self._ipt.counters("__health_check_probe__")
                result["iptables_chain_ok"] = True
            except Exception as e:
                result["ok"] = False
                result["iptables_error"] = str(e)

        if not result["web_active"]:
            result["ok"] = False

        return result