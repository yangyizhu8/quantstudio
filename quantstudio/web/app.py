"""FastAPI 应用工厂（M0 批次 0：骨架 + 信任边界 + 最小认证/ticket + 构建缺失引导页）。

不在此模块导入 duckdb / quality_audit —— 保证导入轻量，且隔离断言可在启动时先行失败。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse

from . import __version__
from .api import browser as browser_api
from .api import backtest as backtest_api
from .api import config_edit as config_edit_api
from .api import convert as convert_api
from .api import ptrade_convert as ptrade_convert_api
from .api import ptrade_deploy as ptrade_deploy_api
from .api import daemon as daemon_api
from .api import deploy as deploy_api
from .api import delivery as delivery_api
from .api import exports as exports_api
from .api import health as health_api
from .api import quality as quality_api
from .api import quarantine as quarantine_api
from .api import tasks as tasks_api
from .api import sync_diagnosis as sync_diagnosis_api
from .core import errors
from .core.config import Settings, _default_db_path, repo_root
from .core.config_write import ConfigStore
from .core.db import QueryExecutor
from .core.holder import HolderManager
from .core.jobs import JobManager
from .core.trust import RedactingFilter, TicketStore, TokenStore
from .core.logbus import LogBus, LogBusHandler, is_ticket_target
from .core.joblog import JobLogManager
from .services.daemon_svc import DaemonService
from .services.export_svc import ExportManager
from .services.quarantine_write_svc import QuarantineWriteService
from .services.backtest_svc import BacktestManager
from .services.qmt_svc import QmtManager
from .services.ptrade_convert_svc import PTradeConvertManager
from .services.delivery_svc import DeliveryManager
from .services.ptrade_deploy_svc import PTradeDeployManager
from .services.tasks_svc import TaskManager
from .api import logs as logs_api

logger = logging.getLogger("quantstudio.web")
access_logger = logging.getLogger("quantstudio.web.access")

PUBLIC_PATHS = frozenset({"/api/healthz"})
TICKET_ONLY_PATHS = frozenset({health_api.SSE_PATH})


def _is_ticket_only(path: str) -> bool:
    return path in TICKET_ONLY_PATHS or is_ticket_target(path)

BUILD_MISSING_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>QuantStudio Web · BUILD_MISSING</title>
<style>
body{margin:0;background:#0d1117;color:#e6edf3;font-family:-apple-system,"Segoe UI",sans-serif}
.wrap{max-width:760px;margin:12vh auto;padding:32px;background:#161b22;border:1px solid #30363d;border-radius:12px}
code{background:#1c2128;border:1px solid #30363d;border-radius:6px;padding:2px 6px;color:#e6edf3}
.eyebrow{color:#6e7681;letter-spacing:.18em;font-size:12px}
h1{font-size:22px;margin:8px 0 16px}
p{color:#8b949e;line-height:1.7}
</style></head><body><div class="wrap">
<div class="eyebrow">QUANTSTUDIO WEB</div>
<h1>前端构建产物缺失（BUILD_MISSING）</h1>
<p>后端已启动，但未找到 <code>webapp/dist/index.html</code>。</p>
<p>请在仓库根执行 <code>npm --prefix webapp install</code> 与 <code>npm --prefix webapp run build</code>，
然后刷新本页。后端 API（<code>/api/healthz</code> 等）不受影响。</p>
</div></body></html>"""


