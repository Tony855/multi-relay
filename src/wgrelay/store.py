"""规则持久化：单文件 JSON，原子写。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Sequence

from wgrelay.errors import StoreError
from wgrelay.models import Rule

SCHEMA_VERSION = 1


class RuleStore:
    """
    单文件 JSON 存储。

    原子写策略：临时文件 → fsync → os.replace
    """

    def __init__(self, path: Path):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if not self._path.exists():
            self._write({"version": SCHEMA_VERSION, "rules": []})

    # ═══ 查询 ═══

    def all(self) -> list[Rule]:
        data = self._read()
        return [Rule.from_dict(r) for r in data.get("rules", [])]

    def get(self, rule_id: int) -> Rule | None:
        for r in self.all():
            if r.id == rule_id:
                return r
        return None

    def next_id(self) -> int:
        ids = [r["id"] for r in self._read().get("rules", [])]
        return max(ids, default=0) + 1

    # ═══ 变更 ═══

    def add(self, rule: Rule) -> None:
        data = self._read()
        data.setdefault("rules", []).append(rule.to_dict())
        self._write(data)

    def update(self, rule: Rule) -> None:
        data = self._read()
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
        self._write(data)

    def delete(self, rule_id: int) -> None:
        data = self._read()
        data["rules"] = [r for r in data.get("rules", []) if r["id"] != rule_id]
        self._write(data)

    # ═══ 内部 ═══

    def _read(self) -> dict:
        try:
            with self._path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {"version": SCHEMA_VERSION, "rules": []}
        except json.JSONDecodeError as e:
            raise StoreError(f"rules.json 损坏: {e}") from e

    def _write(self, data: dict) -> None:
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