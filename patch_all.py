#!/usr/bin/env python3
"""wg-relay v6 一站式补丁包。幂等，可重复执行。"""

from __future__ import annotations

import argparse
import difflib
import shutil
import sys
from datetime import datetime
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _c(code, msg):
    return f"\033[{code}m{msg}\033[0m"


def info(m): print(_c("0;34", "[info]"), m)
def ok(m):   print(_c("0;32", "[ ok ]"), m)
def skip(m): print(_c("1;33", "[skip]"), m)
def fail(m):
    print(_c("0;31", "[fail]"), m, file=sys.stderr)
    sys.exit(1)


class Patcher:
    def __init__(self, path: Path):
        if not path.is_file():
            fail(f"文件不存在: {path}")
        self.path = path
        self.orig = path.read_text(encoding="utf-8")
        self.text = self.orig
        self.changes = []

    def replace(self, old, new, label, *, optional=False):
        if old not in self.text:
            if new in self.text:
                skip(f"{label}（已应用）")
                return
            if optional:
                skip(f"{label}（锚点未找到）")
                return
            fail(f"{label}: 锚点未找到\n--- 片段 ---\n{old[:240]}")
        cnt = self.text.count(old)
        if cnt > 1:
            fail(f"{label}: 锚点出现 {cnt} 次，需唯一")
        self.text = self.text.replace(old, new, 1)
        self.changes.append(label)
        ok(label)

    def append(self, content, label):
        marker = content.strip()[:80]
        if marker and marker in self.text:
            skip(f"{label}（已应用）")
            return
        if not self.text.endswith("\n"):
            self.text += "\n"
        self.text += content
        self.changes.append(label)
        ok(label)

    def save(self, backup=True):
        if self.text == self.orig:
            info(f"{self.path}: 无变更")
            return
        if backup:
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(self.path, self.path.with_name(f"{self.path.name}.bak-{ts}"))
        tmp = self.path.with_name(f"{self.path.name}.tmp")
        tmp.write_text(self.text, encoding="utf-8")
        tmp.replace(self.path)
        ok(f"{self.path}: 已写回（{len(self.changes)} 处）")

    def diff(self):
        if self.text == self.orig:
            info(f"{self.path}: 无变更")
            return
        sys.stdout.writelines(difflib.unified_diff(
            self.orig.splitlines(keepends=True),
            self.text.splitlines(keepends=True),
            fromfile=str(self.path) + " (原)",
            tofile=str(self.path) + " (新)",
            n=3,
        ))


# ═══════════════════════════════════════════════════════════
# 补丁函数
# ═══════════════════════════════════════════════════════════


def patch_iptables(root, dry):
    info("=== iptables.py: counters 换行注释 ===")
    p = Patcher(root / "src/wgrelay/iptables.py")
    old = '''    def counters(self, comment: str) -> tuple[int, int]:
        """返回 (packets, bytes)。"""
        out = self._run("filter", self.chain_filter, "-L", "-n", "-v", "-x")
        for line in out.splitlines():
            if comment in line:
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        return int(parts[0]), int(parts[1])
                    except ValueError:
                        continue
        return 0, 0
'''
    new = '''    def counters(self, comment: str) -> tuple[int, int]:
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
'''
    p.replace(old, new, "iptables.counters 修复")
    p.diff() if dry else p.save()


def patch_auth(root, dry):
    info("=== web/auth.py: 凭据缺失 + save_password ===")
    p = Patcher(root / "src/wgrelay/web/auth.py")

    old = '''def load_credentials() -> tuple[str, str]:
    """从 .credentials 读 (username, hash)。"""
    path = current_app.config["SETTINGS"].credentials_file
    if not path.exists():
        return "admin", generate_password_hash("admin")
    user, pwd_hash = "admin", ""
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("WEB_USER="):
            user = line.split("=", 1)[1]
        elif line.startswith("WEB_PASS_HASH="):
            pwd_hash = line.split("=", 1)[1]
    return user, pwd_hash
'''
    new = '''def load_credentials() -> tuple[str | None, str | None]:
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
'''
    p.replace(old, new, "auth.load_credentials 修复")

    old = '''def verify(username: str, password: str) -> bool:
    expected_user, pwd_hash = load_credentials()
    if username != expected_user or not pwd_hash:
        return False
    return check_password_hash(pwd_hash, password)
'''
    new = '''def verify(username: str, password: str) -> bool:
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
    path.write_text("\\n".join(out) + "\\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
'''
    p.replace(old, new, "auth.verify + save_password")
    p.diff() if dry else p.save()


def patch_middleware(root, dry):
    info("=== web/middleware.py: traceback + 参数错误 ===")
    p = Patcher(root / "src/wgrelay/web/middleware.py")

    old = '''    @app.errorhandler(500)
    def _server_error(e):
        logger = app.config["CONTAINER"].logger
        logger.error("http.500",
                     request_id=getattr(g, "request_id", ""),
                     path=request.path, error=str(e))
        return {"status": "error", "message": "internal server error"}, 500
'''
    new = '''    @app.errorhandler(500)
    def _server_error(e):
        import traceback
        tb = traceback.format_exc()
        logger = app.config["CONTAINER"].logger
        logger.error("http.500",
                     request_id=getattr(g, "request_id", ""),
                     path=request.path,
                     error=str(e),
                     traceback=tb)
        try:
            app.logger.error("HTTP 500 on %s\\n%s", request.path, tb)
        except Exception:
            pass
        return {"status": "error", "message": "internal server error"}, 500

    @app.errorhandler(ValueError)
    @app.errorhandler(TypeError)
    def _bad_input(e):
        return {"status": "error",
                "message": f"请求参数错误: {e}"}, 400
'''
    p.replace(old, new, "middleware traceback + handler")
    p.diff() if dry else p.save()


