#!/bin/bash
# 安装器所有函数。按段组织。

# ═══════════════════════════════════════════════════════════
# 常量与颜色
# ═══════════════════════════════════════════════════════════

readonly RED='\033[0;31m' GREEN='\033[0;32m' YELLOW='\033[1;33m'
readonly BLUE='\033[0;34m' CYAN='\033[0;36m' NC='\033[0m'

readonly CONFIG_DIR="/etc/wg-relay"
readonly WEB_DIR="/opt/wg-relay"
readonly VENV_DIR="$WEB_DIR/venv"
readonly NGINX_CONF_DIR="/etc/nginx/conf.d"
readonly CERT_DIR="/etc/ssl/wg-relay"
readonly LOG_FILE="/var/log/wg-relay.log"
readonly WEB_SERVICE="wg-relay-web"
readonly CHAIN_FILTER="WG_RELAY"
readonly CHAIN_NAT="WG_RELAY_NAT"

# ═══════════════════════════════════════════════════════════
# 日志
# ═══════════════════════════════════════════════════════════

_ts() { date '+%Y-%m-%d %H:%M:%S'; }
log()     { echo -e "${GREEN}[$(_ts)]${NC} $*" | tee -a "$LOG_FILE" >&2; }
info()    { echo -e "${BLUE}[$(_ts)]${NC} $*" | tee -a "$LOG_FILE" >&2; }
warn()    { echo -e "${YELLOW}[$(_ts)]${NC} $*" | tee -a "$LOG_FILE" >&2; }
error()   { echo -e "${RED}[$(_ts)]${NC} $*" | tee -a "$LOG_FILE" >&2; }
success() { echo -e "${GREEN}[$(_ts)]${NC} $*" | tee -a "$LOG_FILE" >&2; }
die()     { error "$*"; exit 1; }

# ═══════════════════════════════════════════════════════════
# 锁
# ═══════════════════════════════════════════════════════════

acquire_lock() {
    mkdir -p "$CONFIG_DIR"
    exec 9>"$CONFIG_DIR/.lock"
    flock -w 30 9 || die "无法获取安装锁"
    trap 'flock -u 9 2>/dev/null; exec 9>&-' EXIT INT TERM
}

# ═══════════════════════════════════════════════════════════
# 参数
# ═══════════════════════════════════════════════════════════

declare -A ARGS=(
    [relay_name]="relay-server"
    [master_ip]=""
    [master_port]="51620"
    [relay_port]="51620"
    [domain]=""
    [email]=""
    [web_user]="admin"
    [web_pass]=""
    [skip_ssl]="false"
    [non_interactive]="false"
)

# 记录哪些参数由命令行显式提供，交互模式据此跳过已给出的项
declare -A PROVIDED=()

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --name)         ARGS[relay_name]="$2"; PROVIDED[relay_name]=1; shift 2 ;;
            --master-ip)    ARGS[master_ip]="$2"; PROVIDED[master_ip]=1; shift 2 ;;
            --master-port)  ARGS[master_port]="$2"; PROVIDED[master_port]=1; shift 2 ;;
            --relay-port)   ARGS[relay_port]="$2"; PROVIDED[relay_port]=1; shift 2 ;;
            --domain)       ARGS[domain]="$2"; PROVIDED[domain]=1; shift 2 ;;
            --email)        ARGS[email]="$2"; PROVIDED[email]=1; shift 2 ;;
            --web-user)     ARGS[web_user]="$2"; PROVIDED[web_user]=1; shift 2 ;;
            --web-pass)     ARGS[web_pass]="$2"; PROVIDED[web_pass]=1; shift 2 ;;
            --no-ssl)       ARGS[skip_ssl]="true"; PROVIDED[skip_ssl]=1; shift ;;
            -n|--non-interactive) ARGS[non_interactive]="true"; shift ;;
            -h|--help)      show_help; exit 0 ;;
            *) die "未知参数: $1" ;;
        esac
    done
}

