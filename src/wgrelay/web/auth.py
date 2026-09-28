"""认证：会话 + 装饰器。"""

from __future__ import annotations

from functools import wraps

from flask import current_app, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash


def load_credentials() -> tuple[str | None, str | None]:
    """从 .credentials 读 (username, hash)。

    文件缺失或无效时返回 (None, None)，调用方必须视为登录失败。
    不再静默允许 admin/admin。
    """
    path = current_app.config["SETTINGS"].credentials_file
    if not path.exists():
        return None, None
    user: str | None = None
    pwd_hash: str | None = None
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("WEB_USER="):
                user = line.split("=", 1)[1]
            elif line.startswith("WEB_PASS_HASH="):
                pwd_hash = line.split("=", 1)[1]
    except OSError:
        return None, None
    return user, pwd_hash


def verify(username: str, password: str) -> bool:
    expected_user, pwd_hash = load_credentials()
    if not expected_user or not pwd_hash:
        return False
    if username != expected_user:
        return False
    return check_password_hash(pwd_hash, password)


def save_password(new_password: str) -> None:
    """把新密码的哈希写回 .credentials，保留其他行，丢弃明文 WEB_PASS。"""
    path = current_app.config["SETTINGS"].credentials_file
    if not path.exists():
        raise FileNotFoundError(f"凭据文件不存在: {path}")

    new_hash = generate_password_hash(new_password)
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    replaced = False
    for line in lines:
        if line.startswith("WEB_PASS_HASH="):
            out.append("WEB_PASS_HASH=" + new_hash)
            replaced = True
        elif line.startswith("WEB_PASS="):
            continue
        else:
            out.append(line)
    if not replaced:
        out.append("WEB_PASS_HASH=" + new_hash)

    import os
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("logged_in"):
            if request.path.startswith("/api/"):
                return {"status": "error", "message": "未登录"}, 401
            return redirect(url_for("main.login"))
        return f(*args, **kwargs)
    return wrapper