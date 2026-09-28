#!/usr/bin/env python3
"""
WireGuard 中继 v5 → v6 数据迁移工具。

v5 结构：
    /etc/wg-relay/
      ├── config.json
      ├── .credentials
      └── rules/
          ├── rule_1.json
          ├── rule_2.json
          └── ...

v6 结构：
    /etc/wg-relay/
      ├── config.json         # 保留（可选重写）
      ├── .credentials        # 重写为含 WEB_PASS_HASH
      ├── rules.json          # 新：所有规则合并到此
      └── .secret_key         # 新：Web session key

用法：
    sudo python3 scripts/migrate-v5-to-v6.py
    sudo python3 scripts/migrate-v5-to-v6.py --dry-run
    sudo python3 scripts/migrate-v5-to-v6.py --config-dir /custom/path
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path


# ═══════════════════════════════════════════════════════════
# 日志
# ═══════════════════════════════════════════════════════════

class C:
    R = "\033[0;31m"
    G = "\033[0;32m"
    Y = "\033[1;33m"
    B = "\033[0;34m"
    N = "\033[0m"


def log(msg: str) -> None:
    print(f"{C.G}[migrate]{C.N} {msg}")


def warn(msg: str) -> None:
    print(f"{C.Y}[warn]{C.N} {msg}", file=sys.stderr)


def err(msg: str) -> None:
    print(f"{C.R}[error]{C.N} {msg}", file=sys.stderr)


def info(msg: str) -> None:
    print(f"{C.B}[info]{C.N} {msg}")


# ═══════════════════════════════════════════════════════════
# 迁移器
# ═══════════════════════════════════════════════════════════

V6_SCHEMA_VERSION = 1
BACKUP_SUFFIX = f".v5-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}"


class Migration:
    def __init__(self, config_dir: Path, dry_run: bool = False):
        self.config_dir = config_dir
        self.rules_dir = config_dir / "rules"
        self.rules_file = config_dir / "rules.json"
        self.credentials_file = config_dir / ".credentials"
        self.secret_key_file = config_dir / ".secret_key"
        self.config_file = config_dir / "config.json"
        self.dry_run = dry_run
        self.stats = {
            "rules_migrated": 0,
            "rules_skipped": 0,
            "warnings": [],
        }

    # ═══ 主流程 ═══

    def run(self) -> int:
        info(f"配置目录: {self.config_dir}")
        if self.dry_run:
            warn("DRY RUN：不会修改任何文件")

        if not self.config_dir.exists():
            err(f"配置目录不存在: {self.config_dir}")
            return 1

        # 检查是否已经迁移过
        if self.rules_file.exists():
            warn(f"rules.json 已存在，跳过迁移: {self.rules_file}")
            warn("如需重新迁移，请先备份并删除 rules.json")
            return 0

        # 1. 备份
        if not self.dry_run:
            self._backup()

        # 2. 迁移规则
        rules = self._collect_rules()
        if not rules:
            warn("未找到任何 v5 规则，将创建空的 rules.json")

        # 3. 写入 v6 rules.json
        self._write_rules_json(rules)

        # 4. 迁移凭据
        self._migrate_credentials()

        # 5. 生成 secret key
        self._ensure_secret_key()

        # 6. 更新 config.json（可选）
        self._update_config()

        # 7. 提示手动操作
        self._print_next_steps()

        return 0

    # ═══ 备份 ═══

    def _backup(self) -> None:
        backup_dir = self.config_dir.parent / f"{self.config_dir.name}{BACKUP_SUFFIX}"
        log(f"备份 {self.config_dir} → {backup_dir}")
        shutil.copytree(self.config_dir, backup_dir)
        info(f"备份完成: {backup_dir}")

    # ═══ 收集 v5 规则 ═══

    def _collect_rules(self) -> list[dict]:
        if not self.rules_dir.exists():
            return []

        rule_files = sorted(self.rules_dir.glob("rule_*.json"))
        if not rule_files:
            return []

        log(f"发现 {len(rule_files)} 个 v5 规则文件")
        rules: list[dict] = []
        used_ids: set[int] = set()
        next_id = 1

        for rf in rule_files:
            try:
                data = json.loads(rf.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as e:
                warn(f"跳过损坏文件 {rf.name}: {e}")
                self.stats["rules_skipped"] += 1
                continue

            rule = self._normalize_rule(data, rf, used_ids, next_id)
            if rule is None:
                self.stats["rules_skipped"] += 1
                continue

            rules.append(rule)
            used_ids.add(rule["id"])
            next_id = max(next_id, rule["id"] + 1)
            self.stats["rules_migrated"] += 1

        # 按 id 排序
        rules.sort(key=lambda r: r["id"])
        return rules

    def _normalize_rule(
        self,
        data: dict,
        source: Path,
        used_ids: set[int],
        next_id: int,
    ) -> dict | None:
        """把 v5 规则 dict 规范化为 v6 格式。"""
        try:
            # v5 字段可能有多种写法，统一处理
            rule_id = int(data.get("id", next_id))
            # 冲突时重新分配
            if rule_id in used_ids:
                warn(f"{source.name}: id={rule_id} 重复，重新分配为 {next_id}")
                rule_id = next_id

            name = str(data.get("name", f"migrated-{rule_id}")).strip()
            if not name:
                name = f"migrated-{rule_id}"

            protocol = str(data.get("protocol", "udp")).lower()
            if protocol not in ("tcp", "udp"):
                warn(f"{source.name}: 未知协议 {protocol!r}，回退为 udp")
                protocol = "udp"

            listen_ip = str(data.get("listen_ip", "0.0.0.0/0")).strip() or "0.0.0.0/0"
            listen_port = int(data.get("listen_port", 51620))
            target_ip = str(data.get("target_ip", "")).strip()
            target_port = int(data.get("target_port", 51620))

            if not target_ip:
                warn(f"{source.name}: 缺少 target_ip，跳过")
                return None

            # 端口范围校验
            for pname, pval in (("listen_port", listen_port), ("target_port", target_port)):
                if not (1 <= pval <= 65535):
                    warn(f"{source.name}: {pname}={pval} 超出范围，跳过")
                    return None

            created = data.get("created_at") or datetime.now(timezone.utc).isoformat()
            updated = data.get("updated_at") or created

            return {
                "id": rule_id,
                "name": name,
                "protocol": protocol,
                "listen_ip": listen_ip,
                "listen_port": listen_port,
                "target_ip": target_ip,
                "target_port": target_port,
                "enabled": bool(data.get("enabled", True)),
                "description": str(data.get("description", "")),
                "created_at": created,
                "updated_at": updated,
            }
        except (ValueError, TypeError, KeyError) as e:
            warn(f"{source.name}: 解析失败 {e}")
            return None

    # ═══ 写入 rules.json ═══

    def _write_rules_json(self, rules: list[dict]) -> None:
        payload = {
            "version": V6_SCHEMA_VERSION,
            "rules": rules,
        }
        if self.dry_run:
            info(f"[DRY] 将写入 {len(rules)} 条规则到 {self.rules_file}")
            return

        self.rules_file.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.chmod(self.rules_file, 0o600)
        log(f"写入 {len(rules)} 条规则 → {self.rules_file}")

    # ═══ 凭据迁移 ═══

    def _migrate_credentials(self) -> None:
        if not self.credentials_file.exists():
            warn(f"凭据文件不存在: {self.credentials_file}，跳过")
            return

        content = self.credentials_file.read_text(encoding="utf-8")
        parsed: dict[str, str] = {}
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                parsed[k.strip()] = v.strip()

        user = parsed.get("WEB_USER", "admin")
        plain_pass = parsed.get("WEB_PASS", "")
        existing_hash = parsed.get("WEB_PASS_HASH", "")

        # 已有 hash，直接用
        if existing_hash:
            new_hash = existing_hash
        elif plain_pass:
            new_hash = self._hash_password(plain_pass)
        else:
            warn("凭据文件里既无 WEB_PASS 也无 WEB_PASS_HASH，跳过")
            return

        lines = [
            "# WireGuard Relay 管理凭据（v6）",
            f"# 迁移时间: {datetime.now(timezone.utc).isoformat()}",
            f"WEB_USER={user}",
        ]
        # 保留明文密码（供用户首次查看），但标注建议删除
        if plain_pass:
            lines.append(f"WEB_PASS={plain_pass}")
            lines.append("# 提示：确认可登录后，可删除上面一行 WEB_PASS 以提高安全性")
        lines.append(f"WEB_PASS_HASH={new_hash}")

        if self.dry_run:
            info(f"[DRY] 将重写 {self.credentials_file}")
            return

        self.credentials_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(self.credentials_file, 0o600)
        log(f"凭据已迁移: {self.credentials_file}")

    def _hash_password(self, plain: str) -> str:
        try:
            from werkzeug.security import generate_password_hash
        except ImportError:
            err("缺少 werkzeug，无法生成密码哈希。请先安装：pip install werkzeug")
            sys.exit(2)
        return generate_password_hash(plain)

    # ═══ Secret Key ═══

    def _ensure_secret_key(self) -> None:
        if self.secret_key_file.exists():
            info("secret key 已存在，跳过")
            return

        if self.dry_run:
            info(f"[DRY] 将生成 {self.secret_key_file}")
            return

        key = os.urandom(32)
        self.secret_key_file.write_bytes(key)
        os.chmod(self.secret_key_file, 0o600)
        log(f"生成 secret key: {self.secret_key_file}")

    # ═══ 更新 config.json ═══

    def _update_config(self) -> None:
        """保留 v5 的字段，补齐 v6 需要的字段。"""
        if not self.config_file.exists():
            warn(f"config.json 不存在: {self.config_file}，跳过")
            return

        try:
            data = json.loads(self.config_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            warn(f"读取 config.json 失败: {e}，跳过")
            return

        # 补齐 v6 字段
        defaults = {
            "web_host": "127.0.0.1",
            "web_port": data.get("web_port", 8080),
            "session_lifetime_hours": 4,
            "stats_interval_seconds": 1.0,
            "stats_history_size": 60,
            "iptables_chain": "WG_RELAY",
            "iptables_chain_nat": "WG_RELAY_NAT",
            "migrated_from_v5_at": datetime.now(timezone.utc).isoformat(),
        }
        changed = False
        for k, v in defaults.items():
            if k not in data:
                data[k] = v
                changed = True

        if not changed:
            info("config.json 已是最新，无需修改")
            return

        if self.dry_run:
            info(f"[DRY] 将更新 {self.config_file}")
            return

        self.config_file.write_text(
            json.dumps(data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        log(f"config.json 已更新: {self.config_file}")

    # ═══ 提示 ═══

    def _print_next_steps(self) -> None:
        print()
        print(f"{C.G}════════════════════════════════════════{C.N}")
        print(f"{C.G}  迁移完成{C.N}")
        print(f"{C.G}════════════════════════════════════════{C.N}")
        print()
        print(f"  规则迁移:  {self.stats['rules_migrated']} 条")
        print(f"  规则跳过:  {self.stats['rules_skipped']} 条")
        if self.stats["warnings"]:
            print(f"  警告:      {len(self.stats['warnings'])} 条")
        print()
        print("  下一步：")
        print("    1. 安装 v6：")
        print("       sudo ./install.sh install --master-ip <IP>")
        print("       或直接：")
        print("       sudo systemctl restart wg-relay-web")
        print("    2. 验证：")
        print("       wg-relay rules list")
        print("       wg-relay system health")
        print("    3. 确认无误后，删除 v5 残留：")
        print(f"       sudo rm -rf {self.rules_dir}")
        print()


# ═══════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="WireGuard 中继 v5 → v6 数据迁移",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument(
        "--config-dir",
        type=Path,
        default=Path("/etc/wg-relay"),
        help="配置目录（默认 /etc/wg-relay）",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="只演示，不修改任何文件",
    )
    p.add_argument(
        "--no-backup",
        action="store_true",
        help="跳过备份（不推荐）",
    )
    return p.parse_args()


def main() -> int:
    if os.geteuid() != 0:
        err("请用 root 运行（需要写 /etc/wg-relay）")
        return 1

    args = parse_args()
    m = Migration(args.config_dir, dry_run=args.dry_run)
    if args.no_backup:
        # 猴子补丁：跳过备份
        m._backup = lambda: info("跳过备份（--no-backup）")
    return m.run()


if __name__ == "__main__":
    sys.exit(main())