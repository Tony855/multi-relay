"""IptablesGateway 测试。

策略：mock subprocess.run，验证命令行构造正确。
不断言真实 iptables 行为（那是 E2E 的事）。
"""

from __future__ import annotations

from unittest.mock import MagicMock, call, patch

import pytest

from wgrelay.errors import IptablesError
from wgrelay.iptables import IptablesGateway
from wgrelay.models import IpAddress, ListenAddress, Port, Protocol, Rule


# ═══════════════════════════════════════════════════════════
# 辅助
# ═══════════════════════════════════════════════════════════


def make_rule(id: int = 1, **kw) -> Rule:
    defaults = dict(
        id=id,
        name=f"rule-{id}",
        protocol=Protocol.UDP,
        listen=ListenAddress("0.0.0.0/0"),
        listen_port=Port(51620),
        target_ip=IpAddress("10.0.0.1"),
        target_port=Port(51620),
    )
    defaults.update(kw)
    return Rule(**defaults)


def _ok(stdout: str = "") -> MagicMock:
    return MagicMock(returncode=0, stdout=stdout, stderr="")


def _fail(stderr: str = "boom") -> MagicMock:
    return MagicMock(returncode=1, stdout="", stderr=stderr)


def _extract_commands(mock_run: MagicMock) -> list[list[str]]:
    """从 mock_run 的调用记录里抽出所有 argv。"""
    return [c.args[0] for c in mock_run.call_args_list if c.args]


def _has_command(commands: list[list[str]], *fragments: str) -> bool:
    """检查是否有某条命令同时包含所有片段。"""
    for cmd in commands:
        joined = " ".join(cmd)
        if all(f in joined for f in fragments):
            return True
    return False


# ═══════════════════════════════════════════════════════════
# _run 基础行为
# ═══════════════════════════════════════════════════════════


class TestRun:
    @patch("wgrelay.iptables.subprocess.run")
    def test_success_returns_stdout(self, mock_run):
        mock_run.return_value = _ok("hello")
        gw = IptablesGateway()
        out = gw._run("filter", "WG_RELAY", "-L")
        assert out == "hello"

    @patch("wgrelay.iptables.subprocess.run")
    def test_failure_raises(self, mock_run):
        mock_run.return_value = _fail("permission denied")
        gw = IptablesGateway()
        with pytest.raises(IptablesError, match="permission denied"):
            gw._run("filter", "WG_RELAY", "-L")

    @patch("wgrelay.iptables.subprocess.run")
    def test_command_shape(self, mock_run):
        """验证命令行形如: iptables -t <table> <action> <chain> <args>"""
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw._run("nat", "WG_RELAY_NAT", "-A", "-p", "udp")
        cmd = mock_run.call_args.args[0]
        assert cmd[0] == "iptables"
        assert cmd[1] == "-t"
        assert cmd[2] == "nat"
        assert cmd[3] == "-A"
        assert cmd[4] == "WG_RELAY_NAT"
        assert cmd[5:] == ["-p", "udp"]

    @patch("wgrelay.iptables.subprocess.run")
    def test_no_shell_injection(self, mock_run):
        """确认不用 shell=True。"""
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw._run("filter", "WG_RELAY", "-L")
        assert mock_run.call_args.kwargs.get("shell") is not True


# ═══════════════════════════════════════════════════════════
# ensure_chains
# ═══════════════════════════════════════════════════════════


