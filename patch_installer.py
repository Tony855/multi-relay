#!/usr/bin/env python3
"""精准修改 installer/lib.sh，为其添加交互式输入能力。"""

from __future__ import annotations

import argparse
import difflib
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path


def _c(code, msg):
    return f"\033[{code}m{msg}\033[0m"


def info(msg):
    print(_c("0;34", "[info]"), msg)


def ok(msg):
    print(_c("0;32", "[ ok ]"), msg)


def skip(msg):
    print(_c("1;33", "[skip]"), msg)


def fail(msg):
    print(_c("0;31", "[fail]"), msg, file=sys.stderr)
    sys.exit(1)


class Patcher:
    def __init__(self, path):
        if not path.is_file():
            fail(f"文件不存在: {path}")
        self.path = path
        self.orig = path.read_text(encoding="utf-8")
        self.text = self.orig
        self.changes = []

    def replace(self, old, new, label, *, optional=False):
        if new in self.text:
            skip(f"{label}（已应用）")
            return
        cnt = self.text.count(old)
        if cnt == 0:
            if optional:
                skip(f"{label}（锚点未找到，跳过）")
                return
            fail(f"{label}: 锚点未找到\n--- 片段 ---\n{old[:240]}")
        if cnt > 1:
            fail(f"{label}: 锚点出现 {cnt} 次，需唯一")
        self.text = self.text.replace(old, new, 1)
        self.changes.append(label)
        ok(label)

    def sub_all_re(self, pattern, repl, label, *, expect_min=1):
        new_text, n = re.subn(pattern, repl, self.text)
        if n < expect_min:
            fail(f"{label}: 只匹配到 {n} 处（期望 >= {expect_min}）")
        self.text = new_text
        self.changes.append(f"{label} ×{n}")
        ok(f"{label} ×{n}")

    def save(self, *, backup=True):
        if self.text == self.orig:
            info("无变更")
            return
        if backup:
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            bak = self.path.with_name(f"{self.path.name}.bak-{ts}")
            shutil.copy2(self.path, bak)
            info(f"已备份 → {bak.name}")
        tmp = self.path.with_name(f"{self.path.name}.tmp")
        tmp.write_text(self.text, encoding="utf-8")
        tmp.replace(self.path)
        ok(f"已写回 {self.path}（共 {len(self.changes)} 处变更）")

    def show_diff(self):
        if self.text == self.orig:
            info("无变更")
            return
        diff = difflib.unified_diff(
            self.orig.splitlines(keepends=True),
            self.text.splitlines(keepends=True),
            fromfile=str(self.path) + " (原)",
            tofile=str(self.path) + " (新)",
            n=3,
        )
        sys.stdout.writelines(diff)


