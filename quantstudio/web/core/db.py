"""只读 DuckDB 连接工厂与查询执行器（v1.7 §5.4）。

要点：
- 进程内**唯一**连接入口 `connect_main_db()`：`read_only=True` + 统一 config 注入
  （`enable_external_access=false`），不执行任何 `SET`、不使用 `lock_configuration`；
- 资源所有权：连接与查询由 owning worker 线程持有并在其 `finally` 关闭；
  请求线程只调用 `interrupt()`（线程安全），**永不 close**；
- 输出硬上限：一律外层包裹 `LIMIT 5001`，≤5000 行 `truncated=false`，5001 行截断；
- 语句三道闸：单语句 / 首 token ∈ {SELECT, WITH} / 关键字黑名单。
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

import duckdb

from .errors import CANCELLED_BEFORE_START, CONNECT_TIMEOUT, DB_BUSY, DB_NOT_FOUND
from .errors import KERNEL_ERR, QUERY_TIMEOUT, QUERY_TIMEOUT_UNCONFIRMED
from .errors import RETRY_LATER, SQL_REJECTED

_CFG = {"enable_external_access": "false"}
_INIT_LOCK = threading.Lock()

_ALLOWED_FIRST = ("SELECT", "WITH")
_BLACKLIST = (
    "PRAGMA", "SET", "ATTACH", "DETACH", "INSTALL", "LOAD", "COPY", "CREATE",
    "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "EXPORT", "IMPORT", "CALL",
    "VACUUM", "CHECKPOINT", "TRUNCATE",
)

ROW_LIMIT = 5000
DEFAULT_DEADLINE = 5.0
CONFIRM_WINDOW = 2.0


class WebDbError(RuntimeError):
    """携带 HTTP 状态与错误码的业务异常（不裸抛内核异常）。"""

    def __init__(self, code: str, status: int, message: str = "", detail=None):
        super().__init__(message or code)
        self.code = code
        self.status = status
        self.message = message or code
        self.detail = detail


def gate_sql(sql: str) -> str:
    """三道闸；返回去除末尾分号的单条语句。"""
    text = str(sql or "").strip()
    if not text:
        raise WebDbError(SQL_REJECTED, 400, "空查询")
    body = text[:-1].strip() if text.endswith(";") else text
    if ";" in body:
        raise WebDbError(SQL_REJECTED, 400, "只允许单条语句")
    m = re.match(r"[A-Za-z]+", body)
    if not m or m.group(0).upper() not in _ALLOWED_FIRST:
        raise WebDbError(SQL_REJECTED, 400, "只允许 SELECT / WITH 查询")
    upper = body.upper()
    for kw in _BLACKLIST:
        if re.search(rf"\b{kw}\b", upper):
            raise WebDbError(SQL_REJECTED, 400, f"禁止关键字 {kw}")
    return body


def wrap_sql(sql: str) -> str:
    """统一外层钳制；用户自带 LIMIT 亦被钳到 min(user, 5000)。"""
    return f"SELECT * FROM (\n{sql}\n) AS _q LIMIT {ROW_LIMIT + 1}"


def connect_main_db(path: str | Path):
    """进程内唯一 DuckDB 连接入口（只读 + 统一 config）。"""
    p = Path(path)
    if not p.exists():
        raise WebDbError(DB_NOT_FOUND, 404, "数据库不存在", {"path": str(p)})
    with _INIT_LOCK:
        try:
            return duckdb.connect(str(p), read_only=True, config=_CFG)
        except duckdb.IOException as exc:
            msg = str(exc)
            low = msg.lower()
            if "lock" in low or "already open" in low or "另一个程序" in msg or "正在使用" in msg:
                raise WebDbError(DB_BUSY, 409, "数据库正被占用（采集/写入中）",
                                 {"hint": "稍后重试"}) from exc
            raise WebDbError(KERNEL_ERR, 500, "数据库打开失败") from exc


def _map_engine_error(exc: BaseException) -> WebDbError:
    if isinstance(exc, WebDbError):
        return exc
    if isinstance(exc, duckdb.PermissionException):
        return WebDbError(SQL_REJECTED, 400, "外部文件访问被禁用（enable_external_access=false）")
    return WebDbError(KERNEL_ERR, 500, f"内核错误：{type(exc).__name__}")


class QueryExecutor:
    """请求绑定的执行器：并发上限 + 所有权模型 + 有界确认窗口。"""

    def __init__(self, db_path: str | Path, max_concurrency: int = 4,
                 deadline: float = DEFAULT_DEADLINE):
        self.db_path = Path(db_path)
        self.deadline = float(deadline)
        self._sem = threading.BoundedSemaphore(int(max_concurrency))

    def submit(self, sql: str, *, cancelled: threading.Event | None = None):
        gated = gate_sql(sql)
        if cancelled is not None and cancelled.is_set():
            raise WebDbError(CANCELLED_BEFORE_START, 409, "排队中被取消")
        if not self._sem.acquire(blocking=False):
            raise WebDbError(RETRY_LATER, 503, "并发已满，请稍后重试")

        state = {"conn": None, "done": threading.Event(), "result": None,
                 "error": None, "cancel": cancelled, "aborted": False}
        worker = threading.Thread(target=self._run, args=(gated, state), daemon=True)
        worker.start()

        if not state["done"].wait(self.deadline):
            state["aborted"] = True
            if state["cancel"] is not None:
                state["cancel"].set()
            conn = state["conn"]
            if conn is None:
                raise WebDbError(CONNECT_TIMEOUT, 504, "连接阶段超时（无查询负担）")
            try:
                conn.interrupt()
            except Exception:  # noqa: BLE001 - 终止已尽力，后续以退出确认判定
                pass
            if state["done"].wait(CONFIRM_WINDOW):
                raise WebDbError(QUERY_TIMEOUT, 504, "查询超时（终止已确认）")
            raise WebDbError(QUERY_TIMEOUT_UNCONFIRMED, 504,
                             "查询超时；连接已交由后台线程关闭，终止未确认")

        if state["error"] is not None:
            raise _map_engine_error(state["error"])
        return state["result"]

    def _run(self, gated: str, state: dict) -> None:
        conn = None
        try:
            conn = connect_main_db(self.db_path)
            state["conn"] = conn
            if state["aborted"] or (state["cancel"] is not None
                                    and state["cancel"].is_set()):
                return  # 迟到连接：不执行用户 SQL，直接由 finally 关闭
            started = time.monotonic()
            cur = conn.execute(wrap_sql(gated))
            columns = [d[0] for d in (cur.description or [])]
            rows = cur.fetchmany(ROW_LIMIT + 1)
            truncated = len(rows) == ROW_LIMIT + 1
            state["result"] = {
                "columns": columns,
                "rows": [list(r) for r in rows[:ROW_LIMIT]],
                "row_count": min(len(rows), ROW_LIMIT),
                "truncated": truncated,
                "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            }
        except BaseException as exc:  # noqa: BLE001 - 交由请求线程分类
            state["error"] = exc
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
            self._sem.release()
            state["done"].set()
