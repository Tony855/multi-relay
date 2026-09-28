"""Web API 测试。"""

import pytest
from flask import Flask

from wgrelay.config import Settings
from wgrelay.container import Container
from wgrelay.web import create_app


@pytest.fixture
def app(tmp_path):
    settings = Settings(
        config_dir=tmp_path,
        rules_file=tmp_path / "rules.json",
        log_file=tmp_path / "log.json",
        audit_file=tmp_path / "audit.jsonl",
        secret_key_file=tmp_path / ".secret",
        credentials_file=tmp_path / ".credentials",
    )
    # 写凭据
    from werkzeug.security import generate_password_hash
    (tmp_path / ".credentials").write_text(
        f"WEB_USER=admin\nWEB_PASS_HASH={generate_password_hash('test')}\n"
    )
    return create_app(settings, Container.build(settings))


@pytest.fixture
def client(app):
    return app.test_client()


class TestAuth:
    def test_login_required(self, client):
        r = client.get("/api/rules")
        assert r.status_code in (302, 401)

    def test_login_success(self, client):
        r = client.post("/login", data={"username": "admin", "password": "test"},
                        follow_redirects=False)
        assert r.status_code == 302

    def test_login_fail(self, client):
        r = client.post("/login", data={"username": "admin", "password": "wrong"})
        assert b"error" in r.data or r.status_code == 200


class TestRulesAPI:
    @pytest.fixture
    def auth_client(self, client):
        client.post("/login", data={"username": "admin", "password": "test"})
        return client

    def test_list_empty(self, auth_client):
        r = auth_client.get("/api/rules")
        assert r.status_code == 200
        assert r.json["data"] == []

    def test_add_rule(self, auth_client):
        r = auth_client.post("/api/rules", json={
            "name": "test", "protocol": "udp",
            "listen_ip": "0.0.0.0/0", "listen_port": 51620,
            "target_ip": "10.0.0.1", "target_port": 51620,
        })
        assert r.status_code == 201
        assert r.json["data"]["rule_id"] == 1

    def test_add_rule_invalid_port(self, auth_client):
        r = auth_client.post("/api/rules", json={
            "name": "test", "protocol": "udp",
            "listen_ip": "0.0.0.0/0", "listen_port": 99999,
            "target_ip": "10.0.0.1", "target_port": 51620,
        })
        assert r.status_code == 400