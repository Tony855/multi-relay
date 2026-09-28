# WireGuard 中继运维手册

版本：v6.0
适用：单机 iptables 转发中继

---

## 目录

1. [快速诊断](#1-快速诊断)
2. [规则未生效](#2-规则未生效)
3. [Web 无法访问](#3-web-无法访问)
4. [SSL 证书问题](#4-ssl-证书问题)
5. [流量统计异常](#5-流量统计异常)
6. [端口冲突](#6-端口冲突)
7. [服务崩溃](#7-服务崩溃)
8. [备份与恢复](#8-备份与恢复)
9. [升级](#9-升级)
10. [卸载](#10-卸载)
11. [应急流程](#11-应急流程)

---

## 1. 快速诊断

**一条命令看全状态：**

```bash
wg-relay system health
```

输出：

```json
{
  "cpu_percent": 3.2,
  "web_active": true,
  "nginx_active": true
}
```

**更详细：**

```bash
# 服务状态
systemctl status wg-relay-web nginx --no-pager

# 规则
wg-relay rules list

# 流量
wg-relay stats show

# iptables 实际状态
sudo iptables -t nat -L WG_RELAY_NAT -n -v
sudo iptables -L WG_RELAY -n -v

# 最近日志
sudo journalctl -u wg-relay-web -n 50 --no-pager
sudo tail -50 /var/log/wg-relay.log
```

---

## 2. 规则未生效

### 症状

- Web 界面显示规则启用，但客户端连不上
- `iptables -t nat -L WG_RELAY_NAT` 为空

### 排查步骤

**Step 1：确认规则在存储里**

```bash
wg-relay rules list
# 或
cat /etc/wg-relay/rules.json | jq '.rules[] | {id, name, enabled}'
```

**Step 2：确认规则在 iptables 里**

```bash
sudo iptables -t nat -L WG_RELAY_NAT -n -v | grep WG_RELAY_RULE
sudo iptables -L WG_RELAY -n -v | grep WG_RELAY_RULE
```

**Step 3：如果存储有、iptables 没有 → 重载**

```bash
sudo wg-relay system reload
```

**Step 4：重载后仍没有 → 看日志**

```bash
sudo tail -100 /var/log/wg-relay.log | jq 'select(.level=="ERROR")'
```

**Step 5：手动确认 iptables 规则形态**

正确的 NAT 规则应形如：

```
DNAT  udp  --  0.0.0.0/0  0.0.0.0/0  udp dpt:51620 /* WG_RELAY_RULE_1 */ to:10.0.0.1:51620
```

如果没有 `/* WG_RELAY_RULE_N */` 注释，说明规则不是本系统创建的。

**Step 6：内核转发未开**

```bash
sysctl net.ipv4.ip_forward
# 应为 1
```

如果为 0：

```bash
sudo sysctl -w net.ipv4.ip_forward=1
sudo sysctl -p /etc/sysctl.d/99-wg-relay.conf
```

---

## 3. Web 无法访问

### 症状

浏览器打不开 `http://<ip>:80` 或 `https://<domain>`

### 排查

**Step 1：本地能否访问 Flask**

```bash
curl -v http://127.0.0.1:8080/login
```

- 能 → 问题在 Nginx 或防火墙
- 不能 → 问题在 Flask

**Step 2：Nginx 状态**

```bash
sudo systemctl status nginx
sudo nginx -t
sudo tail -50 /var/log/nginx/error.log
```

**Step 3：防火墙**

```bash
sudo iptables -L INPUT -n -v | grep -E 'dpt:(80|443)'
```

如果没有放行：

```bash
sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
```

**Step 4：云厂商安全组**

阿里云/腾讯云/AWS 需在控制台放行 80/443。

**Step 5：Flask 未启动**

```bash
sudo journalctl -u wg-relay-web -n 100 --no-pager
```

常见错误：

| 错误 | 原因 | 解决 |
|------|------|------|
| `Address already in use` | 8080 被占用 | `sudo ss -tlnp \| grep 8080` |
| `ModuleNotFoundError: wgrelay` | venv 损坏 | 重装：`sudo ./install.sh install ...` |
| `Permission denied` | 文件权限 | `sudo chown -R root:root /opt/wg-relay` |

---

## 4. SSL 证书问题

### 4.1 证书过期

**检查：**

```bash
sudo certbot certificates
openssl x509 -in /etc/ssl/wg-relay/fullchain.pem -noout -dates
```

**手动续期：**

```bash
sudo certbot renew --force-renewal
sudo cp /etc/letsencrypt/live/<domain>/fullchain.pem /etc/ssl/wg-relay/
sudo cp /etc/letsencrypt/live/<domain>/privkey.pem /etc/ssl/wg-relay/
sudo systemctl reload nginx
```

### 4.2 自动续期未生效

**检查 timer：**

```bash
systemctl list-timers | grep certbot
systemctl status certbot.timer
```

**检查 crontab（旧方式）：**

```bash
sudo crontab -l | grep certbot
```

**检查续期日志：**

```bash
sudo journalctl -u certbot --since "7 days ago"
sudo cat /var/log/letsencrypt/letsencrypt.log | tail -100
```

### 4.3 浏览器显示证书警告

**原因**：用的是自签名证书。

**解决**：

- 如果有域名 → 配置 Let's Encrypt
- 如果没域名 → 浏览器手动信任，或改用 HTTP

```bash
# 临时切回 HTTP
sudo sed -i 's/listen 443 ssl/listen 80/' /etc/nginx/conf.d/wg-relay.conf
sudo nginx -t && sudo systemctl reload nginx
```

---

## 5. 流量统计异常

### 5.1 显示为 0

**Step 1：确认 iptables 有 counter**

```bash
sudo iptables -L WG_RELAY -n -v -x | grep WG_RELAY_RULE
```

第二列应该是非零的 bytes。

**Step 2：确认 collector 在跑**

```bash
# 看线程
ps -eLf | grep wg-relay
# 或直接查 API
curl -s http://127.0.0.1:8080/api/stats -b cookies.txt | jq
```

**Step 3：如果 counter 有值但 API 返回 0 → 重启 collector**

```bash
sudo systemctl restart wg-relay-web
```

### 5.2 数值突变

**原因**：iptables counter 被重置（重启 iptables、重载规则）。

**影响**：累计流量会归零，这是预期行为。

**持久化**：v6 不持久化 counter，只持久化规则。如需长期统计，接入 Prometheus：

```bash
# /metrics 端点已提供
curl http://127.0.0.1:8080/metrics
```

### 5.3 速率显示不准

**原因**：采集间隔固定 1s，短时突发可能被平滑。

**调优**：

```bash
sudo vim /etc/wg-relay/.env
# 加入：
# WGRELAY_STATS_INTERVAL_SECONDS=0.5
# WGRELAY_STATS_HISTORY_SIZE=120
sudo systemctl restart wg-relay-web
```

---

## 6. 端口冲突

### 症状

添加规则时报 `PortConflict` 或 `端口 X 已被规则 #N 占用`。

### 排查

**Step 1：看现有规则**

```bash
wg-relay rules list | grep -E '51620|:80'
```

**Step 2：看系统监听**

```bash
sudo ss -tulpn | grep ':51620'
sudo lsof -i :51620
```

**Step 3：看 iptables**

```bash
sudo iptables -t nat -L WG_RELAY_NAT -n | grep dpt:51620
```

### 解决

- **同一端口不同协议**：UDP 和 TCP 可以共存（默认允许）
- **同一端口同一协议**：必须禁用或删除旧规则
- **系统进程占用**：修改系统服务端口，或换一个中继端口

---

## 7. 服务崩溃

### 7.1 Web 崩溃循环

**检查：**

```bash
sudo systemctl status wg-relay-web
sudo journalctl -u wg-relay-web -n 200 --no-pager
```

**常见原因：**

| 现象 | 原因 | 解决 |
|------|------|------|
| `ImportError` | 依赖丢失 | `sudo /opt/wg-relay/venv/bin/pip install -e /opt/wg-relay` |
| `PermissionError: /etc/wg-relay/rules.json` | 权限 | `sudo chmod 600 /etc/wg-relay/rules.json && sudo chown root:root ...` |
| `Address already in use` | 端口占用 | `sudo kill $(sudo lsof -t -i:8080)` |
| `json.JSONDecodeError` | rules.json 损坏 | 见下方恢复 |

### 7.2 rules.json 损坏

**症状**：`/var/log/wg-relay.log` 出现 `rules.json 损坏`。

**恢复：**

```bash
# 1. 备份坏文件
sudo cp /etc/wg-relay/rules.json /tmp/rules.json.broken

# 2. 尝试修复
python3 -m json.tool /etc/wg-relay/rules.json > /dev/null
# 如果报错，看具体位置

# 3. 从备份恢复（v6 迁移时创建的 .v5-backup-*）
ls /etc/wg-relay.v5-backup-*/
sudo cp /etc/wg-relay.v5-backup-*/rules.json /etc/wg-relay/rules.json

# 4. 或从空开始（会丢失规则，但 iptables 还在）
sudo sh -c 'echo "{\"version\":1,\"rules\":[]}" > /etc/wg-relay/rules.json'
sudo wg-relay system reload
```

### 7.3 iptables 链丢失

**症状**：`iptables -L WG_RELAY` 报 `No chain/target/match`。

**恢复：**

```bash
sudo wg-relay system reload
```

`reload` 会调 `ensure_chains()`，自动重建。

---

## 8. 备份与恢复

### 8.1 需要备份什么

| 路径 | 内容 | 频率 |
|------|------|------|
| `/etc/wg-relay/rules.json` | 规则 | 每次变更 |
| `/etc/wg-relay/.credentials` | Web 密码 | 变更时 |
| `/etc/wg-relay/config.json` | 配置 | 变更时 |
| `/etc/ssl/wg-relay/` | 证书 | 续期时 |
| `/etc/nginx/conf.d/wg-relay.conf` | Nginx | 变更时 |

### 8.2 一键备份

```bash
sudo tar -czf wg-relay-backup-$(date +%F).tar.gz \
    /etc/wg-relay \
    /etc/ssl/wg-relay \
    /etc/nginx/conf.d/wg-relay.conf
```

### 8.3 恢复

```bash
sudo tar -xzf wg-relay-backup-2026-01-01.tar.gz -C /
sudo wg-relay system reload
sudo systemctl restart wg-relay-web nginx
```

### 8.4 定时备份（cron）

```bash
sudo tee /etc/cron.daily/wg-relay-backup <<'EOF'
#!/bin/bash
BACKUP_DIR=/var/backups/wg-relay
mkdir -p "$BACKUP_DIR"
tar -czf "$BACKUP_DIR/wg-relay-$(date +%F).tar.gz" \
    /etc/wg-relay /etc/ssl/wg-relay /etc/nginx/conf.d/wg-relay.conf
find "$BACKUP_DIR" -name '*.tar.gz' -mtime +30 -delete
EOF
sudo chmod +x /etc/cron.daily/wg-relay-backup
```

---

## 9. 升级

### 9.1 小版本升级（6.0 → 6.1）

```bash
# 1. 备份
sudo tar -czf /tmp/wg-relay-pre-upgrade.tar.gz /etc/wg-relay /etc/ssl/wg-relay

# 2. 拉新代码
cd /opt/wg-relay
sudo git pull  # 或下载新 tar

# 3. 重装
sudo ./install.sh install \
    --master-ip <原IP> \
    --no-ssl  # 保留现有 SSL 配置

# 4. 验证
wg-relay system health
wg-relay rules list
```

### 9.2 大版本升级（v5 → v6）

见 `scripts/migrate-v5-to-v6.py`。

```bash
# 1. 备份
sudo tar -czf /tmp/wg-relay-v5.tar.gz /etc/wg-relay

# 2. 迁移数据
sudo python3 scripts/migrate-v5-to-v6.py --dry-run  # 先看
sudo python3 scripts/migrate-v5-to-v6.py           # 再执行

# 3. 安装 v6
sudo ./install.sh install --master-ip <原IP>

# 4. 验证
wg-relay rules list
wg-relay system health

# 5. 确认无误后，删除 v5 残留
sudo rm -rf /etc/wg-relay/rules
```

### 9.3 回滚

```bash
# 1. 停服务
sudo systemctl stop wg-relay-web

# 2. 恢复备份
sudo tar -xzf /tmp/wg-relay-pre-upgrade.tar.gz -C /

# 3. 重装旧版
cd /opt/wg-relay
sudo git checkout v5.1.0
sudo ./install.sh install ...

# 4. 启动
sudo systemctl start wg-relay-web
```

---

## 10. 卸载

```bash
sudo ./install.sh uninstall
```

会执行：

1. 停并禁用 `wg-relay-web`
2. 清理 iptables 链 `WG_RELAY` / `WG_RELAY_NAT`
3. 删除 `/etc/wg-relay`、`/opt/wg-relay`、`/etc/ssl/wg-relay`
4. 删除 Nginx 配置
5. `systemctl daemon-reload` + 重启 nginx

**保留**：`/var/log/wg-relay*.log`（手动删）

**手动彻底清理**：

```bash
sudo rm -rf /var/log/wg-relay*.log /var/log/wg-relay-audit.log
sudo rm -rf /etc/wg-relay.v5-backup-*
```

---

## 11. 应急流程

### 11.1 完全失联

**症状**：SSH 也连不上（可能 iptables 规则把自己封了）。

**恢复（通过 VNC/控制台）：**

```bash
# 1. 清空所有 iptables
sudo iptables -F
sudo iptables -t nat -F
sudo iptables -P INPUT ACCEPT
sudo iptables -P FORWARD ACCEPT

# 2. 恢复 SSH
sudo systemctl restart sshd

# 3. 恢复本系统规则
sudo wg-relay system reload
```

### 11.2 规则导致网络中断

**症状**：某条规则把关键流量劫持了。

**恢复：**

```bash
# 1. 立即禁用所有规则
sudo wg-relay rules list  # 看 id
sudo wg-relay rules disable <id>

# 或直接清空链
sudo iptables -t nat -F WG_RELAY_NAT
sudo iptables -F WG_RELAY

# 2. 修复规则
sudo wg-relay rules update <id> --listen-port <新端口>

# 3. 重载
sudo wg-relay system reload
```

### 11.3 Web 密码丢失

**恢复：**

```bash
# 1. 查看凭据文件（含明文密码）
sudo cat /etc/wg-relay/.credentials

# 2. 如果明文已删，重置：
sudo python3 - <<'EOF'
from werkzeug.security import generate_password_hash
new_pass = "NewPass123!"
print(f"WEB_PASS_HASH={generate_password_hash(new_pass)}")
print(f"新密码：{new_pass}")
EOF

# 3. 更新 .credentials
sudo vim /etc/wg-relay/.credentials
# 替换 WEB_PASS_HASH= 那一行

# 4. 重启
sudo systemctl restart wg-relay-web
```

### 11.4 磁盘满

**检查：**

```bash
df -h
du -sh /var/log/* | sort -h | tail -10
```

**清理：**

```bash
# 日志轮转
sudo logrotate -f /etc/logrotate.d/wg-relay

# 清空日志（保留文件）
sudo truncate -s 0 /var/log/wg-relay.log
sudo truncate -s 0 /var/log/wg-relay-web.log
sudo truncate -s 0 /var/log/nginx/wg-relay*.log

# 清理旧备份
sudo find /etc/wg-relay.v5-backup-* -mtime +30 -exec rm -rf {} +
sudo find /var/backups/wg-relay -name '*.tar.gz' -mtime +30 -delete
```

---

## 附录 A：常用命令速查

```bash
# 状态
wg-relay system health
wg-relay rules list
wg-relay stats show

# 规则管理
wg-relay rules add -n "test" --listen-port 51620 --target-ip 10.0.0.1 --target-port 51620
wg-relay rules enable 1
wg-relay rules disable 1
wg-relay rules delete 1

# 重载
wg-relay system reload

# 服务
sudo systemctl {status,restart,stop,start} wg-relay-web
sudo systemctl {status,restart} nginx

# 日志
sudo journalctl -u wg-relay-web -f
sudo tail -f /var/log/wg-relay.log | jq

# iptables
sudo iptables -t nat -L WG_RELAY_NAT -n -v
sudo iptables -L WG_RELAY -n -v

# 备份
sudo tar -czf ~/wg-relay-$(date +%F).tar.gz /etc/wg-relay /etc/ssl/wg-relay
```

## 附录 B：文件位置

| 路径 | 说明 |
|------|------|
| `/opt/wg-relay/` | Python 包 + venv |
| `/etc/wg-relay/rules.json` | 规则 |
| `/etc/wg-relay/.credentials` | Web 凭据 |
| `/etc/wg-relay/config.json` | 配置 |
| `/etc/wg-relay/.secret_key` | Flask session key |
| `/etc/ssl/wg-relay/` | TLS 证书 |
| `/etc/nginx/conf.d/wg-relay.conf` | Nginx 配置 |
| `/var/log/wg-relay.log` | 应用日志 |
| `/var/log/wg-relay-audit.log` | 审计日志 |
| `/etc/systemd/system/wg-relay-web.service` | systemd 单元 |
| `/usr/local/bin/wg-relay` | CLI 软链（指向 venv） |

## 附录 C：日志格式

**应用日志**（JSON Lines）：

```json
{"ts":"2026-01-01T12:00:00Z","level":"INFO","logger":"wgrelay","event":"rule.added","rule_id":3,"actor":"web"}
```

**审计日志**（JSON Lines）：

```json
{"ts":"2026-01-01T12:00:00Z","actor":"admin","action":"add","resource":"rule","resource_id":3,"result":"ok","extra":{}}
```

**用 jq 查询：**

```bash
# 最近 10 条错误
sudo tail -1000 /var/log/wg-relay.log | jq 'select(.level=="ERROR")' | tail -10

# 某规则的变更历史
sudo cat /var/log/wg-relay-audit.log | jq 'select(.resource_id==3)'

# 某用户的今日操作
sudo cat /var/log/wg-relay-audit.log | jq --arg u admin 'select(.actor==$u)'
```

---

**手册维护**：发现问题请更新此文档，并在 commit message 中标注 `docs(runbook):`。