def patch_routes(root, dry):
    info("=== web/routes.py: 新接口 + 入参 ===")
    p = Patcher(root / "src/wgrelay/web/routes.py")

    old = '''def _settings():
    return current_app.config["SETTINGS"]
'''
    new = '''def _settings():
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
'''
    p.replace(old, new, "routes._parse_int helper")

    old = '''    cmd = AddRuleCmd(
        name=data.get("name", ""),
        protocol=data.get("protocol", "udp"),
        listen_ip=data.get("listen_ip", "0.0.0.0/0"),
        listen_port=int(data.get("listen_port", 0)),
        target_ip=data.get("target_ip", ""),
        target_port=int(data.get("target_port", 0)),
        enabled=bool(data.get("enabled", True)),
        description=data.get("description", ""),
    )
'''
    new = '''    cmd = AddRuleCmd(
        name=data.get("name", ""),
        protocol=data.get("protocol", "udp"),
        listen_ip=data.get("listen_ip", "0.0.0.0/0"),
        listen_port=_parse_int(data, "listen_port", required=True),
        target_ip=data.get("target_ip", ""),
        target_port=_parse_int(data, "target_port", required=True),
        enabled=bool(data.get("enabled", True)),
        description=data.get("description", ""),
    )
'''
    p.replace(old, new, "routes.api_rules_add 入参")

    old = '''    cmd = UpdateRuleCmd(
        rule_id=rule_id,
        name=data.get("name"),
        protocol=data.get("protocol"),
        listen_ip=data.get("listen_ip"),
        listen_port=int(data["listen_port"]) if data.get("listen_port") else None,
        target_ip=data.get("target_ip"),
        target_port=int(data["target_port"]) if data.get("target_port") else None,
        enabled=data.get("enabled"),
        description=data.get("description"),
    )
'''
    new = '''    cmd = UpdateRuleCmd(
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
'''
    p.replace(old, new, "routes.api_rules_update 入参")

    appended = '''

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
'''
    p.append(appended, "routes 追加密码/导入接口")
    p.diff() if dry else p.save()


def patch_lib_sh(root, dry):
    info("=== installer/lib.sh ===")
    path = root / "installer/lib.sh"
    if not path.is_file():
        skip("installer/lib.sh 不存在，跳过")
        return
    p = Patcher(path)

    old = '''    local protocol="http" port="80"
    if [[ "${ARGS[skip_ssl]}" != "true" && -n "${ARGS[domain]}" ]]; then
        protocol="https"; port="443"
    fi
'''
    new = '''    local protocol="http" port="80"
    if [[ "${ARGS[skip_ssl]}" != "true" ]]; then
        protocol="https"; port="443"
    fi
'''
    p.replace(old, new, "lib.sh print_summary")

    old = '''uninstall() {
    echo "警告：将删除所有 WireGuard 中继配置"
    read -rp "输入 YES 确认: " confirm
    [[ "$confirm" == "YES" ]] || { echo "已取消"; exit 0; }
'''
    new = '''uninstall() {
    [[ $EUID -eq 0 ]] || die "请用 root 运行"
    if [[ "${ARGS[non_interactive]:-false}" != "true" ]]; then
        echo "警告：将删除所有 WireGuard 中继配置"
        read -rp "输入 YES 确认: " confirm
        [[ "$confirm" == "YES" ]] || { echo "已取消"; exit 0; }
    fi
'''
    p.replace(old, new, "lib.sh uninstall 加 root 检查")

    old = '''        install)   main_install "$@" ;;
        uninstall) uninstall ;;
'''
    new = '''        install)   main_install "$@" ;;
        uninstall) parse_args "$@"; uninstall ;;
'''
    p.replace(old, new, "lib.sh main 里 parse_args")

    if not p.text.endswith("\n"):
        p.text += "\n"
        p.changes.append("lib.sh 末尾换行")
        ok("lib.sh 末尾换行")
    else:
        skip("lib.sh 末尾换行（已有）")

    p.diff() if dry else p.save()


# ═══════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════


def main():
    ap = argparse.ArgumentParser(description="wg-relay v6 补丁包")
    ap.add_argument("--root", default=".")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-backup", action="store_true")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if not (root / "src/wgrelay").is_dir():
        fail(f"未找到 src/wgrelay（当前: {root}）")

    info(f"仓库根目录: {root}")
    if args.dry_run:
        info("DRY RUN，不写文件")

    patch_iptables(root, args.dry_run)
    patch_auth(root, args.dry_run)
    patch_middleware(root, args.dry_run)
    patch_routes(root, args.dry_run)
    patch_lib_sh(root, args.dry_run)

    print()
    info("补丁处理完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