class TestEnsureChains:
    @patch("wgrelay.iptables.subprocess.run")
    def test_creates_both_chains(self, mock_run):
        # 首次 -L 返回非 0（链不存在），后续都成功
        mock_run.side_effect = [
            _fail(), _ok(),   # filter 链不存在 → 建
            _fail(), _ok(),   # nat 链不存在 → 建
            _fail(), _ok(),   # FORWARD -C 失败 → 插
            _fail(), _ok(),   # PREROUTING -C 失败 → 插
            # 然后 5 条基础放行，各自 -C 失败 + -A
            _fail(), _ok(),
            _fail(), _ok(),
            _fail(), _ok(),
            _fail(), _ok(),
            _fail(), _ok(),
        ]
        gw = IptablesGateway()
        gw.ensure_chains()
        cmds = _extract_commands(mock_run)
        assert _has_command(cmds, "-N", "WG_RELAY")
        assert _has_command(cmds, "-N", "WG_RELAY_NAT")
        assert _has_command(cmds, "FORWARD", "-j", "WG_RELAY")
        assert _has_command(cmds, "PREROUTING", "-j", "WG_RELAY_NAT")

    @patch("wgrelay.iptables.subprocess.run")
    def test_idempotent_when_chains_exist(self, mock_run):
        """链和跳转都已存在时，不应重复创建。"""
        # 所有 -L 成功（链存在），所有 -C 成功（跳转/规则存在）
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.ensure_chains()
        cmds = _extract_commands(mock_run)
        assert not _has_command(cmds, "-N", "WG_RELAY")
        assert not _has_command(cmds, "-N", "WG_RELAY_NAT")

    @patch("wgrelay.iptables.subprocess.run")
    def test_ensures_base_rules(self, mock_run):
        mock_run.return_value = _fail()  # 全部不存在
        gw = IptablesGateway()
        # 让 _ensure_chain 里的 -L 成功，避免走建链分支
        def side_effect(cmd, **kw):
            if "-L" in cmd and "-C" not in cmd:
                return _ok()
            if "-C" in cmd:
                return _fail()
            return _ok()
        mock_run.side_effect = side_effect

        gw.ensure_chains()
        cmds = _extract_commands(mock_run)
        # lo 放行
        assert _has_command(cmds, "INPUT", "-i", "lo", "-j", "ACCEPT")
        # established 放行
        assert _has_command(cmds, "conntrack", "ESTABLISHED,RELATED")
        # icmp
        assert _has_command(cmds, "INPUT", "-p", "icmp", "-j", "ACCEPT")
        # ssh
        assert _has_command(cmds, "INPUT", "--dport", "22")


# ═══════════════════════════════════════════════════════════
# apply
# ═══════════════════════════════════════════════════════════


class TestApply:
    @patch("wgrelay.iptables.subprocess.run")
    def test_apply_creates_dnat(self, mock_run):
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.apply(make_rule(id=7))
        cmds = _extract_commands(mock_run)
        assert _has_command(
            cmds, "nat", "WG_RELAY_NAT", "-A",
            "DNAT", "--to-destination", "10.0.0.1:51620",
        )
        assert _has_command(cmds, "--comment", "WG_RELAY_RULE_7")

    @patch("wgrelay.iptables.subprocess.run")
    def test_apply_creates_forward(self, mock_run):
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.apply(make_rule(id=7))
        cmds = _extract_commands(mock_run)
        assert _has_command(
            cmds, "filter", "WG_RELAY", "-A",
            "-d", "10.0.0.1", "--dport", "51620",
            "-j", "ACCEPT", "--comment", "WG_RELAY_RULE_7",
        )

    @patch("wgrelay.iptables.subprocess.run")
    def test_apply_creates_masquerade(self, mock_run):
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.apply(make_rule(id=7))
        cmds = _extract_commands(mock_run)
        assert _has_command(
            cmds, "nat", "POSTROUTING",
            "MASQUERADE", "--comment", "WG_RELAY_RULE_7",
        )

    @patch("wgrelay.iptables.subprocess.run")
    def test_apply_specific_listen_ip(self, mock_run):
        """非 0.0.0.0 的监听 IP 应出现 -d 参数。"""
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.apply(make_rule(id=7, listen=ListenAddress("192.168.1.1")))
        cmds = _extract_commands(mock_run)
        assert _has_command(
            cmds, "nat", "WG_RELAY_NAT", "-A", "-d", "192.168.1.1",
        )

    @patch("wgrelay.iptables.subprocess.run")
    def test_apply_omits_d_for_any(self, mock_run):
        """0.0.0.0/0 时不应出现 -d 参数（在 DNAT 行）。"""
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.apply(make_rule(id=7, listen=ListenAddress("0.0.0.0/0")))
        cmds = _extract_commands(mock_run)
        dnat_cmds = [c for c in cmds if "DNAT" in c]
        assert dnat_cmds
        assert all("-d" not in c for c in dnat_cmds)

    @patch("wgrelay.iptables.subprocess.run")
    def test_apply_tcp_protocol(self, mock_run):
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.apply(make_rule(id=7, protocol=Protocol.TCP))
        cmds = _extract_commands(mock_run)
        assert _has_command(cmds, "-p", "tcp", "-m", "tcp")

    @patch("wgrelay.iptables.subprocess.run")
    def test_apply_idempotent_removes_first(self, mock_run):
        """apply 应先 remove 再加。"""
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.apply(make_rule(id=7))
        cmds = _extract_commands(mock_run)
        # 至少有一次 -D 调用（来自 remove 阶段）
        assert any("-D" in c for c in cmds)