INTERACTIVE_BLOCK = r'''
# ═══════════════════════════════════════════════════════════
# 交互式输入
# ═══════════════════════════════════════════════════════════

_prompt() {
    local var="$1" label="$2" default="${3:-}" required="${4:-false}"
    [[ -n "${PROVIDED[$var]:-}" ]] && return 0

    local hint="" input
    [[ -n "$default" ]] && hint=" [${default}]"

    while true; do
        printf "${CYAN}?${NC} %s%s: " "$label" "$hint" >&2
        read -r input || die "输入中断"
        input="${input:-$default}"

        if [[ -z "$input" ]]; then
            if [[ "$required" == "true" ]]; then
                warn "此项必填"
                continue
            fi
            ARGS[$var]=""
            return 0
        fi
        ARGS[$var]="$input"
        return 0
    done
}

_prompt_ip() {
    local var="$1" label="$2" required="${3:-true}"
    [[ -n "${PROVIDED[$var]:-}" ]] && return 0
    local seg
    while true; do
        _prompt "$var" "$label" "" "$required"
        [[ -z "${ARGS[$var]}" ]] && return 0
        local ipok=1
        IFS='.' read -r -a _segs <<< "${ARGS[$var]}"
        [[ ${#_segs[@]} -eq 4 ]] || ipok=0
        for seg in "${_segs[@]}"; do
            if [[ ! "$seg" =~ ^[0-9]+$ ]]; then
                ipok=0; continue
            fi
            (( seg >= 0 && seg <= 255 )) || ipok=0
        done
        (( ipok )) && return 0
        warn "IP 格式错误（每段 0-255）"
        ARGS[$var]=""
    done
}

_prompt_port() {
    local var="$1" label="$2" default="$3"
    [[ -n "${PROVIDED[$var]:-}" ]] && return 0
    while true; do
        _prompt "$var" "$label" "$default" "true"
        if [[ "${ARGS[$var]}" =~ ^[0-9]+$ ]] \
           && (( ARGS[$var] >= 1 && ARGS[$var] <= 65535 )); then
            return 0
        fi
        warn "端口无效（1-65535）"
        ARGS[$var]=""
    done
}

_prompt_yesno() {
    local var="$1" label="$2" default="${3:-n}"
    [[ -n "${PROVIDED[$var]:-}" ]] && return 0

    local hint="[y/N]" input
    [[ "$default" == "y" ]] && hint="[Y/n]"

    while true; do
        printf "${CYAN}?${NC} %s %s: " "$label" "$hint" >&2
        read -r input || die "输入中断"
        input="${input,,}"
        [[ -z "$input" ]] && input="$default"
        case "$input" in
            y|yes) ARGS[$var]="true";  return 0 ;;
            n|no)  ARGS[$var]="false"; return 0 ;;
            *) warn "请输入 y 或 n" ;;
        esac
    done
}

interactive_prompt() {
    [[ "${ARGS[non_interactive]}" == "true" ]] && return 0
    [[ -t 0 ]] || return 0
    [[ -n "${PROVIDED[master_ip]:-}" ]] && return 0

    echo >&2
    echo -e "${CYAN}══════════════════════════════════════════════${NC}" >&2
    echo -e "${CYAN}  交互式配置${NC}" >&2
    echo -e "${CYAN}  回车使用默认值 / Ctrl-C 退出${NC}" >&2
    echo -e "${CYAN}══════════════════════════════════════════════${NC}" >&2
    echo >&2

    _prompt relay_name "中继名称" "relay-server"

    echo >&2
    info "主服务器 = 运行 WireGuard 服务端、接收本机转发流量的节点"
    _prompt_ip master_ip "主服务器 IP"
    _prompt_port master_port "主服务器 WireGuard 端口" "51620"

    echo >&2
    info "客户端将连接到本机的以下端口"
    _prompt_port relay_port "本机监听端口（UDP）" "51620"

    echo >&2
    _prompt_yesno skip_ssl "跳过 SSL，仅用 HTTP" "n"
    if [[ "${ARGS[skip_ssl]}" != "true" ]]; then
        _prompt domain "域名（如 relay.example.com，留空则用自签名）" "" "false"
        if [[ -n "${ARGS[domain]}" ]]; then
            _prompt email "邮箱（Let's Encrypt 通知，可留空）" "" "false"
        fi
    fi

    echo >&2
    info "Web 管理面板的登录凭据"
    _prompt web_user "Web 用户名" "admin"
    if [[ -z "${PROVIDED[web_pass]:-}" ]]; then
        local pwd_input
        printf "${CYAN}?${NC} Web 密码（留空则自动生成）: " >&2
        read -rs pwd_input || die "输入中断"
        echo >&2
        ARGS[web_pass]="$pwd_input"
    fi

    echo >&2
}

confirm_summary() {
    [[ "${ARGS[non_interactive]}" == "true" ]] && return 0
    [[ -t 0 ]] || return 0

    local web_url pass_display
    if [[ "${ARGS[skip_ssl]}" == "true" ]]; then
        web_url="http://${PUBLIC_IP:-<本机IP>}"
    elif [[ -n "${ARGS[domain]}" ]]; then
        web_url="https://${ARGS[domain]}"
    else
        web_url="https://${PUBLIC_IP:-<本机IP>}（自签名）"
    fi

    if [[ -z "${ARGS[web_pass]}" ]]; then
        pass_display="<自动生成>"
    else
        pass_display="********"
    fi

    echo >&2
    echo -e "${CYAN}────────────── 即将安装 ──────────────${NC}" >&2
    printf "  %-12s %s\n" "中继名称" "${ARGS[relay_name]}"                     >&2
    printf "  %-12s %s\n" "主服务器" "${ARGS[master_ip]}:${ARGS[master_port]}" >&2
    printf "  %-12s %s\n" "本机监听" "0.0.0.0:${ARGS[relay_port]}/udp"        >&2
    printf "  %-12s %s\n" "Web 地址" "$web_url"                                >&2
    printf "  %-12s %s\n" "Web 用户" "${ARGS[web_user]}"                       >&2
    printf "  %-12s %s\n" "Web 密码" "$pass_display"                           >&2
    echo -e "${CYAN}──────────────────────────────────────${NC}" >&2

    local ans
    while true; do
        printf "${CYAN}?${NC} 确认安装？[Y/n]: " >&2
        read -r ans || die "输入中断"
        ans="${ans,,}"
        case "${ans:-y}" in
            y|yes) return 0 ;;
            n|no)  info "已取消"; exit 0 ;;
            *) warn "请输入 y 或 n" ;;
        esac
    done
}

'''