show_help() {
    cat <<EOF
WireGuard 中继安装器

用法: $0 install [选项]

不带任何选项时会进入交互式配置。

选项:
  --name NAME          中继名称（默认 relay-server）
  --master-ip IP       主服务器 IP
  --master-port PORT   主服务器端口（默认 51620）
  --relay-port PORT    中继端口（默认 51620）
  --domain DOMAIN      域名（启用 SSL）
  --email EMAIL        邮箱（Let's Encrypt 通知）
  --web-user USER      Web 用户名（默认 admin）
  --web-pass PASS      Web 密码（默认随机）
  --no-ssl             禁用 SSL
  -n, --non-interactive 非交互，不弹任何提示
EOF
}

validate_args() {
    [[ -n "${ARGS[master_ip]}" ]] || \
        die "缺少 --master-ip（或去掉 -n 使用交互模式）"
    local _seg _ipok=1
    IFS='.' read -r -a _segs <<< "${ARGS[master_ip]}"
    [[ ${#_segs[@]} -eq 4 ]] || _ipok=0
    for _seg in "${_segs[@]}"; do
        [[ "$_seg" =~ ^[0-9]+$ ]] || { _ipok=0; continue; }
        (( _seg >= 0 && _seg <= 255 )) || _ipok=0
    done
    (( _ipok )) || die "IP 格式错误: ${ARGS[master_ip]}"
    for p in "${ARGS[master_port]}" "${ARGS[relay_port]}"; do
        [[ "$p" =~ ^[0-9]+$ && "$p" -ge 1 && "$p" -le 65535 ]] || \
            die "端口无效: $p"
    done
    [[ -n "${ARGS[web_pass]}" ]] || \
        ARGS[web_pass]="$(openssl rand -base64 12 | tr -d '/+=' | head -c 16)"
}

# ═══════════════════════════════════════════════════════════
# 检测
# ═══════════════════════════════════════════════════════════

detect_os() {
    [[ -f /etc/os-release ]] || die "无法检测 OS"
    # shellcheck disable=SC1091
    . /etc/os-release
    OS="$ID"
    case "$OS" in
        ubuntu|debian|centos|rhel|fedora|almalinux|rocky) ;;
        *) die "不支持的 OS: $OS" ;;
    esac
    log "检测到系统: $OS $VERSION_ID"
}

detect_network() {
    PUBLIC_INTERFACE="$(ip route | awk '/default/ {print $5; exit}')"
    [[ -n "$PUBLIC_INTERFACE" ]] || die "无法检测公网接口"

    for svc in "https://api.ipify.org" "https://ifconfig.me"; do
        PUBLIC_IP="$(curl -fsS --max-time 5 "$svc" 2>/dev/null || true)"
        [[ -n "$PUBLIC_IP" ]] && break
    done
    [[ -n "$PUBLIC_IP" ]] || PUBLIC_IP="$(ip -4 addr show "$PUBLIC_INTERFACE" \
        | awk '/inet / {print $2}' | cut -d/ -f1 | head -1)"

    log "公网接口: $PUBLIC_INTERFACE, IP: $PUBLIC_IP"
}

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

# ═══════════════════════════════════════════════════════════
# 依赖
# ═══════════════════════════════════════════════════════════

install_deps() {
    info "安装系统依赖..."
    case "$OS" in
        ubuntu|debian)
            export DEBIAN_FRONTEND=noninteractive
            apt-get update -y
            apt-get install -y --no-install-recommends \
                iptables iptables-persistent iproute2 curl jq \
                python3 python3-venv python3-pip \
                nginx certbot python3-certbot-nginx openssl
            ;;
        centos|rhel|fedora|almalinux|rocky)
            local mgr="dnf"; command -v dnf >/dev/null || mgr="yum"
            $mgr install -y iptables iptables-services iproute curl jq \
                python3 python3-pip \
                nginx certbot python3-certbot-nginx openssl
            ;;
    esac
    success "系统依赖安装完成"
}