# ═══════════════════════════════════════════════════════════
# remove
# ═══════════════════════════════════════════════════════════


class TestRemove:
    @patch("wgrelay.iptables.subprocess.run")
    def test_remove_deletes_from_three_tables(self, mock_run):
        """remove 应遍历 POSTROUTING / NAT / FORWARD 三处。"""
        # _find_line: 第一次返回 2，之后 None（表示已删净）
        def side_effect(cmd, **kw):
            if "-L" in cmd and "--line-numbers" in cmd:
                # 每个表的首次查询返回一行匹配
                if not hasattr(side_effect, "_count"):
                    side_effect._count = 0
                side_effect._count += 1
                if side_effect._count <= 3:
                    return _ok("2 0 0 ACCEPT WG_RELAY_RULE_7\n")
                return _ok("")
            return _ok()
        mock_run.side_effect = side_effect

        gw = IptablesGateway()
        gw.remove(make_rule(id=7))

        cmds = _extract_commands(mock_run)
        deletes = [c for c in cmds if "-D" in c]
        # 至少 3 次删除（每张表一次）
        assert len(deletes) >= 3

    @patch("wgrelay.iptables.subprocess.run")
    def test_remove_idempotent_when_empty(self, mock_run):
        """规则不存在时不报错。"""
        mock_run.return_value = _ok("")  # _find_line 永远返回 None
        gw = IptablesGateway()
        gw.remove(make_rule(id=7))  # 不应抛异常
        cmds = _extract_commands(mock_run)
        assert not any("-D" in c for c in cmds)

    @patch("wgrelay.iptables.subprocess.run")
    def test_remove_handles_missing_chain(self, mock_run):
        """链不存在时不报错。"""
        def side_effect(cmd, **kw):
            if "-L" in cmd:
                return _fail("No chain/target/match by that name")
            return _ok()
        mock_run.side_effect = side_effect
        gw = IptablesGateway()
        gw.remove(make_rule(id=7))  # 不应抛异常


# ═══════════════════════════════════════════════════════════
# counters
# ═══════════════════════════════════════════════════════════


class TestCounters:
    @patch("wgrelay.iptables.subprocess.run")
    def test_counters_parses_output(self, mock_run):
        # iptables -L -n -v -x 输出示例：
        #  pkts bytes target prot opt in out source destination
        #   123  4567 ACCEPT udp -- * * 0.0.0.0/0 10.0.0.1
        #          /* WG_RELAY_RULE_7 */
        mock_run.return_value = _ok(
            "Chain WG_RELAY (1 references)\n"
            "    pkts      bytes target     prot opt in     out     source               destination\n"
            "     123       4567 ACCEPT     udp  --  *      *       0.0.0.0/0            10.0.0.1\n"
            "         /* WG_RELAY_RULE_7 */\n"
        )
        gw = IptablesGateway()
        pkts, bytes_ = gw.counters("WG_RELAY_RULE_7")
        assert pkts == 123
        assert bytes_ == 4567

    @patch("wgrelay.iptables.subprocess.run")
    def test_counters_no_match_returns_zero(self, mock_run):
        mock_run.return_value = _ok("Chain WG_RELAY (1 references)\n")
        gw = IptablesGateway()
        assert gw.counters("WG_RELAY_RULE_999") == (0, 0)

    @patch("wgrelay.iptables.subprocess.run")
    def test_counters_malformed_line_returns_zero(self, mock_run):
        mock_run.return_value = _ok(
            "      abc      def ACCEPT WG_RELAY_RULE_7\n"
        )
        gw = IptablesGateway()
        assert gw.counters("WG_RELAY_RULE_7") == (0, 0)


