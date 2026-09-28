"""依赖组装：所有对象的构造点。"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

from wgrelay.config import Settings
from wgrelay.iptables import IptablesGateway
from wgrelay.logging import AuditLog, Logger
from wgrelay.stats import TrafficCollector
from wgrelay.store import RuleStore
from wgrelay.system import SystemInfo
from wgrelay import use_cases as uc


@dataclass
class Container:
    settings: Settings

    @classmethod
    def build(cls, settings: Settings) -> "Container":
        return cls(settings=settings)

    # ═══ 基础设施 ═══

    @cached_property
    def store(self) -> RuleStore:
        return RuleStore(self.settings.rules_file)

    @cached_property
    def iptables(self) -> IptablesGateway:
        return IptablesGateway(
            chain_filter=self.settings.chain_filter,
            chain_nat=self.settings.chain_nat,
        )

    @cached_property
    def logger(self) -> Logger:
        return Logger(self.settings.log_file)

    @cached_property
    def audit(self) -> AuditLog:
        return AuditLog(self.settings.audit_file)

    @cached_property
    def system(self) -> SystemInfo:
        return SystemInfo()

    @cached_property
    def collector(self) -> TrafficCollector:
        return TrafficCollector(
            iptables=self.iptables,
            store=self.store,
            interval=self.settings.stats_interval_seconds,
            history_size=self.settings.stats_history_size,
        )

    # ═══ 用例工厂 ═══

    def add_rule(self) -> uc.AddRule:
        return uc.AddRule(self.store, self.iptables, self.logger, self.audit)

    def update_rule(self) -> uc.UpdateRule:
        return uc.UpdateRule(self.store, self.iptables, self.logger, self.audit)

    def delete_rule(self) -> uc.DeleteRule:
        return uc.DeleteRule(self.store, self.iptables, self.logger, self.audit)

    def toggle_rule(self) -> uc.ToggleRule:
        return uc.ToggleRule(self.store, self.iptables, self.logger, self.audit)

    def list_rules(self) -> uc.ListRules:
        return uc.ListRules(self.store)

    def reload_rules(self) -> uc.ReloadRules:
        return uc.ReloadRules(self.store, self.iptables, self.logger, self.audit)

    def get_stats(self) -> uc.GetStats:
        return uc.GetStats(self.collector)

    def health_check(self) -> uc.HealthCheck:
        return uc.HealthCheck(self.system, self.store, self.iptables)