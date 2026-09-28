"""v5 → v6 迁移测试。"""

import json
import os
from pathlib import Path

import pytest

# 动态导入 scripts 目录
import sys
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from importlib import import_module
migrate = import_module("migrate-v5-to-v6".replace("-", "_"))


@pytest.fixture
def v5_dir(tmp_path):
    """构造一个 v5 配置目录。"""
    cfg = tmp_path / "wg-relay"
    cfg.mkdir()
    rules_dir = cfg / "rules"
    rules_dir.mkdir()

    # 3 条规则
    (rules_dir / "rule_1.json").write_text(json.dumps({
        "id": 1, "name": "rule one", "protocol": "udp",
        "listen_ip": "0.0.0.0/0", "listen_port": 51620,
        "target_ip": "10.0.0.1", "target_port": 51620,
        "enabled": True, "description": "",
        "created_at": "2024-01-01T00:00:00",
        "updated_at": "2024-01-01T00:00:00",
    }))
    (rules_dir / "rule_2.json").write_text(json.dumps({
        "id": 2, "name": "rule two", "protocol": "tcp",
        "listen_ip": "0.0.0.0/0", "listen_port": 80,
        "target_ip": "10.0.0.2", "target_port": 8080,
        "enabled": False, "description": "disabled",
        "created_at": "2024-01-02T00:00:00",
        "updated_at": "2024-01-02T00:00:00",
    }))
    (rules_dir / "rule_3.json").write_text("{invalid json")

    # config.json
    (cfg / "config.json").write_text(json.dumps({
        "relay_name": "test", "master_ip": "1.2.3.4",
        "web_port": 8080,
    }))

    # credentials
    (cfg / ".credentials").write_text(
        "WEB_USER=admin\nWEB_PASS=SecretPass123\n"
    )

    return cfg


class TestMigration:
    def test_collects_valid_rules(self, v5_dir):
        m = migrate.Migration(v5_dir, dry_run=True)
        rules = m._collect_rules()
        assert len(rules) == 2
        assert rules[0]["id"] == 1
        assert rules[1]["id"] == 2

    def test_skips_invalid_json(self, v5_dir):
        m = migrate.Migration(v5_dir, dry_run=True)
        rules = m._collect_rules()
        ids = [r["id"] for r in rules]
        assert 3 not in ids
        assert m.stats["rules_skipped"] == 1

    def test_dry_run_does_not_write(self, v5_dir):
        m = migrate.Migration(v5_dir, dry_run=True)
        m.run()
        assert not (v5_dir / "rules.json").exists()

    def test_full_run_creates_rules_json(self, v5_dir):
        m = migrate.Migration(v5_dir, dry_run=False)
        m._backup = lambda: None  # 跳过备份
        m.run()
        assert (v5_dir / "rules.json").exists()
        data = json.loads((v5_dir / "rules.json").read_text())
        assert data["version"] == 1
        assert len(data["rules"]) == 2

    def test_credentials_get_hash(self, v5_dir):
        m = migrate.Migration(v5_dir, dry_run=False)
        m._backup = lambda: None
        m.run()
        creds = (v5_dir / ".credentials").read_text()
        assert "WEB_PASS_HASH=" in creds
        assert "WEB_USER=admin" in creds

    def test_secret_key_generated(self, v5_dir):
        m = migrate.Migration(v5_dir, dry_run=False)
        m._backup = lambda: None
        m.run()
        assert (v5_dir / ".secret_key").exists()
        assert len((v5_dir / ".secret_key").read_bytes()) == 32

    def test_rules_json_has_0600(self, v5_dir):
        m = migrate.Migration(v5_dir, dry_run=False)
        m._backup = lambda: None
        m.run()
        mode = os.stat(v5_dir / "rules.json").st_mode & 0o777
        assert mode == 0o600

    def test_skips_if_already_migrated(self, v5_dir):
        (v5_dir / "rules.json").write_text('{"version":1,"rules":[]}')
        m = migrate.Migration(v5_dir, dry_run=False)
        result = m.run()
        assert result == 0
        # 原文件未被覆盖
        data = json.loads((v5_dir / "rules.json").read_text())
        assert data["rules"] == []

    def test_backup_created(self, v5_dir):
        m = migrate.Migration(v5_dir, dry_run=False)
        m.run()
        backups = list(v5_dir.parent.glob("wg-relay.v5-backup-*"))
        assert len(backups) == 1

    def test_id_conflict_reassigned(self, v5_dir):
        # 制造一个 id 冲突
        (v5_dir / "rules" / "rule_dup.json").write_text(json.dumps({
            "id": 1, "name": "dup", "protocol": "udp",
            "listen_ip": "0.0.0.0/0", "listen_port": 999,
            "target_ip": "10.0.0.9", "target_port": 999,
            "enabled": True,
            "created_at": "2024-01-01T00:00:00",
            "updated_at": "2024-01-01T00:00:00",
        }))
        m = migrate.Migration(v5_dir, dry_run=True)
        rules = m._collect_rules()
        ids = [r["id"] for r in rules]
        assert len(ids) == len(set(ids)), "id 应唯一"