# ═══════════════════════════════════════════════════════════
# flush_rules
# ═══════════════════════════════════════════════════════════


class TestFlush:
    @patch("wgrelay.iptables.subprocess.run")
    def test_flush_both_chains(self, mock_run):
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.flush_rules()
        cmds = _extract_commands(mock_run)
        assert _has_command(cmds, "filter", "WG_RELAY", "-F")
        assert _has_command(cmds, "nat", "WG_RELAY_NAT", "-F")


# ═══════════════════════════════════════════════════════════
# save
# ═══════════════════════════════════════════════════════════


class TestSave:
    @patch("wgrelay.iptables.shutil.which")
    @patch("wgrelay.iptables.subprocess.run")
    def test_save_uses_netfilter_persistent(self, mock_run, mock_which):
        mock_which.return_value = "/usr/sbin/netfilter-persistent"
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        gw.save()
        cmds = _extract_commands(mock_run)
        assert any("netfilter-persistent" in " ".join(c) for c in cmds)

    @patch("wgrelay.iptables.shutil.which")
    @patch("wgrelay.iptables.subprocess.run")
    def test_save_falls_back_to_iptables_save(self, mock_run, mock_which, tmp_path, monkeypatch):
        # netfilter-persistent 不存在
        mock_which.side_effect = lambda x: None
        # 重定向 iptables-save 输出路径
        monkeypatch.setattr("wgrelay.iptables.open", open)
        mock_run.return_value = MagicMock(returncode=0, stdout=b"*filter\n", stderr=b"")
        gw = IptablesGateway()
        # 不报错即可（具体落盘路径不在单测验证）
        gw.save()


# ═══════════════════════════════════════════════════════════
# _ensure_rule / _ensure_jump
# ═══════════════════════════════════════════════════════════


class TestEnsureHelpers:
    @patch("wgrelay.iptables.subprocess.run")
    def test_ensure_rule_skips_if_exists(self, mock_run):
        mock_run.return_value = _ok()  # -C 成功
        gw = IptablesGateway()
        gw._ensure_rule("filter", "INPUT", "-p", "icmp", "-j", "ACCEPT")
        cmds = _extract_commands(mock_run)
        # 只调了 -C，没有 -A
        assert not any("-A" in c for c in cmds)

    @patch("wgrelay.iptables.subprocess.run")
    def test_ensure_rule_adds_if_missing(self, mock_run):
        mock_run.return_value = _fail()
        gw = IptablesGateway()
        gw._ensure_rule("filter", "INPUT", "-p", "icmp", "-j", "ACCEPT")
        cmds = _extract_commands(mock_run)
        assert any("-A" in c for c in cmds)

    @patch("wgrelay.iptables.subprocess.run")
    def test_ensure_jump_inserts_at_top(self, mock_run):
        mock_run.return_value = _fail()  # -C 失败
        gw = IptablesGateway()
        gw._ensure_jump("filter", "FORWARD", "WG_RELAY")
        cmds = _extract_commands(mock_run)
        assert _has_command(cmds, "-I", "1", "FORWARD", "-j", "WG_RELAY")


# ═══════════════════════════════════════════════════════════
# 边界：注释含特殊字符
# ═══════════════════════════════════════════════════════════


class TestEdgeCases:
    @patch("wgrelay.iptables.subprocess.run")
    def test_comment_no_shell_expansion(self, mock_run):
        """注释通过 argv 传递，不被 shell 解释。"""
        mock_run.return_value = _ok()
        gw = IptablesGateway()
        rule = make_rule(id=1)
        # 即使 id 特殊，也不会有 shell 注入
        gw.apply(rule)
        cmds = _extract_commands(mock_run)
        # 找到含 comment 的那条
        comment_cmds = [c for c in cmds if "--comment" in c]
        assert comment_cmds
        for c in comment_cmds:
            assert "WG_RELAY_RULE_1" in c
            # 没有用 shell 拼接
            assert ";" not in " ".join(c)