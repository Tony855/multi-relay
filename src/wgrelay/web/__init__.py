"""Flask 应用工厂。"""

from __future__ import annotations

import os
from pathlib import Path

from flask import Flask

from wgrelay.config import Settings, load_settings
from wgrelay.container import Container


def _load_secret_key(path: Path) -> bytes:
    if path.exists():
        return path.read_bytes().strip()
    key = os.urandom(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(key)
    os.chmod(path, 0o600)
    return key


def create_app(settings: Settings | None = None,
               container: Container | None = None) -> Flask:
    settings = settings or load_settings()
    container = container or Container.build(settings)

    app = Flask(__name__,
                template_folder="templates",
                static_folder="static")
    app.secret_key = _load_secret_key(settings.secret_key_file)
    app.config["SETTINGS"] = settings
    app.config["CONTAINER"] = container
    app.config["PERMANENT_SESSION_LIFETIME"] = (
        settings.session_lifetime_hours * 3600
    )

    # 启动流量采集
    container.collector.start()

    # 注册路由
    from wgrelay.web.routes import bp
    app.register_blueprint(bp)

    # 中间件
    from wgrelay.web.middleware import register_middleware
    register_middleware(app)

    return app