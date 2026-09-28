"""iptables 操作：subprocess 封装 + 幂等。"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass

from wgrelay.errors import IptablesError
from wgrelay.models import Rule


@dataclass
class IptablesGateway:
    """iptables 网关。所有操作幂等。"""

    chain_filter: str = "WG_RELAY"
    chain_nat: str = "WG_RELAY_NAT"

    # ═══ 生命周期 ═══

    def ensure_chains(self) -> None:
        """创建自定义链并挂到系统链上。幂等。"""
        self._ensure_chain("filter", self.chain_filter)
        self._ensure_chain("nat", self.chain_nat)
        self._ensure_jump("filter", "FORWARD", self.chain_filter)
        self._ensure_jump("nat", "PREROUTING", self.chain_nat)

        # 基础放行（幂等）
        self._ensure_rule("filter", "INPUT", "-i", "lo", "-j", "ACCEPT")
        self._ensure_rule("filter", "INPUT", "-m", "conntrack",
                          "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT")
        self._ensure_rule("filter", "INPUT", "-p", "icmp", "-j", "ACCEPT")
        self._ensure_rule("filter", "INPUT", "-p", "tcp", "--dport", "22",
                          "-j", "ACCEPT")
        self._ensure_rule("filter", "FORWARD", "-m", "conntrack",
                          "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT")

    # ═══ 规则应用 ═══

    def apply(self, rule: Rule) -> None:
        """应用单条规则（先删后加，幂等）。"""
        self.remove(rule)
        c = rule.comment
        proto = rule.protocol.value

        # DNAT
        args = [
            "-p", proto, "-m", proto, "--dport", str(rule.listen_port),
            "-j", "DNAT",
            "--to-destination", f"{rule.target_ip}:{rule.target_port}",
            "-m", "comment", "--comment", c,
        ]
        if not rule.listen.is_any:
            args = ["-d", rule.listen.raw, *args]
        self._run("nat", self.chain_nat, "-A", *args)

        # FORWARD
        self._run(
            "filter", self.chain_filter, "-A",
            "-p", proto, "-m", proto,
            "-d", str(rule.target_ip), "--dport", str(rule.target_port),
            "-m", "conntrack", "--ctstate", "NEW,ESTABLISHED,RELATED",
            "-j", "ACCEPT",
            "-m", "comment", "--comment", c,
        )

        # MASQUERADE（幂等）
        self._ensure_rule(
            "nat", "POSTROUTING",
            "-p", proto,
            "-d", str(rule.target_ip), "--dport", str(rule.target_port),
            "-m", "conntrack", "--ctstate", "NEW,ESTABLISHED,RELATED",
            "-j", "MASQUERADE",
            "-m", "comment", "--comment", c,
        )

    def remove(self, rule: Rule) -> None:
        """删除规则的所有痕迹。幂等。"""
        c = rule.comment
        for table, chain in [
            ("nat", "POSTROUTING"),
            ("nat", self.chain_nat),
            ("filter", self.chain_filter),
        ]:
            while True:
                line = self._find_line(table, chain, c)
                if line is None:
                    break
                self._run(table, chain, "-D", str(line))

    # ═══ 查询 ═══

    def counters(self, comment: str) -> tuple[int, int]:
        """返回 (packets, bytes)。

        iptables -L -n -v -x 输出中，规则行过长时注释会被换行到下一行：
            123  4567 ACCEPT udp -- * * 0.0.0.0/0 10.0.0.1
                 /* WG_RELAY_RULE_7 */
        因此需同时检查当前行和上一行。
        """
        out = self._run("filter", self.chain_filter, "-L", "-n", "-v", "-x")
        prev = ""
        for line in out.splitlines():
            if comment in line:
                for candidate in (line, prev):
                    parts = candidate.split()
                    if len(parts) >= 2:
                        try:
                            return int(parts[0]), int(parts[1])
                        except ValueError:
                            continue
            prev = line
        return 0, 0

    # ═══ 维护 ═══

    def flush_rules(self) -> None:
        """清空自定义链（不删链本身）。"""
        self._run("filter", self.chain_filter, "-F")
        self._run("nat", self.chain_nat, "-F")

    def save(self) -> None:
        """持久化 iptables 规则。"""
        if shutil.which("netfilter-persistent"):
            subprocess.run(["netfilter-persistent", "save"],
                           capture_output=True, check=False)
            return
        # 回退：iptables-save
        for src, dst in [
            ("/sbin/iptables-save", "/etc/iptables/rules.v4"),
            ("/sbin/ip6tables-save", "/etc/iptables/rules.v6"),
        ]:
            if not shutil.which(src):
                continue
            try:
                out = subprocess.run([src], capture_output=True, check=True).stdout
                with open(dst, "wb") as f:
                    f.write(out)
            except Exception:
                pass

    # ═══ 内部 ═══

    def _run(self, table: str, chain: str, *args: str) -> str:
        cmd = ["iptables", "-t", table, *args[:1], chain, *args[1:]]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise IptablesError(f"{' '.join(cmd)}: {proc.stderr.strip()}")
        return proc.stdout

    def _exists(self, table: str, chain: str, *args: str) -> bool:
        cmd = ["iptables", "-t", table, "-C", chain, *args]
        return subprocess.run(cmd, capture_output=True, check=False).returncode == 0

    def _ensure_chain(self, table: str, chain: str) -> None:
        if subprocess.run(
            ["iptables", "-t", table, "-L", chain],
            capture_output=True, check=False,
        ).returncode != 0:
            self._run(table, chain, "-N")

    def _ensure_jump(self, table: str, parent: str, child: str) -> None:
        if not self._exists(table, parent, "-j", child):
            self._run(table, parent, "-I", "1", "-j", child)

    def _ensure_rule(self, table: str, chain: str, *args: str) -> None:
        if not self._exists(table, chain, *args):
            self._run(table, chain, "-A", *args)

    def _find_line(self, table: str, chain: str, comment: str) -> int | None:
        try:
            out = self._run(table, chain, "-L", "-n", "--line-numbers")
        except IptablesError:
            return None
        for line in out.splitlines():
            if comment in line:
                parts = line.split()
                if parts and parts[0].isdigit():
                    return int(parts[0])
        return None