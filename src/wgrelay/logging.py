"""结构化日志 + 审计日志。"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for k, v in record.__dict__.items():
            if k in ("name", "msg", "args", "levelname", "levelno",
                     "pathname", "filename", "module", "exc_info",
                     "exc_text", "stack_info", "lineno", "funcName",
                     "created", "msecs", "relativeCreated", "thread",
                     "threadName", "processName", "process", "message",
                     "taskName"):
                continue
            try:
                json.dumps(v)
                payload[k] = v
            except (TypeError, ValueError):
                payload[k] = str(v)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class Logger:
    """结构化日志。输出到文件 + stderr（开发时）。"""

    def __init__(self, log_file: Path, to_stderr: bool = True):
        self._logger = logging.getLogger("wgrelay")
        self._logger.setLevel(logging.INFO)
        self._logger.handlers.clear()
        self._logger.propagate = False

        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setFormatter(_JsonFormatter())
        self._logger.addHandler(fh)

        if to_stderr and sys.stderr.isatty():
            sh = logging.StreamHandler(sys.stderr)
            sh.setFormatter(_JsonFormatter())
            self._logger.addHandler(sh)

    def info(self, event: str, **extra) -> None:
        self._logger.info(event, extra=extra)

    def warn(self, event: str, **extra) -> None:
        self._logger.warning(event, extra=extra)

    def error(self, event: str, **extra) -> None:
        self._logger.error(event, extra=extra)


class AuditLog:
    """
    审计日志：所有状态变更必须记录。

    格式：JSON Lines，每行一条。
    """

    def __init__(self, path: Path):
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        actor: str,
        action: str,
        resource: str,
        resource_id: int | None = None,
        result: str = "ok",
        **extra,
    ) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "actor": actor,
            "action": action,
            "resource": resource,
            "resource_id": resource_id,
            "result": result,
            "extra": extra,
        }
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")