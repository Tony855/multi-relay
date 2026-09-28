"""异常树。所有业务异常继承 DomainError。"""


class DomainError(Exception):
    """领域异常基类。"""

    def __init__(self, message: str = ""):
        self.message = message
        super().__init__(message)


class InvalidRuleName(DomainError):
    def __init__(self, name: str):
        super().__init__(f"规则名称无效: {name!r}")


class InvalidProtocol(DomainError):
    def __init__(self, proto: str):
        super().__init__(f"协议无效: {proto!r}（必须是 tcp 或 udp）")


class InvalidPort(DomainError):
    def __init__(self, port):
        super().__init__(f"端口无效: {port!r}（必须在 1-65535）")


class InvalidIpAddress(DomainError):
    def __init__(self, ip: str):
        super().__init__(f"IP 地址无效: {ip!r}")


class InvalidListenAddress(DomainError):
    def __init__(self, addr: str):
        super().__init__(f"监听地址无效: {addr!r}")


class PortConflict(DomainError):
    def __init__(self, port, owner_id: int):
        super().__init__(f"端口 {port} 已被规则 #{owner_id} 占用")


class RuleNotFound(DomainError):
    def __init__(self, rule_id: int):
        super().__init__(f"规则不存在: #{rule_id}")


class IptablesError(DomainError):
    def __init__(self, message: str):
        super().__init__(f"iptables 操作失败: {message}")


class StoreError(DomainError):
    def __init__(self, message: str):
        super().__init__(f"存储操作失败: {message}")


class AuthenticationError(DomainError):
    def __init__(self):
        super().__init__("用户名或密码错误")