setup_python_env() {
    info "创建 Python 虚拟环境..."
    mkdir -p "$WEB_DIR"
    python3 -m venv "$VENV_DIR"
    "$VENV_DIR/bin/pip" install --upgrade pip wheel
    "$VENV_DIR/bin/pip" install --no-cache-dir "$SCRIPT_ROOT"
    success "Python 环境就绪"
}

# ═══════════════════════════════════════════════════════════
# 内核
# ═══════════════════════════════════════════════════════════

configure_kernel() {
    info "配置内核参数..."
    cat > /etc/sysctl.d/99-wg-relay.conf <<EOF
net.ipv4.ip_forward = 1
net.ipv6.conf.all.forwarding = 1
net.ipv4.conf.all.rp_filter = 0
net.ipv4.conf.default.rp_filter = 0
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
EOF
    sysctl -p /etc/sysctl.d/99-wg-relay.conf >/dev/null 2>&1 || true
    success "内核参数配置完成"
}

# ═══════════════════════════════════════════════════════════
# iptables 引导
# ═══════════════════════════════════════════════════════════

bootstrap_iptables() {
    info "初始化 iptables 链..."
    iptables -N "$CHAIN_FILTER" 2>/dev/null || true
    iptables -t nat -N "$CHAIN_NAT" 2>/dev/null || true
    iptables -F "$CHAIN_FILTER" 2>/dev/null || true
    iptables -t nat -F "$CHAIN_NAT" 2>/dev/null || true

    iptables -C FORWARD -j "$CHAIN_FILTER" 2>/dev/null || \
        iptables -I FORWARD 1 -j "$CHAIN_FILTER"
    iptables -t nat -C PREROUTING -j "$CHAIN_NAT" 2>/dev/null || \
        iptables -t nat -I PREROUTING 1 -j "$CHAIN_NAT"

    # 基础放行
    iptables -C INPUT -i lo -j ACCEPT 2>/dev/null || \
        iptables -A INPUT -i lo -j ACCEPT
    iptables -C INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT 2>/dev/null || \
        iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    iptables -C INPUT -p icmp -j ACCEPT 2>/dev/null || \
        iptables -A INPUT -p icmp -j ACCEPT
    iptables -C INPUT -p tcp --dport 22 -j ACCEPT 2>/dev/null || \
        iptables -A INPUT -p tcp --dport 22 -j ACCEPT
    iptables -C INPUT -p udp --dport "${ARGS[relay_port]}" -j ACCEPT 2>/dev/null || \
        iptables -A INPUT -p udp --dport "${ARGS[relay_port]}" -j ACCEPT
    iptables -C FORWARD -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT 2>/dev/null || \
        iptables -A FORWARD -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT

    success "iptables 链初始化完成"
}

# ═══════════════════════════════════════════════════════════
# 配置渲染
# ═══════════════════════════════════════════════════════════