def apply_patches(p):
    if "declare -A PROVIDED=()" in p.text:
        skip("P1 声明 PROVIDED（已应用）")
    else:
        p.replace(
            '    [non_interactive]="false"\n)',
            '    [non_interactive]="false"\n)\n\n'
            '# 记录哪些参数由命令行显式提供，交互模式据此跳过已给出的项\n'
            'declare -A PROVIDED=()',
            "P1 声明 PROVIDED",
        )

    if "PROVIDED[" in p.text:
        skip("P2 parse_args 记录来源（已应用）")
    else:
        pat = re.compile(
            r'^(?P<i>\s+)(?P<o>--[\w-]+)\)(?P<s1>\s+)'
            r'ARGS\[(?P<k>\w+)\]="\$2";(?P<s2>\s+)shift 2 ;;$',
            re.MULTILINE,
        )

        def _add_provided(m):
            return (
                f"{m['i']}{m['o']}){m['s1']}"
                f'ARGS[{m["k"]}]="$2"; PROVIDED[{m["k"]}]=1;'
                f"{m['s2']}shift 2 ;;"
            )

        p.sub_all_re(pat, _add_provided, "P2 parse_args 记录来源", expect_min=6)
        p.replace(
            '            --no-ssl)       ARGS[skip_ssl]="true"; shift ;;',
            '            --no-ssl)       ARGS[skip_ssl]="true";'
            ' PROVIDED[skip_ssl]=1; shift ;;',
            "P2b --no-ssl 记录来源",
        )

    p.replace(
        '用法: $0 install [选项]\n\n选项:\n'
        '  --name NAME          中继名称\n'
        '  --master-ip IP       主服务器 IP（必须）',
        '用法: $0 install [选项]\n\n'
        '不带任何选项时会进入交互式配置。\n\n'
        '选项:\n'
        '  --name NAME          中继名称（默认 relay-server）\n'
        '  --master-ip IP       主服务器 IP',
        "P3a show_help 增加交互说明",
    )
    p.replace(
        '  --email EMAIL        邮箱\n',
        "  --email EMAIL        邮箱（Let's Encrypt 通知）\n",
        "P3b show_help 邮箱说明",
    )
    p.replace(
        '  -n, --non-interactive 非交互\n',
        '  -n, --non-interactive 非交互，不弹任何提示\n',
        "P3c show_help -n 说明",
    )

    anchor = (
        '# ═══════════════════════════════════════════════════════════\n'
        '# 依赖\n'
        '# ═══════════════════════════════════════════════════════════\n'
    )
    if "interactive_prompt() {" in p.text:
        skip("P4 插入交互函数（已应用）")
    else:
        p.replace(anchor, INTERACTIVE_BLOCK.lstrip("\n") + anchor,
                  "P4 插入交互函数组")

    p.replace(
        '    detect_os\n'
        '    detect_network\n'
        '    validate_args\n',
        '    detect_os\n'
        '    detect_network\n'
        '    interactive_prompt\n'
        '    validate_args\n'
        '    confirm_summary\n',
        "P5 main_install 接入交互",
    )

    p.replace(
        '    [[ -n "${ARGS[master_ip]}" ]] || die "缺少 --master-ip"\n',
        '    [[ -n "${ARGS[master_ip]}" ]] || \\\n'
        '        die "缺少 --master-ip（或去掉 -n 使用交互模式）"\n',
        "P6a 缺参提示更明确",
    )
    p.replace(
        '    [[ "${ARGS[master_ip]}" =~ ^([0-9]{1,3}\\.){3}[0-9]{1,3}$ ]] || \\\n'
        '        die "IP 格式错误: ${ARGS[master_ip]}"\n',
        '    local _seg _ipok=1\n'
        '    IFS=\'.\' read -r -a _segs <<< "${ARGS[master_ip]}"\n'
        '    [[ ${#_segs[@]} -eq 4 ]] || _ipok=0\n'
        '    for _seg in "${_segs[@]}"; do\n'
        '        [[ "$_seg" =~ ^[0-9]+$ ]] || { _ipok=0; continue; }\n'
        '        (( _seg >= 0 && _seg <= 255 )) || _ipok=0\n'
        '    done\n'
        '    (( _ipok )) || die "IP 格式错误: ${ARGS[master_ip]}"\n',
        "P6b 强化 IP 段范围校验",
    )

    p.replace(
        '    iptables -N "$CHAIN_FILTER" 2>/dev/null || true\n'
        '    iptables -N "$CHAIN_NAT" 2>/dev/null || true\n'
        '    iptables -t nat -N "$CHAIN_NAT" 2>/dev/null || true\n',
        '    iptables -N "$CHAIN_FILTER" 2>/dev/null || true\n'
        '    iptables -t nat -N "$CHAIN_NAT" 2>/dev/null || true\n',
        "P7 删除误建的 filter 链",
    )


def main():
    ap = argparse.ArgumentParser(
        description="精准修改 installer/lib.sh：添加交互式输入")
    ap.add_argument("path", nargs="?", default="installer/lib.sh",
                    help="lib.sh 路径（默认 installer/lib.sh）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只显示 diff，不写回")
    ap.add_argument("--no-backup", action="store_true",
                    help="不生成 .bak 备份")
    args = ap.parse_args()

    p = Patcher(Path(args.path))
    apply_patches(p)

    if args.dry_run:
        p.show_diff()
        return 0

    p.save(backup=not args.no_backup)
    return 0


if __name__ == "__main__":
    sys.exit(main())
