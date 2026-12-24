"""P0 统一 job 状态、报告状态与错误码映射。

约束（用户 2026-11-20 裁定）：
- PARTIAL 是报告状态，不是 job 失败；
- 既有 CLI “非 PASS 退出 1” 先文档化，不改变脚本契约；
- Web HTTP、CLI exit、GUI 状态共用本映射表。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class JobState(str, Enum):
    RUNNING = "running"
    DONE = "done"
    ERR = "err"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    UNCONFIRMED = "unconfirmed"
    RECOVERY_PENDING = "recovery_pending"


class ReportStatus(str, Enum):
    PASS = "PASS"
    PARTIAL = "PARTIAL"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"


JOB_STATES = frozenset(x.value for x in JobState)
TERMINAL_JOB_STATES = frozenset({"done", "err", "cancelled", "timeout"})
ACTIVE_JOB_STATES = frozenset({"running", "unconfirmed", "recovery_pending"})
REPORT_STATES = frozenset(x.value for x in ReportStatus)

#: code -> (HTTP, CLI exit, GUI label)
ERROR_MAP: dict[str, tuple[int, int, str]] = {
    "VALIDATION": (422, 2, "参数错误"),
    "NOT_FOUND": (404, 2, "未找到"),
    "CONFLICT": (409, 3, "冲突"),
    "FORBIDDEN": (403, 3, "无权限"),
    "PRODUCTION_READONLY": (403, 3, "生产只读"),
    "X_CONFIRM_REQUIRED": (403, 2, "缺少确认头"),
    "L2_REQUIRED": (422, 2, "缺少 L2 确认"),
    "LEGACY_ACK_REQUIRED": (422, 2, "缺少 legacy 确认"),
    "LOCK_HELD": (409, 3, "锁被持有"),
    "LOCK_TIMEOUT": (409, 3, "锁等待超时"),
    "LOCK_ORDER_VIOLATION": (409, 8, "锁顺序违规"),
    "LOCK_RELEASE_ORDER_VIOLATION": (409, 8, "锁释放顺序违规"),
    "LOCK_NOT_HELD": (409, 8, "未持有锁"),
    "DAEMON_RUNNING": (409, 3, "采集运行中"),
    "PRODUCT_STALE": (409, 3, "产物已变化"),
    "PRODUCT_NOT_FOUND": (404, 3, "产物不存在"),
    "DEPLOY_TARGET_NOT_CONFIGURED": (409, 3, "部署目标未配置"),
    "DEPLOY_TARGET_FORBIDDEN": (403, 3, "部署目标越界"),
    "DEPLOY_TARGET_AMBIGUOUS": (409, 3, "部署目标不唯一"),
    "PATH_OUTSIDE_ALLOWED": (403, 3, "路径越界"),
    "PATH_SYMLINK_ESCAPE": (403, 3, "符号链接逃逸"),
    "PATH_SUFFIX": (422, 2, "文件后缀非法"),
    "PATH_NOT_FOUND": (404, 2, "路径不存在"),
    "PATH_ARBITRARY_TARGET": (403, 3, "任意目标拒绝"),
    "IMPORT_STALE": (409, 3, "导入产物不新鲜"),
    "IMPORT_JOURNAL_PRESENT": (409, 7, "存在导入 journal"),
    "HANDOFF_DEGRADED_BLOCKED": (409, 3, "降级仅可知悉"),
    "ARTIFACT_INTEGRITY_FAILED": (409, 9, "产物完整性失败"),
    "ROLLBACK_FAILED": (500, 10, "回退失败"),
    "TIMEOUT": (408, 8, "超时"),
    "UNCONFIRMED": (409, 8, "终止未确认"),
    "RECOVERY_PENDING": (409, 8, "恢复待确认"),
    "KERNEL_ERROR": (500, 8, "内核错误"),
    "MANIFEST_INVALID": (500, 8, "manifest 非法"),
    "INVALID_JOB": (500, 8, "job 文档非法"),
}


def http_status(code: str) -> int:
    return ERROR_MAP.get(str(code), ERROR_MAP["KERNEL_ERROR"])[0]


def cli_exit(code: str) -> int:
    return ERROR_MAP.get(str(code), ERROR_MAP["KERNEL_ERROR"])[1]


def gui_label(code: str) -> str:
    return ERROR_MAP.get(str(code), ERROR_MAP["KERNEL_ERROR"])[2]


def cli_exit_for_report(status: str | ReportStatus | None) -> int:
    """既有契约：仅 PASS 退出 0；PARTIAL/BLOCKED/FAILED 均 1（先文档化，不改脚本）。"""
    value = status.value if isinstance(status, ReportStatus) else status
    return 0 if value == ReportStatus.PASS.value else 1


def normalize_report_status(value: str | None) -> str | None:
    if value is None:
        return None
    value = str(value).upper()
    if value not in REPORT_STATES:
        raise ValueError(f"未知报告状态：{value!r}")
    return value


def job_terminal(state: str) -> bool:
    return state in TERMINAL_JOB_STATES


def job_active(state: str) -> bool:
    return state in ACTIVE_JOB_STATES


def job_done_safe(state: str, report_status: str | None) -> bool:
    """job done 允许 PARTIAL；不允许 BLOCKED/FAILED。"""
    return state == JobState.DONE.value and report_status in (None, ReportStatus.PASS.value,
                                                              ReportStatus.PARTIAL.value)


def error_doc(code: str, message: str | None = None, *, detail: Any = None) -> dict:
    return {"code": str(code),
            "message": message or gui_label(code),
            "detail": detail}


@dataclass
class JobResult:
    job_id: str
    kind: str
    state: str = JobState.RUNNING.value
    report_status: str | None = None
    error: dict | None = None
    params: dict = field(default_factory=dict)
    source: dict = field(default_factory=dict)
    target: dict = field(default_factory=dict)
    backup: dict | None = None
    archive: dict | None = None
    artifacts: list[dict] = field(default_factory=list)
    report: dict | None = None
    created_at: str | None = None
    finished_at: str | None = None

    def __post_init__(self):
        if self.state not in JOB_STATES:
            raise ValueError(f"未知 job 状态：{self.state!r}")
        if self.report_status is not None:
            self.report_status = normalize_report_status(self.report_status)
        if self.state == JobState.DONE.value and self.report_status in (
                ReportStatus.BLOCKED.value, ReportStatus.FAILED.value):
            raise ValueError("done 不得携带 BLOCKED/FAILED")
        if self.state in (JobState.ERR.value, JobState.UNCONFIRMED.value,
                          JobState.RECOVERY_PENDING.value) and not self.error:
            raise ValueError(f"{self.state} 必须有 error")

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id, "kind": self.kind, "state": self.state,
            "report_status": self.report_status, "error": self.error,
            "params": self.params, "source": self.source, "target": self.target,
            "backup": self.backup, "archive": self.archive,
            "artifacts": self.artifacts, "report": self.report,
            "created_at": self.created_at, "finished_at": self.finished_at,
        }

    def cli_exit(self) -> int:
        if self.state == JobState.DONE.value:
            return cli_exit_for_report(self.report_status)
        return cli_exit(self.error.get("code") if self.error else "KERNEL_ERROR")

    def http_status(self) -> int:
        if self.state == JobState.DONE.value:
            return 200
        return http_status(self.error.get("code") if self.error else "KERNEL_ERROR")


def from_run_card(job_id: str, kind: str, run_card: dict, *,
                  source: dict | None = None) -> JobResult:
    """转换 run_card → job；PARTIAL 映射 done + PARTIAL，BLOCKED/FAILED 映射 err。"""
    status = normalize_report_status(run_card.get("status"))
    if status in (ReportStatus.PASS.value, ReportStatus.PARTIAL.value):
        return JobResult(job_id=job_id, kind=kind, state=JobState.DONE.value,
                         report_status=status, source=source or {},
                         report={"run_card": run_card})
    return JobResult(job_id=job_id, kind=kind, state=JobState.ERR.value,
                     report_status=status, source=source or {},
                     error=error_doc("KERNEL_ERROR", f"转换未通过：{status}"),
                     report={"run_card": run_card})
