"""M1 配置写：白名单 + schema 校验 + 备份 + 原子替换 + 失败恢复 + 脱敏。"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

CONFIG_FILENAMES = ("collector_tasks.json", "sources_config.json")
_SECRET_KEY = re.compile(
    r"(?i)(token|secret|password|passwd|api[_-]?key|access[_-]?key|private[_-]?key|credential)")


class ConfigWriteError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 400, detail=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.detail = detail


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("***" if _SECRET_KEY.search(str(k)) else redact(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def merge_redacted(new: Any, old: Any) -> Any:
    """把请求中的 ``***`` 还原为旧值（避免脱敏回显被回写）。"""
    if isinstance(new, dict) and isinstance(old, dict):
        return {k: merge_redacted(v, old.get(k)) for k, v in new.items()}
    if isinstance(new, list) and isinstance(old, list):
        return [merge_redacted(v, old[i] if i < len(old) else None)
                for i, v in enumerate(new)]
    if new == "***":
        return old
    return new


def validate_config(name: str, data: Any) -> None:
    if not isinstance(data, dict):
        raise ConfigWriteError("CONFIG_INVALID", "配置必须是 JSON 对象")
    if name == "collector_tasks.json":
        tasks = data.get("tasks")
        if not isinstance(tasks, list) or not tasks:
            raise ConfigWriteError("CONFIG_INVALID", "collector_tasks.tasks 必须是非空列表")
        seen = set()
        for i, task in enumerate(tasks):
            if not isinstance(task, dict):
                raise ConfigWriteError("CONFIG_INVALID", f"tasks[{i}] 必须是对象")
            for field in ("name", "source", "table", "freq"):
                if not isinstance(task.get(field), str) or not task.get(field):
                    raise ConfigWriteError("CONFIG_INVALID",
                                           f"tasks[{i}].{field} 必须是非空字符串")
            if task.get("name") in seen:
                raise ConfigWriteError("CONFIG_INVALID", f"任务名重复：{task.get('name')}")
            seen.add(task.get("name"))
            if not isinstance(task.get("enabled"), bool):
                raise ConfigWriteError("CONFIG_INVALID",
                                       f"tasks[{i}].enabled 必须是布尔值")
    elif name == "sources_config.json":
        sources = data.get("sources")
        if not isinstance(sources, dict) or not sources:
            raise ConfigWriteError("CONFIG_INVALID", "sources_config.sources 必须是非空对象")
        for key, src in sources.items():
            if not isinstance(src, dict):
                raise ConfigWriteError("CONFIG_INVALID", f"sources.{key} 必须是对象")
            if not isinstance(src.get("name"), str) or not src.get("name"):
                raise ConfigWriteError("CONFIG_INVALID", f"sources.{key}.name 必须是非空字符串")
            if not isinstance(src.get("enabled"), bool):
                raise ConfigWriteError("CONFIG_INVALID", f"sources.{key}.enabled 必须是布尔值")
    else:
        raise ConfigWriteError("VALIDATION", f"不允许写入配置：{name}", status=400)


class ConfigStore:
    def __init__(self, config_dir: Path | str):
        self.config_dir = Path(config_dir)

    def path_for(self, name: str) -> Path:
        if name not in CONFIG_FILENAMES:
            raise ConfigWriteError("VALIDATION", f"配置不在白名单：{name}", status=400)
        return self.config_dir / name

    def load(self, name: str) -> dict:
        path = self.path_for(name)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ConfigWriteError("NOT_FOUND", f"配置不存在：{name}", status=404) from exc
        except json.JSONDecodeError as exc:
            raise ConfigWriteError("CONFIG_INVALID", f"配置不是合法 JSON：{name}") from exc
        validate_config(name, data)
        return data

    def load_redacted(self, name: str) -> dict:
        return redact(self.load(name))

    def _backup(self, path: Path) -> Path | None:
        if not path.exists():
            return None
        backup = path.with_name(f"{path.name}.bak_web_{time.strftime('%Y%m%d_%H%M%S')}")
        backup.write_bytes(path.read_bytes())
        return backup

    def save(self, name: str, new_data: Any, *, actor: str = "web") -> dict:
        path = self.path_for(name)
        old_data = self.load(name)
        merged = merge_redacted(new_data, old_data)
        validate_config(name, merged)
        backup = self._backup(path)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
            # 回读校验（原子替换前）
            validate_config(name, json.loads(tmp.read_text(encoding="utf-8")))
            os.replace(tmp, path)
        except Exception as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            if backup is not None and backup.exists():
                os.replace(backup, path)
            if isinstance(exc, ConfigWriteError):
                raise
            raise ConfigWriteError("CONFIG_WRITE_FAILED",
                                   f"配置写入失败并已恢复：{type(exc).__name__}") from exc
        return {"saved": name, "actor": actor,
                "backup": backup.name if backup else None}

    def rollback(self, name: str, *, actor: str = "web") -> dict:
        path = self.path_for(name)
        backups = sorted(path.parent.glob(f"{path.name}.bak_web_*"),
                         key=lambda p: p.stat().st_mtime, reverse=True)
        if not backups:
            raise ConfigWriteError("NOT_FOUND", f"没有可恢复的备份：{name}", status=404)
        data = json.loads(backups[0].read_text(encoding="utf-8"))
        validate_config(name, data)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.restore.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        os.replace(tmp, path)
        return {"restored": name, "from": backups[0].name, "actor": actor}
