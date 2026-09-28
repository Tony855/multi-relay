"""RuleStore 集成测试。"""

import json
import pytest
from pathlib import Path

from wgrelay.models import IpAddress, ListenAddress, Port, Protocol, Rule
from wgrelay.store import RuleStore


def make_rule(id=1, **kw):
    defaults = dict(
        id=id, name=f"rule-{id}", protocol=Protocol.UDP,
        listen=ListenAddress("0.0.0.0/0"), listen_port=Port(51620),
        target_ip=IpAddress("10.0.0.1"), target_port=Port(51620),
    )
    defaults.update(kw)
    return Rule(**defaults)


class TestRuleStore:
    def test_initializes_empty(self, tmp_path):
        store = RuleStore(tmp_path / "rules.json")
        assert store.all() == []

    def test_add_and_get(self, tmp_path):
        store = RuleStore(tmp_path / "rules.json")
        r = make_rule(1)
        store.add(r)
        got = store.get(1)
        assert got is not None
        assert got.id == 1

    def test_next_id(self, tmp_path):
        store = RuleStore(tmp_path / "rules.json")
        assert store.next_id() == 1
        store.add(make_rule(1))
        assert store.next_id() == 2
        store.add(make_rule(5))
        assert store.next_id() == 6

    def test_update(self, tmp_path):
        store = RuleStore(tmp_path / "rules.json")
        store.add(make_rule(1, name="old"))
        r = store.get(1)
        r.name = "new"
        store.update(r)
        assert store.get(1).name == "new"

    def test_delete(self, tmp_path):
        store = RuleStore(tmp_path / "rules.json")
        store.add(make_rule(1))
        store.delete(1)
        assert store.get(1) is None

    def test_atomic_write_no_partial(self, tmp_path):
        """写入失败时不应破坏原文件。"""
        store = RuleStore(tmp_path / "rules.json")
        store.add(make_rule(1))
        original = (tmp_path / "rules.json").read_text()

        # 尝试写一个无法序列化的对象
        class Bad:
            pass
        try:
            store._write({"version": 1, "rules": [Bad()]})
        except Exception:
            pass
        assert (tmp_path / "rules.json").read_text() == original