"""所有 HTTP 路由：API + 页面。"""

from __future__ import annotations

from datetime import datetime

from flask import (
    Blueprint, current_app, jsonify, redirect,
    render_template, request, session, url_for,
)

from wgrelay.stats import format_bits, format_bytes
from wgrelay.use_cases import AddRuleCmd, UpdateRuleCmd
from wgrelay.web.auth import login_required, verify

bp = Blueprint("main", __name__)


def _c():
    return current_app.config["CONTAINER"]


def _settings():
    return current_app.config["SETTINGS"]


def _parse_int(data: dict, key: str, *, required: bool = True):
    """安全地把 dict 字段转 int。缺字段或非法值抛 DomainError。"""
    if key not in data or data[key] in (None, ""):
        if required:
            from wgrelay.errors import DomainError
            raise DomainError(f"缺少必填字段: {key}")
        return None
    try:
        return int(data[key])
    except (TypeError, ValueError):
        from wgrelay.errors import DomainError
        raise DomainError(f"字段 {key} 必须是整数: {data[key]!r}")


# ═══════════════════════════════════════════════════════════
# 页面
# ═══════════════════════════════════════════════════════════


@bp.get("/")
def index():
    if session.get("logged_in"):
        return redirect(url_for("main.dashboard"))
    return redirect(url_for("main.login"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("logged_in"):
        return redirect(url_for("main.dashboard"))
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if verify(username, password):
            session["logged_in"] = True
            session["username"] = username
            session.permanent = bool(request.form.get("remember"))
            _c().audit.record(username, "login", "session")
            return redirect(url_for("main.dashboard"))
        error = "用户名或密码错误"
    return render_template("login.html", error=error,
                           version=_settings().relay_name)


@bp.get("/logout")
def logout():
    username = session.get("username", "anonymous")
    _c().audit.record(username, "logout", "session")
    session.clear()
    return redirect(url_for("main.login"))


@bp.get("/dashboard")
@login_required
def dashboard():
    rules = _c().list_rules().execute()
    stats = _c().get_stats().execute()
    enriched = []
    for r in rules:
        s = stats.get(r.id)
        enriched.append({
            "id": r.id, "name": r.name, "enabled": r.enabled,
            "protocol": r.protocol.value,
            "listen": f"{r.listen.raw}:{r.listen_port}",
            "target": f"{r.target_ip}:{r.target_port}",
            "description": r.description,
            "speed": format_bits(s.current_bps) if s else "0 bps",
            "speed_bps": s.current_bps if s else 0,
            "total": format_bytes(s.bytes) if s else "0 B",
            "max_bps_10s": s.max_bps_10s if s else 0,
        })
    return render_template("dashboard.html", rules=enriched,
                           relay_name=_settings().relay_name,
                           now=datetime.now())


# ═══════════════════════════════════════════════════════════
# 认证 API
# ═══════════════════════════════════════════════════════════


@bp.get("/api/auth/me")
@login_required
def api_me():
    return jsonify({"status": "success",
                    "data": {"username": session.get("username")}})


# ═══════════════════════════════════════════════════════════
# 规则 API
# ═══════════════════════════════════════════════════════════


@bp.get("/api/rules")
@login_required
def api_rules_list():
    rules = _c().list_rules().execute()
    return jsonify({"status": "success",
                    "data": [r.to_dict() for r in rules]})


@bp.post("/api/rules")
@login_required
def api_rules_add():
    data = request.get_json(force=True, silent=True) or {}
    cmd = AddRuleCmd(
        name=data.get("name", ""),
        protocol=data.get("protocol", "udp"),
        listen_ip=data.get("listen_ip", "0.0.0.0/0"),
        listen_port=_parse_int(data, "listen_port", required=True),
        target_ip=data.get("target_ip", ""),
        target_port=_parse_int(data, "target_port", required=True),
        enabled=bool(data.get("enabled", True)),
        description=data.get("description", ""),
    )
    rid = _c().add_rule().execute(cmd, actor=session.get("username", "web"))
    return jsonify({"status": "success", "data": {"rule_id": rid}}), 201


@bp.put("/api/rules/<int:rule_id>")
@login_required
def api_rules_update(rule_id: int):
    data = request.get_json(force=True, silent=True) or {}
    cmd = UpdateRuleCmd(
        rule_id=rule_id,
        name=data.get("name"),
        protocol=data.get("protocol"),
        listen_ip=data.get("listen_ip"),
        listen_port=_parse_int(data, "listen_port", required=False),
        target_ip=data.get("target_ip"),
        target_port=_parse_int(data, "target_port", required=False),
        enabled=data.get("enabled"),
        description=data.get("description"),
    )
    _c().update_rule().execute(cmd, actor=session.get("username", "web"))
    return jsonify({"status": "success"})


@bp.delete("/api/rules/<int:rule_id>")
@login_required
def api_rules_delete(rule_id: int):
    _c().delete_rule().execute(rule_id, actor=session.get("username", "web"))
    return jsonify({"status": "success"})


@bp.post("/api/rules/<int:rule_id>/toggle")
@login_required
def api_rules_toggle(rule_id: int):
    data = request.get_json(force=True, silent=True) or {}
    enabled = bool(data.get("enabled", False))
    _c().toggle_rule().execute(rule_id, enabled,
                               actor=session.get("username", "web"))
    return jsonify({"status": "success"})


@bp.post("/api/rules/reload")
@login_required
def api_rules_reload():
    _c().reload_rules().execute(actor=session.get("username", "web"))
    return jsonify({"status": "success"})


# ═══════════════════════════════════════════════════════════
# 统计 API
# ═══════════════════════════════════════════════════════════


@bp.get("/api/stats")
@login_required
def api_stats():
    stats = _c().get_stats().execute()
    return jsonify({"status": "success", "data": {
        str(rid): {
            "rule_id": s.rule_id,
            "packets": s.packets,
            "bytes": s.bytes,
            "bytes_formatted": format_bytes(s.bytes),
            "current_bps": s.current_bps,
            "current_formatted": format_bits(s.current_bps),
            "instant_bps": s.instant_bps,
            "max_bps_10s": s.max_bps_10s,
        }
        for rid, s in stats.items()
    }})


@bp.get("/api/system/status")
@login_required
def api_system_status():
    s = _c().system
    st = s.get_status()
    iface = s.get_interface(_settings().public_interface)
    return jsonify({"status": "success", "data": {
        "cpu_percent": st.cpu_percent,
        "memory_percent": st.memory_percent,
        "memory_used_gb": st.memory_used_gb,
        "memory_total_gb": st.memory_total_gb,
        "disk_percent": st.disk_percent,
        "disk_used_gb": st.disk_used_gb,
        "disk_total_gb": st.disk_total_gb,
        "uptime": st.uptime_human,
        "uptime_seconds": st.uptime_seconds,
        "web_active": s.service_active("wg-relay-web"),
        "nginx_active": s.service_active("nginx"),
        "interface": {
            "name": iface.name,
            "upload_bps": iface.upload_bps,
            "download_bps": iface.download_bps,
            "upload_formatted": format_bits(iface.upload_bps),
            "download_formatted": format_bits(iface.download_bps),
            "total_upload": iface.total_upload,
            "total_download": iface.total_download,
            "total_upload_formatted": format_bytes(iface.total_upload),
            "total_download_formatted": format_bytes(iface.total_download),
        } if iface else None,
    }})


@bp.get("/api/system/health")
def api_health():
    return jsonify({"status": "success",
                    "data": _c().health_check().execute()})


# ═══════════════════════════════════════════════════════════
# 密码修改 & 规则导入
# ═══════════════════════════════════════════════════════════


@bp.post("/api/auth/password")
@login_required
def api_change_password():
    """修改 Web 登录密码。"""
    data = request.get_json(force=True, silent=True) or {}
    old_password = data.get("old_password", "")
    new_password = data.get("new_password", "")
    username = session.get("username", "admin")

    if not verify(username, old_password):
        return jsonify({"status": "error", "message": "原密码错误"}), 400
    if not isinstance(new_password, str) or len(new_password) < 6:
        return jsonify({"status": "error", "message": "新密码至少 6 位"}), 400
    if len(new_password) > 128:
        return jsonify({"status": "error", "message": "新密码过长"}), 400

    from wgrelay.web.auth import save_password
    save_password(new_password)
    _c().audit.record(username, "change_password", "session")
    return jsonify({"status": "success"})


@bp.post("/api/rules/import")
@login_required
def api_rules_import():
    """从 JSON 导入规则。

    Body: {"mode": "append"|"replace", "rules": [ {...}, ... ]}
    """
    data = request.get_json(force=True, silent=True) or {}
    mode = data.get("mode", "append")
    rules = data.get("rules", [])
    if mode not in ("append", "replace"):
        return jsonify({"status": "error",
                        "message": "mode 必须是 append 或 replace"}), 400
    if not isinstance(rules, list):
        return jsonify({"status": "error",
                        "message": "rules 必须是数组"}), 400
    if len(rules) > 500:
        return jsonify({"status": "error",
                        "message": "一次最多导入 500 条"}), 400

    actor = session.get("username", "web")
    c = _c()

    if mode == "replace":
        for r in list(c.list_rules().execute()):
            try:
                c.delete_rule().execute(r.id, actor=actor)
            except Exception:
                pass

    added = 0
    failed: list[dict] = []
    for idx, item in enumerate(rules):
        if not isinstance(item, dict):
            failed.append({"index": idx, "error": "不是对象"})
            continue
        try:
            cmd = AddRuleCmd(
                name=str(item.get("name", "")) or f"imported-{idx + 1}",
                protocol=str(item.get("protocol", "udp")),
                listen_ip=str(item.get("listen_ip", "0.0.0.0/0")),
                listen_port=int(item.get("listen_port", 0)),
                target_ip=str(item.get("target_ip", "")),
                target_port=int(item.get("target_port", 0)),
                enabled=bool(item.get("enabled", True)),
                description=str(item.get("description", "")),
            )
            c.add_rule().execute(cmd, actor=actor)
            added += 1
        except Exception as e:
            failed.append({"index": idx,
                           "name": item.get("name"),
                           "error": str(e)})

    return jsonify({
        "status": "success",
        "data": {"added": added, "failed": failed, "mode": mode},
    })
