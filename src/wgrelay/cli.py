"""typer CLI 入口。"""

from __future__ import annotations

import json as json_mod
from pathlib import Path

import typer

from wgrelay.config import load_settings
from wgrelay.container import Container
from wgrelay.errors import DomainError
from wgrelay.stats import format_bits, format_bytes
from wgrelay.use_cases import AddRuleCmd, UpdateRuleCmd

app = typer.Typer(help="WireGuard 中继管理", no_args_is_help=True)
rules_app = typer.Typer(help="规则管理")
stats_app = typer.Typer(help="流量统计")
system_app = typer.Typer(help="系统操作")

app.add_typer(rules_app, name="rules")
app.add_typer(stats_app, name="stats")
app.add_typer(system_app, name="system")


def _container() -> Container:
    return Container.build(load_settings())


def _fail(e: Exception) -> None:
    typer.echo(f"错误: {e}", err=True)
    raise typer.Exit(1)


# ═══════════════════════════════════════════════════════════
# rules
# ═══════════════════════════════════════════════════════════


@rules_app.command("list")
def rules_list(json: bool = typer.Option(False, "--json", help="JSON 输出")):
    """列出所有规则。"""
    c = _container()
    rules = c.list_rules().execute()
    if json:
        typer.echo(json_mod.dumps([r.to_dict() for r in rules],
                                  indent=2, ensure_ascii=False))
        return
    if not rules:
        typer.echo("(无规则)")
        return
    typer.echo(f"{'ID':>4}  {'名称':<20} {'监听':<24} {'目标':<24} {'协议':<4} 状态")
    for r in rules:
        listen = f"{r.listen.raw}:{r.listen_port}"
        target = f"{r.target_ip}:{r.target_port}"
        status = "启用" if r.enabled else "禁用"
        typer.echo(f"{r.id:>4}  {r.name:<20} {listen:<24} {target:<24} "
                   f"{r.protocol.value:<4} {status}")


@rules_app.command("add")
def rules_add(
    name: str = typer.Option(..., "--name", "-n"),
    listen_port: int = typer.Option(..., "--listen-port"),
    target_ip: str = typer.Option(..., "--target-ip"),
    target_port: int = typer.Option(..., "--target-port"),
    protocol: str = typer.Option("udp", "--protocol", "-p"),
    listen_ip: str = typer.Option("0.0.0.0/0", "--listen-ip"),
    description: str = typer.Option("", "--description", "-d"),
    disabled: bool = typer.Option(False, "--disabled"),
):
    """添加规则。"""
    c = _container()
    try:
        rid = c.add_rule().execute(AddRuleCmd(
            name=name, protocol=protocol, listen_ip=listen_ip,
            listen_port=listen_port, target_ip=target_ip,
            target_port=target_port, enabled=not disabled,
            description=description,
        ), actor="cli")
        typer.echo(f"规则已添加: #{rid}")
    except DomainError as e:
        _fail(e)


@rules_app.command("update")
def rules_update(
    rule_id: int = typer.Argument(...),
    name: str | None = typer.Option(None, "--name"),
    protocol: str | None = typer.Option(None, "--protocol"),
    listen_ip: str | None = typer.Option(None, "--listen-ip"),
    listen_port: int | None = typer.Option(None, "--listen-port"),
    target_ip: str | None = typer.Option(None, "--target-ip"),
    target_port: int | None = typer.Option(None, "--target-port"),
    description: str | None = typer.Option(None, "--description"),
):
    """更新规则。"""
    c = _container()
    try:
        c.update_rule().execute(UpdateRuleCmd(
            rule_id=rule_id, name=name, protocol=protocol,
            listen_ip=listen_ip, listen_port=listen_port,
            target_ip=target_ip, target_port=target_port,
            description=description,
        ), actor="cli")
        typer.echo(f"规则 #{rule_id} 已更新")
    except DomainError as e:
        _fail(e)


@rules_app.command("delete")
def rules_delete(rule_id: int = typer.Argument(...)):
    """删除规则。"""
    c = _container()
    try:
        c.delete_rule().execute(rule_id, actor="cli")
        typer.echo(f"规则 #{rule_id} 已删除")
    except DomainError as e:
        _fail(e)


@rules_app.command("enable")
def rules_enable(rule_id: int = typer.Argument(...)):
    """启用规则。"""
    c = _container()
    try:
        c.toggle_rule().execute(rule_id, True, actor="cli")
        typer.echo(f"规则 #{rule_id} 已启用")
    except DomainError as e:
        _fail(e)


@rules_app.command("disable")
def rules_disable(rule_id: int = typer.Argument(...)):
    """禁用规则。"""
    c = _container()
    try:
        c.toggle_rule().execute(rule_id, False, actor="cli")
        typer.echo(f"规则 #{rule_id} 已禁用")
    except DomainError as e:
        _fail(e)


# ═══════════════════════════════════════════════════════════
# stats
# ═══════════════════════════════════════════════════════════


@stats_app.command("show")
def stats_show(rule_id: int | None = typer.Option(None, "--rule-id")):
    """查看流量统计。"""
    c = _container()
    c.collector.start()
    try:
        import time
        time.sleep(1.2)  # 等第一次采集
        stats = c.get_stats().execute(rule_id)
        if rule_id is not None:
            if not stats:
                typer.echo(f"规则 #{rule_id} 无统计")
                return
            typer.echo(f"规则 #{rule_id}:")
            typer.echo(f"  当前速率: {format_bits(stats.current_bps)}")
            typer.echo(f"  累计流量: {format_bytes(stats.bytes)}")
            typer.echo(f"  累计包数: {stats.packets}")
        else:
            for rid, s in stats.items():
                typer.echo(f"#{rid}  {format_bits(s.current_bps):>12}  "
                           f"{format_bytes(s.bytes):>10}")
    finally:
        c.collector.stop()


# ═══════════════════════════════════════════════════════════
# system
# ═══════════════════════════════════════════════════════════


@system_app.command("reload")
def system_reload():
    """重新加载所有 iptables 规则。"""
    c = _container()
    try:
        c.reload_rules().execute(actor="cli")
        typer.echo("规则已重新加载")
    except DomainError as e:
        _fail(e)


@system_app.command("health")
def system_health(json: bool = typer.Option(False, "--json")):
    """健康检查。"""
    c = _container()
    h = c.health_check().execute()
    if json:
        typer.echo(json_mod.dumps(h, indent=2))
    else:
        for k, v in h.items():
            typer.echo(f"  {k}: {v}")


@system_app.command("web")
def system_web(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8080, "--port"),
    debug: bool = typer.Option(False, "--debug"),
):
    """启动 Web 服务（开发用）。"""
    from wgrelay.web import create_app
    settings = load_settings()
    settings.web_host = host
    settings.web_port = port
    app_ = create_app(settings)
    app_.run(host=host, port=port, debug=debug, threaded=True)


if __name__ == "__main__":
    app()