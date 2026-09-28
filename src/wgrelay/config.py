"""配置加载：从环境变量 + 默认值。"""

from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WGRELAY_",
        env_file="/etc/wg-relay/.env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 路径
    config_dir: Path = Path("/etc/wg-relay")
    rules_file: Path = Path("/etc/wg-relay/rules.json")
    log_file: Path = Path("/var/log/wg-relay.log")
    audit_file: Path = Path("/var/log/wg-relay-audit.log")
    secret_key_file: Path = Path("/etc/wg-relay/.secret_key")
    credentials_file: Path = Path("/etc/wg-relay/.credentials")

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

    def ensure_dirs(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.log_file.parent.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s