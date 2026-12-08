"""M1 第二批：隔离区受控 status 写入（备份 + 单事务 + 审计 + 回滚）。"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import List

from quantstudio.pipeline.quarantine import Quarantine, QuarantineStatusError

BACKUP_PREFIX = "status_backup_"


class QuarantineWriteError(RuntimeError):
    def __init__(self, code: str, message: str, *, status: int = 409, detail=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.detail = detail


class QuarantineWriteService:
    def __init__(self, quarantine_path: Path | str, data_root: Path | str):
        self.quarantine_path = Path(quarantine_path)
        self.backup_dir = Path(data_root) / "web_agent_quarantine"
        self.audit_path = self.backup_dir / "status_audit.jsonl"

    def _ensure_dir(self) -> None:
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    def _audit(self, payload: dict) -> None:
        self._ensure_dir()
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self.audit_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())

    def set_status(self, ids: List[int], status: str, *, actor: str = "web") -> dict:
        q = Quarantine(self.quarantine_path)
        rows = q.rows_for_status(ids)
        self._ensure_dir()
        # 同一 UTC 秒内多次写入也必须唯一：UTC 秒 + 纳秒 + 随机后缀
        while True:
            ts = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
            suffix = f"{time.time_ns() % 1_000_000_000:09d}_{uuid.uuid4().hex[:6]}"
            backup_name = f"{BACKUP_PREFIX}{ts}_{suffix}.json"
            backup_path = self.backup_dir / backup_name
            if not backup_path.exists():
                break
        doc = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "actor": actor, "target_status": status, "rows": rows}
        tmp = backup_path.with_name(f".{backup_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, backup_path)
        try:
            # 老师第 32 轮（Q2.2）：把已保存的前像传给内核，内核在**事务内重读比对**；
            # 若期间有其他写入 ⇒ PREIMAGE_MISMATCH 409，备份与失败审计保留。
            result = q.set_status(ids, status, expect_preimage=rows)
        except QuarantineStatusError:
            # 失败也留审计；备份保留供排查
            self._audit({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "actor": actor,
                         "action": "set_status_failed", "ids": ids,
                         "status": status, "backup": backup_name})
            raise
        self._audit({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "actor": actor,
                     "action": "set_status", "ids": ids, "status": status,
                     "backup": backup_name})
        return {**result, "backup": backup_name}

    def rollback(self, backup_name: str, *, actor: str = "web") -> dict:
        name = str(backup_name or "")
        if not name.startswith(BACKUP_PREFIX) or not name.endswith(".json"):
            raise QuarantineWriteError("QUARANTINE_BACKUP_INVALID",
                                       "备份文件名不合法", status=400)
        if Path(name).name != name or ".." in Path(name).parts:
            raise QuarantineWriteError("QUARANTINE_BACKUP_INVALID",
                                       "备份路径不合法", status=400)
        path = self.backup_dir / name
        if not path.is_file():
            raise QuarantineWriteError("NOT_FOUND", "备份不存在", status=404)
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            rows = doc.get("rows")
            if not isinstance(rows, list):
                raise ValueError("rows")
            for rec in rows:
                int(rec["quarantine_id"])
                if str(rec.get("status")) not in ("pending_repair", "fixed",
                                                  "replayed", "archived"):
                    raise ValueError("status")
        except Exception as exc:  # noqa: BLE001
            raise QuarantineWriteError("QUARANTINE_BACKUP_INVALID",
                                       f"备份文件不可用：{type(exc).__name__}") from exc
        q = Quarantine(self.quarantine_path)
        try:
            count = q.restore_status(rows)
        except QuarantineStatusError as exc:
            # 老师第 32 轮（Q2.3）：坏记录/缺失行整批拒绝 ⇒
            # 映射成既有结构化响应（QuarantineWriteError），库中数据无变化。
            code = getattr(exc, "code", "QUARANTINE_BACKUP_INVALID")
            self._audit({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "actor": actor,
                         "action": "rollback_failed", "backup": name,
                         "code": code, "message": str(exc)})
            raise QuarantineWriteError(
                code if code == "NOT_FOUND" else "QUARANTINE_BACKUP_INVALID",
                f"备份无法回滚：{exc}",
                status=getattr(exc, "http_status", 409)) from exc
        self._audit({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "actor": actor,
                     "action": "rollback", "backup": name, "restored": count})
        return {"restored": count, "backup": name}
