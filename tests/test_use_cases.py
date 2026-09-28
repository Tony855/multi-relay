"""用例测试。"""

import pytest

from wgrelay.errors import PortConflict, RuleNotFound
from wgrelay.use_cases import (
    AddRule, AddRuleCmd, DeleteRule, ListRules, ToggleRule,
)


class TestAddRule:
    def test_add_persists_and_applies(self, store, iptables, logger, audit):
        uc = AddRule(store, iptables, logger, audit)
        rid = uc.execute(AddRuleCmd(
            name="test", protocol="udp",
            listen_ip="0.0.0.0/0", listen_port=51620,
            target_ip="10.0.0.1", target_port=51620,
        ))
        assert rid == 1
        assert store.get(1) is not None
        assert len(iptables.applied) == 1

    def test_add_disabled_does_not_apply(self, store, iptables, logger, audit):
        uc = AddRule(store, iptables, logger, audit)
        uc.execute(AddRuleCmd(
            name="test", protocol="udp",
            listen_ip="0.0.0.0/0", listen_port=51620,
            target_ip="10.0.0.1", target_port=51620,
            enabled=False,
        ))
        assert len(iptables.applied) == 0
        assert store.get(1) is not None

    def test_add_conflict_raises(self, store, iptables, logger, audit,
                                 make_rule):
        store.add(make_rule(id=1, listen_port=__import__(
            "wgrelay.models", fromlist=["Port"]).Port(51620)))
        uc = AddRule(store, iptables, logger, audit)
        with pytest.raises(PortConflict):
            uc.execute(AddRuleCmd(
                name="dup", protocol="udp",
                listen_ip="0.0.0.0/0", listen_port=51620,
                target_ip="10.0.0.1", target_port=51620,
            ))

    def test_rollback_on_store_failure(self, store, iptables, logger, audit,
                                       make_rule):
        # 让 store.add 抛异常
        def broken_add(r):
            raise RuntimeError("boom")
        store.add = broken_add

        uc = AddRule(store, iptables, logger, audit)
        with pytest.raises(RuntimeError):
            uc.execute(AddRuleCmd(
                name="test", protocol="udp",
                listen_ip="0.0.0.0/0", listen_port=51620,
                target_ip="10.0.0.1", target_port=51620,
            ))
        # iptables 应被回滚
        assert len(iptables.removed) == 1


class TestToggleRule:
    def test_toggle_on(self, store, iptables, logger, audit, make_rule):
        r = make_rule(id=1, enabled=False)
        store.add(r)
        ToggleRule(store, iptables, logger, audit).execute(1, True)
        assert store.get(1).enabled is True
        assert len(iptables.applied) == 1

    def test_toggle_off(self, store, iptables, logger, audit, make_rule):
        r = make_rule(id=1, enabled=True)
        store.add(r)
        ToggleRule(store, iptables, logger, audit).execute(1, False)
        assert store.get(1).enabled is False
        assert len(iptables.removed) == 1

    def test_toggle_missing_raises(self, store, iptables, logger, audit):
        with pytest.raises(RuleNotFound):
            ToggleRule(store, iptables, logger, audit).execute(99, True)


class TestDeleteRule:
    def test_delete(self, store, iptables, logger, audit, make_rule):
        store.add(make_rule(id=1))
        DeleteRule(store, iptables, logger, audit).execute(1)
        assert store.get(1) is None
        assert len(iptables.removed) == 1


class TestListRules:
    def test_empty(self, store):
        assert ListRules(store).execute() == []

    def test_with_rules(self, store, make_rule):
        store.add(make_rule(id=1))
        store.add(make_rule(id=2))
        assert len(ListRules(store).execute()) == 2