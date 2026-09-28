"""领域模型测试。"""

import pytest
from datetime import datetime

from wgrelay.errors import (
    InvalidIpAddress, InvalidPort, PortConflict, InvalidRuleName,
)
from wgrelay.models import (
    IpAddress, ListenAddress, Port, Protocol, Rule,
    validate_name, validate_no_conflict,
)


class TestValueObjects:
    def test_valid_ip(self):
        assert str(IpAddress("1.2.3.4")) == "1.2.3.4"

    def test_invalid_ip(self):
        with pytest.raises(InvalidIpAddress):
            IpAddress("999.1.1.1")

    def test_valid_port(self):
        assert int(Port(80)) == 80

    @pytest.mark.parametrize("bad", [0, 65536, -1])
    def test_invalid_port(self, bad):
        with pytest.raises(InvalidPort):
            Port(bad)

    def test_listen_any(self):
        assert ListenAddress("0.0.0.0/0").is_any
        assert ListenAddress("0.0.0.0").is_any

    def test_protocol_parse(self):
        assert Protocol.parse("UDP") == Protocol.UDP
        assert Protocol.parse("tcp") == Protocol.TCP


class TestRule:
    def test_disable(self, make_rule):
        r = make_rule(enabled=True)
        now = datetime(2026, 1, 1)
        d = r.disable(now)
        assert d.enabled is False
        assert d.updated_at == now

    def test_disable_idempotent(self, make_rule):
        r = make_rule(enabled=False)
        assert r.disable(datetime.utcnow()) is r

    def test_comment(self, make_rule):
        assert make_rule(id=42).comment == "WG_RELAY_RULE_42"

    def test_roundtrip(self, make_rule):
        r = make_rule()
        r2 = Rule.from_dict(r.to_dict())
        assert r.id == r2.id
        assert r.name == r2.name
        assert r.protocol == r2.protocol


class TestValidation:
    def test_valid_name(self):
        validate_name("test-rule_1 中文")

    @pytest.mark.parametrize("bad", ["", "a" * 51, "bad@name"])
    def test_invalid_name(self, bad):
        with pytest.raises(InvalidRuleName):
            validate_name(bad)

    def test_conflict_same_port(self, make_rule):
        r1 = make_rule(id=1, listen_port=Port(80))
        r2 = make_rule(id=2, listen_port=Port(80))
        with pytest.raises(PortConflict):
            validate_no_conflict(r2, [r1])

    def test_no_conflict_diff_port(self, make_rule):
        r1 = make_rule(id=1, listen_port=Port(80))
        r2 = make_rule(id=2, listen_port=Port(81))
        validate_no_conflict(r2, [r1])

    def test_no_conflict_self(self, make_rule):
        r = make_rule(id=1, listen_port=Port(80))
        validate_no_conflict(r, [r])  # 自己不算冲突