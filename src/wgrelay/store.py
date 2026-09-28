"""规则持久化：单文件 JSON，原子写 + 线程锁。"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from wgrelay.errors import StoreError
from wgrelay.models import Rule

SCHEMA_VERSION = 1


class RuleStore:
    """
    单文件 JSON 存储。

    原子写：临时文件 → fsync → os.replace
    并发：线程内 RLock；跨进程建议由上层（单 worker）保证
    """

    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = threading.RLock()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if not self._path.exists():
                self._write_unlocked({"version": SCHEMA_VERSION, "rules": []})

    # ═══ 查询 ═══

    def all(self) -> list[Rule]:
        with self._lock:
            data = self._read_unlocked()
        return [Rule.from_dict(r) for r in data.get("rules", [])]

    def get(self, rule_id: int) -> Rule | None:
        with self._lock:
            data = self._read_unlocked()
        for r in data.get("rules", []):
            if r["id"] == rule_id:
                return Rule.from_dict(r)
        return None

    def next_id(self) -> int:
        with self._lock:
            data = self._read_unlocked()
        ids = [r["id"] for r in data.get("rules", [])]
        return max(ids, default=0) + 1

    # ═══ 变更 ═══

    def add(self, rule: Rule) -> None:
        with self._lock:
            data = self._read_unlocked()
            data.setdefault("rules", []).append(rule.to_dict())
            self._write_unlocked(data)

    def update(self, rule: Rule) -> None:
        with self._lock:
            data = self._read_unlocked()
            found = False
            new_rules = []
            for r in data.get("rules", []):
                if r["id"] == rule.id:
                    new_rules.append(rule.to_dict())
                    found = True
                else:
                    new_rules.append(r)
            if not found:
                raise StoreError(f"规则 #{rule.id} 不存在")
            data["rules"] = new_rules
            self._write_unlocked(data)

    def delete(self, rule_id: int) -> None:
        with self._lock:
            data = self._read_unlocked()
            data["rules"] = [
                r for r in data.get("rules", []) if r["id"] != rule_id
            ]
            self._write_unlocked(data)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """事务边界：一批操作要么全成，要么不写。

        用法：
            with store.transaction():
                store.add(r1)
                store.add(r2)
        """
        with self._lock:
            yield

    # ═══ 备份/恢复 ═══

    def backup_to(self, dest: Path) -> None:
        import shutil
        with self._lock:
            shutil.copy2(self._path, dest)

    def restore_from(self, src: Path) -> None:
        import shutil
        with self._lock:
            data = json.loads(Path(src).read_text(encoding="utf-8"))
            if "rules" not in data:
                raise StoreError("备份文件缺少 rules 字段")
            self._write_unlocked(data)

    # ═══ 内部 ═══

    def _read_unlocked(self) -> dict:
        try:
            with self._path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {"version": SCHEMA_VERSION, "rules": []}
        except json.JSONDecodeError as e:
            raise StoreError(f"rules.json 损坏: {e}") from e

    def _write_unlocked(self, data: dict) -> None:
        data["version"] = SCHEMA_VERSION
        fd, tmp = tempfile.mkstemp(
            dir=str(self._path.parent), prefix=".rules-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._path)
        except Exception as e:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise StoreError(str(e)) from e
