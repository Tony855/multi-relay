# WireGuard 流量转发中继 v6.0

单机 iptables 转发规则管理 + Web 界面 + CLI。

## 架构

```
install.sh (Bash) → 部署 → wgrelay (Python 包) → 被 CLI 和 Web 共享
```

- **Domain** (`models.py`)：Rule 实体 + 值对象 + 校验，纯逻辑
- **Use Cases** (`use_cases.py`)：9 个用例，事务边界
- **Infrastructure** (`store.py` / `iptables.py` / `stats.py` / `system.py`)：IO 适配
- **Presentation** (`cli.py` / `web/`)：CLI + HTTP

## 安装

```bash
sudo ./install.sh install --master-ip 1.2.3.4
```

带 SSL：

```bash
sudo ./install.sh install \
    --master-ip 1.2.3.4 \
    --domain relay.example.com \
    --email admin@example.com
```

## CLI

```bash
wg-relay rules list
wg-relay rules add -n "test" --listen-port 51620 \
    --target-ip 10.0.0.1 --target-port 51620
wg-relay rules enable 1
wg-relay rules disable 1
wg-relay rules delete 1
wg-relay stats show
wg-relay system reload
wg-relay system health
```

## 开发

```bash
make dev      # 创建 venv + 安装依赖
make test     # 跑测试
make lint     # 静态检查
```

## 卸载

```bash
sudo ./install.sh uninstall
```