render_template() {
    local tpl="$1" out="$2"; shift 2
    local content; content="$(cat "$tpl")"
    while [[ $# -gt 0 ]]; do
        local key="$1" val="$2"; shift 2
        content="${content//__${key}__/$val}"
    done
    printf '%s\n' "$content" > "$out"
}

render_configs() {
    info "渲染配置文件..."
    mkdir -p "$CONFIG_DIR"

    # rules.json 初始为空
    if [[ ! -f "$CONFIG_DIR/rules.json" ]]; then
        echo '{"version":1,"rules":[]}' > "$CONFIG_DIR/rules.json"
    fi

    # 凭据
    local pwd_hash
    pwd_hash="$("$VENV_DIR/bin/python" -c \
        "from werkzeug.security import generate_password_hash; \
         print(generate_password_hash('${ARGS[web_pass]}'))")"
    cat > "$CONFIG_DIR/.credentials" <<EOF
WEB_USER=${ARGS[web_user]}
WEB_PASS=${ARGS[web_pass]}
WEB_PASS_HASH=$pwd_hash
EOF
    chmod 600 "$CONFIG_DIR/.credentials"

    # 默认规则（转发到主服务器）
    "$VENV_DIR/bin/wg-relay" rules add \
        --name "主服务器转发" \
        --protocol udp \
        --listen-ip "0.0.0.0/0" \
        --listen-port "${ARGS[relay_port]}" \
        --target-ip "${ARGS[master_ip]}" \
        --target-port "${ARGS[master_port]}" \
        --description "默认流量中转" 2>/dev/null || true

    success "配置完成"
}

# ═══════════════════════════════════════════════════════════
# Nginx + SSL
# ═══════════════════════════════════════════════════════════

setup_nginx_ssl() {
    info "配置 Nginx..."
    systemctl stop nginx 2>/dev/null || true

    if [[ "${ARGS[skip_ssl]}" == "true" || -z "${ARGS[domain]}" ]]; then
        render_template "$SCRIPT_ROOT/installer/nginx-http.conf.tpl" \
            "$NGINX_CONF_DIR/wg-relay.conf" \
            WEB_PORT "8080"
    else
        # 先自签名，再尝试 Let's Encrypt
        mkdir -p "$CERT_DIR"
        if [[ ! -f "$CERT_DIR/fullchain.pem" ]]; then
            generate_self_signed
        fi
        obtain_letsencrypt || generate_self_signed
        render_template "$SCRIPT_ROOT/installer/nginx-ssl.conf.tpl" \
            "$NGINX_CONF_DIR/wg-relay.conf" \
            DOMAIN "${ARGS[domain]}" \
            CERT_DIR "$CERT_DIR" \
            WEB_PORT "8080"
    fi

    nginx -t || die "Nginx 配置测试失败"
    systemctl enable nginx
    systemctl restart nginx
    success "Nginx 配置完成"
}

generate_self_signed() {
    info "生成自签名证书..."
    mkdir -p "$CERT_DIR"
    local cn="${ARGS[domain]:-localhost}"
    openssl req -x509 -nodes -days 3650 -newkey rsa:2048 \
        -keyout "$CERT_DIR/privkey.pem" \
        -out "$CERT_DIR/fullchain.pem" \
        -subj "/CN=$cn" 2>/dev/null
    chmod 600 "$CERT_DIR/privkey.pem"
    chmod 644 "$CERT_DIR/fullchain.pem"
}

obtain_letsencrypt() {
    [[ -n "${ARGS[email]}" ]] || return 1
    command -v certbot >/dev/null || return 1
    certbot certonly --standalone --non-interactive --agree-tos \
        --email "${ARGS[email]}" -d "${ARGS[domain]}" 2>/dev/null || return 1
    cp "/etc/letsencrypt/live/${ARGS[domain]}/fullchain.pem" "$CERT_DIR/"
    cp "/etc/letsencrypt/live/${ARGS[domain]}/privkey.pem" "$CERT_DIR/"
    chmod 600 "$CERT_DIR/privkey.pem"
    return 0
}

# ═══════════════════════════════════════════════════════════
# systemd
# ═══════════════════════════════════════════════════════════

install_systemd_units() {
    info "安装 systemd 单元..."
    sed -e "s|__VENV__|$VENV_DIR|g" \
        -e "s|__WEB_DIR__|$WEB_DIR|g" \
        -e "s|__WEB_PORT__|8080|g" \
        "$SCRIPT_ROOT/installer/wg-relay-web.service" \
        > "/etc/systemd/system/${WEB_SERVICE}.service"

    systemctl daemon-reload
    systemctl enable "$WEB_SERVICE"
    systemctl restart "$WEB_SERVICE"
    sleep 2
    systemctl is-active --quiet "$WEB_SERVICE" || \
        warn "Web 服务启动慢，请查看: journalctl -u $WEB_SERVICE -n 30"
    success "systemd 单元安装完成"
}

save_iptables() {
    if command -v netfilter-persistent >/dev/null; then
        netfilter-persistent save >/dev/null 2>&1 || true
    elif [[ -f /etc/sysconfig/iptables ]]; then
        iptables-save > /etc/sysconfig/iptables
    else
        mkdir -p /etc/iptables
        iptables-save > /etc/iptables/rules.v4
    fi
}

# ═══════════════════════════════════════════════════════════
# 验证
# ═══════════════════════════════════════════════════════════

verify() {
    info "验证安装..."
    "$VENV_DIR/bin/python" -c "import wgrelay" || die "Python 包导入失败"
    "$VENV_DIR/bin/wg-relay" --help >/dev/null || die "CLI 不可用"
    systemctl is-active --quiet "$WEB_SERVICE" || die "Web 服务未运行"
    iptables -L "$CHAIN_FILTER" >/dev/null 2>&1 || die "iptables 链未创建"
    success "验证通过"
}

# ═══════════════════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════════════════

main_install() {
    echo -e "${CYAN}"
    echo "=========================================="
    echo "  WireGuard 中继安装器 v6.0"
    echo "=========================================="
    echo -e "${NC}"

    [[ $EUID -eq 0 ]] || die "请用 root 运行"
    acquire_lock
    parse_args "$@"
    detect_os
    detect_network
    interactive_prompt
    validate_args
    confirm_summary

    install_deps
    configure_kernel
    bootstrap_iptables
    setup_python_env
    render_configs
    setup_nginx_ssl
    install_systemd_units
    save_iptables
    verify

    print_summary
}

print_summary() {
    local protocol="http" port="80"
    if [[ "${ARGS[skip_ssl]}" != "true" ]]; then
        protocol="https"; port="443"
    fi

    echo ""
    echo -e "${GREEN}==========================================${NC}"
    echo -e "${GREEN}  安装完成${NC}"
    echo -e "${GREEN}==========================================${NC}"
    echo ""
    echo "Web 访问: $protocol://${ARGS[domain]:-$PUBLIC_IP}:$port"
    echo "用户名:   ${ARGS[web_user]}"
    echo "密码:     ${ARGS[web_pass]}"
    echo "凭据文件: $CONFIG_DIR/.credentials"
    echo ""
    echo "管理命令:"
    echo "  wg-relay rules list"
    echo "  wg-relay stats show"
    echo "  wg-relay system reload"
    echo "  wg-relay system health"
    echo ""
}

uninstall() {
    [[ $EUID -eq 0 ]] || die "请用 root 运行"
    if [[ "${ARGS[non_interactive]:-false}" != "true" ]]; then
        echo "警告：将删除所有 WireGuard 中继配置"
        read -rp "输入 YES 确认: " confirm
        [[ "$confirm" == "YES" ]] || { echo "已取消"; exit 0; }
    fi

    systemctl stop "$WEB_SERVICE" 2>/dev/null || true
    systemctl disable "$WEB_SERVICE" 2>/dev/null || true
    rm -f "/etc/systemd/system/${WEB_SERVICE}.service"

    # 清 iptables
    while iptables -C FORWARD -j "$CHAIN_FILTER" 2>/dev/null; do
        iptables -D FORWARD -j "$CHAIN_FILTER"
    done
    while iptables -t nat -C PREROUTING -j "$CHAIN_NAT" 2>/dev/null; do
        iptables -t nat -D PREROUTING -j "$CHAIN_NAT"
    done
    iptables -F "$CHAIN_FILTER" 2>/dev/null || true
    iptables -X "$CHAIN_FILTER" 2>/dev/null || true
    iptables -t nat -F "$CHAIN_NAT" 2>/dev/null || true
    iptables -t nat -X "$CHAIN_NAT" 2>/dev/null || true

    rm -rf "$CONFIG_DIR" "$WEB_DIR" "$CERT_DIR"
    rm -f "$NGINX_CONF_DIR/wg-relay.conf"
    systemctl daemon-reload
    systemctl restart nginx 2>/dev/null || true

    echo "卸载完成"
}

main() {
    local cmd="${1:-install}"
    shift || true
    case "$cmd" in
        install)   main_install "$@" ;;
        uninstall) parse_args "$@"; uninstall ;;
        version)   echo "wg-relay installer v6.0" ;;
        help|--help|-h) show_help ;;
        *)         die "未知命令: $cmd" ;;
    esac
}
