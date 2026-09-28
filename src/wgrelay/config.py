"""配置加载：环境变量 + 默认值，路径从 config_dir 派生。"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WGRELAY_",
        env_file="/etc/wg-relay/.env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 根路径
    config_dir: Path = Path("/etc/wg-relay")
    log_dir: Path = Path("/var/log")

    # 可选显式覆盖（为 None 时从 config_dir/log_dir 派生）
    rules_file: Path | None = None
    secret_key_file: Path | None = None
    credentials_file: Path | None = None
    log_file: Path | None = None
    audit_file: Path | None = None

    # iptables
    chain_filter: str = "WG_RELAY"
    chain_nat: str = "WG_RELAY_NAT"

    # Web
    web_host: str = "127.0.0.1"
    web_port: int = 8080
    session_lifetime_hours: int = 4

    # 中继身份
    relay_name: str = "relay-server"
    public_ip: str = ""
    public_interface: str = "eth0"

    # 采集
    stats_interval_seconds: float = 1.0
    stats_history_size: int = 60

    @model_validator(mode="after")
    def _derive_paths(self) -> "Settings":
        """凡是没显式指定的路径，从 config_dir / log_dir 派生。"""
        if self.rules_file is None:
            self.rules_file = self.config_dir / "rules.json"
        if self.secret_key_file is None:
            self.secret_key_file = self.config_dir / ".secret_key"
        if self.credentials_file is None:
            self.credentials_file = self.config_dir / ".credentials"
        if self.log_file is None:
            self.log_file = self.log_dir / "wg-relay.log"
        if self.audit_file is None:
            self.audit_file = self.log_dir / "wg-relay-audit.log"
        return self

    def ensure_dirs(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
