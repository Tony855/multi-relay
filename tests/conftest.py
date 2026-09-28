"""共享 fixture + 测试替身。"""

import pytest
from pathlib import Path

from wgrelay.models import (
    IpAddress, ListenAddress, Port, Protocol, Rule,
)
from wgrelay.stats import RuleStats


# ═══ 测试替身 ═══

class FakeRuleStore:
    def __init__(self):
        self._rules: dict[int, Rule] = {}

    def all(self): return list(self._rules.values())
    def get(self, rid): return self._rules.get(rid)
    def add(self, r): self._rules[r.id] = r
    def update(self, r): self._rules[r.id] = r
    def delete(self, rid): self._rules.pop(rid, None)
    def next_id(self): return max(self._rules, default=0) + 1


class FakeIptables:
    def __init__(self):
        self.applied: list[Rule] = []
        self.removed: list[Rule] = []
        self.saved = False
        self.flushed = False

    def ensure_chains(self): pass
    def apply(self, r): self.applied.append(r)
    def remove(self, r): self.removed.append(r)
    def counters(self, comment): return 0, 0
    def flush_rules(self): self.flushed = True
    def save(self): self.saved = True


class FakeLogger:
    def info(self, *a, **k): pass
    def warn(self, *a, **k): pass
    def error(self, *a, **k): pass


class FakeAudit:
    def __init__(self): self.entries = []
    def record(self, *a, **k): self.entries.append((a, k))


# ═══ Fixtures ═══

@pytest.fixture
def store():
    return FakeRuleStore()


@pytest.fixture
def iptables():
    return FakeIptables()


@pytest.fixture
def logger():
    return FakeLogger()


@pytest.fixture
def audit():
    return FakeAudit()


@pytest.fixture
def make_rule():
    def _make(**kw):
        defaults = dict(
            id=1, name="test", protocol=Protocol.UDP,
            listen=ListenAddress("0.0.0.0/0"), listen_port=Port(51620),
            target_ip=IpAddress("10.0.0.1"), target_port=Port(51620),
        )
        defaults.update(kw)
        return Rule(**defaults)
    return _make


@pytest.fixture
def tmp_rules_file(tmp_path):
    return tmp_path / "rules.json"