def _install_redaction(token: str) -> RedactingFilter:
    redactor = RedactingFilter([token])
    for target in (logging.getLogger("uvicorn.access"), logger, access_logger):
        if not any(isinstance(f, RedactingFilter) for f in target.filters):
            target.addFilter(redactor)
    return redactor


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings.from_env()
    # 绑定与隔离检查必须在创建 token（可能写盘/收权）之前完成
    cfg.assert_binding()
    cfg.assert_isolation()
    tokens = TokenStore(cfg.token_path)
    tickets = TicketStore(ttl=cfg.ticket_ttl, max_tickets=cfg.ticket_max)
    redactor = _install_redaction(tokens.token)
    executor = QueryExecutor(cfg.db_path or _default_db_path(),
                             max_concurrency=cfg.max_concurrency,
                             deadline=cfg.query_deadline)

    app = FastAPI(title="QuantStudio Web", version=__version__)
    app.state.settings = cfg
    app.state.tokens = tokens
    app.state.tickets = tickets
    app.state.redactor = redactor
    app.state.executor = executor
    app.state.jobs = JobManager(cfg.jobs_dir or (cfg.data_root / "web_agent_audit"),
                                timeout=cfg.audit_timeout)
    app.state.logbus = LogBus()
    app.state.joblogs = JobLogManager()
    log_handler = LogBusHandler(app.state.logbus)
    logging.getLogger("quantstudio.web").addHandler(log_handler)
    app.state.log_handler = log_handler

    # M1：holder / daemon / tasks / config（生产只读下写端点统一 403）
    data_root = Path(getattr(cfg, "data_root", Path(cfg.jobs_dir).parent))
    app.state.holder = HolderManager(data_root)
    app.state.daemon_service = DaemonService(data_root, app.state.holder)
    app.state.task_manager = TaskManager(
        data_root, persist_recovery=not bool(getattr(cfg, "production_readonly", False)))
    app.state.config_store = ConfigStore(repo_root() / "config" / "profiles" / "mcp_only")
    app.state.quarantine_write = QuarantineWriteService(
        getattr(cfg, "quarantine_path", None) or (data_root / "quarantine.db"), data_root)
    app.state.export_manager = ExportManager(
        data_root, getattr(cfg, "db_path", None) or _default_db_path())
    app.state.backtest_manager = BacktestManager(
        data_root, getattr(cfg, "db_path", None) or _default_db_path())
    app.state.qmt_manager = QmtManager(
        data_root, getattr(cfg, "db_path", None) or _default_db_path(),
        production_readonly=bool(getattr(cfg, "production_readonly", False)))
    app.state.ptrade_convert_manager = PTradeConvertManager(
        data_root, getattr(cfg, "db_path", None) or _default_db_path(),
        production_readonly=bool(getattr(cfg, "production_readonly", False)))
    app.state.ptrade_deploy_manager = PTradeDeployManager(
        data_root, production_readonly=bool(getattr(cfg, "production_readonly", False)))
    # P4 verify-only 操作面：作业写 jobs_dir 下的 delivery_verify/ 命名空间
    app.state.delivery_manager = DeliveryManager(
        cfg.jobs_dir or (data_root / "web_agent_audit"))

    @app.middleware("http")
    async def trust_boundary(request: Request, call_next):
        host_header = request.headers.get("host", "").strip().lower()
        if host_header not in cfg.allowed_hosts():
            return errors.json_error(errors.FORBIDDEN_HOST, 403,
                                     "Host 不在白名单（需含允许端口）")

        origin = request.headers.get("origin")
        if origin and origin not in cfg.allowed_origins():
            return errors.json_error(errors.FORBIDDEN_ORIGIN, 403,
                                     "Origin 不在允许列表")

        path = request.url.path
        if path.startswith("/api/") and path not in PUBLIC_PATHS:
            if _is_ticket_only(path):
                pass  # ticket 由端点自行校验（EventSource 无法带自定义头）
            else:
                presented = request.headers.get("x-web-token")
                if not tokens.verify(presented):
                    return errors.json_error(errors.UNAUTHORIZED, 401,
                                             "缺少或错误的 X-Web-Token")
                request.state.token_fp = tokens.fingerprint

        response = await call_next(request)
        access_logger.info(
            "web access method=%s path=%s fp=%s status=%s",
            request.method, path, getattr(request.state, "token_fp", "-"),
            response.status_code)
        return response

    app.include_router(health_api.router)
    app.include_router(browser_api.router)
    app.include_router(quality_api.router)
    app.include_router(quarantine_api.router)
    app.include_router(logs_api.router)
    app.include_router(daemon_api.router)
    app.include_router(tasks_api.router)
    app.include_router(sync_diagnosis_api.router)
    app.include_router(config_edit_api.router)
    app.include_router(exports_api.router)
    app.include_router(backtest_api.router)
    app.include_router(convert_api.router)
    app.include_router(ptrade_convert_api.router)
    app.include_router(ptrade_deploy_api.router)
    app.include_router(deploy_api.router)
    app.include_router(delivery_api.router)

    @app.on_event("shutdown")
    def _shutdown_jobs() -> None:
        app.state.jobs.shutdown()
        app.state.task_manager.shutdown()
        app.state.export_manager.shutdown()
        app.state.backtest_manager.shutdown()
        app.state.qmt_manager.shutdown()
        app.state.ptrade_convert_manager.shutdown()
        app.state.ptrade_deploy_manager.shutdown()
        app.state.joblogs.close_all()
        app.state.logbus.close()
        logging.getLogger("quantstudio.web").removeHandler(app.state.log_handler)

    @app.get("/{path:path}")
    async def spa(path: str):
        """静态资源与 SPA 回退；dist 缺失时返回引导页（BUILD_MISSING）。

        API 路径不会被这里吞掉：未注册的 ``/api/*`` 由下方 404 处理，且错误码
        明确为 ``NOT_FOUND`` —— 不得冒充认证或授权失败。
        """
        if path.startswith("api/"):
            return errors.json_error(errors.NOT_FOUND, 404, "API 路由不存在")
        dist = cfg.dist_dir
        candidate = (dist / path).resolve()
        if path and dist.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(candidate)
        index = dist / "index.html"
        if index.is_file():
            return FileResponse(index)
        return HTMLResponse(BUILD_MISSING_HTML, status_code=200,
                            headers={"X-QS-Build": errors.BUILD_MISSING})

    return app
