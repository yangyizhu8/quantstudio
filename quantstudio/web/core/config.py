"""Web 运行时配置与**隔离前置断言**（批次 0）。

隔离唯一口径（用户 2026-11-17 授权，变量名与 ``quantstudio/_paths.py`` 一致）：
- 唯一变量 ``QUANTSTUDIO_DATA_ROOT``；
- 必须在**模块导入前**与**子进程启动前**设置；
- 运行前解析数据根与全部资源路径，断言均位于本轮临时目录之下；
  **任一越界立即停步**，禁止尝试生产路径；
- 隔离运行必须核对 **Web 与项目内核解析到同一个根**（不是同名的两套路径）。
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

# 仅允许本机回环（v1.7 §3.2 / §5.6）
ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost"})
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8300
DEV_PORTS = frozenset({5173})
TOKEN_FILENAME = "web_session.token"
# 必须与 quantstudio/_paths.py 完全一致（曾因拼写不一致导致 Web 与内核解析到不同根）
DATA_ROOT_ENV = "QUANTSTUDIO_DATA_ROOT"
EXPECT_ROOT_ENV = "QS_WEB_EXPECT_ROOT"


class IsolationError(RuntimeError):
    """隔离无法确认或路径越界——必须停步，不得回退到生产路径。"""


def repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _default_db_path() -> Path:
    from quantstudio import _paths

    return Path(_paths.db_path())


def _default_quarantine_path() -> Path:
    from quantstudio import _paths

    return Path(_paths.quarantine_db_path())


def kernel_data_root() -> Path:
    """项目内核实际使用的数据根（``_paths.DATA_ROOT``，模块加载时绑定）。"""
    from quantstudio import _paths

    return Path(_paths.DATA_ROOT).resolve()


def resolve_data_root() -> Path:
    """``QUANTSTUDIO_DATA_ROOT`` 优先；未设置时回落到内核已绑定根。"""
    env = os.environ.get(DATA_ROOT_ENV)
    if env and str(env).strip():
        return Path(env).resolve()
    return kernel_data_root()


def gui_aux_paths() -> dict:
    """GUI 独立解析的辅助库路径（隔离断言面，避免只查手拼路径）。"""
    from quantstudio import _paths

    return {
        "kernel_db": Path(_paths.db_path()),
        "kernel_quarantine": Path(_paths.quarantine_db_path()),
    }


def assert_within(path: Path, allowed: Path) -> None:
    target = Path(path).resolve()
    base = Path(allowed).resolve()
    if target != base and base not in target.parents:
        raise IsolationError(f"路径越界：{target} 不在临时根 {base} 之下")


def assert_temp_root(expect_root: Path | str) -> Path:
    """隔离根必须是**系统临时目录下的本轮专用子目录**。

    "路径存在"不足以证明它是本轮临时根：若隔离根与数据根同时指向某个现有
    业务目录，仅靠"资源在其下"仍会通过。因此正式入口共用此判据：
    解析后的隔离根必须是 ``tempfile.gettempdir()`` 的**真子目录**（不等于临时根本身）。
    """
    base = Path(expect_root).resolve()
    temp_base = Path(tempfile.gettempdir()).resolve()
    if base == temp_base or temp_base not in base.parents:
        raise IsolationError(
            f"隔离根必须是系统临时目录下的本轮专用子目录：{base}（临时根 {temp_base}）")
    return base


def assert_isolated(expect_root: Path | str | None, paths) -> dict:
    """断言数据根与资源路径位于 ``expect_root`` 之下，且与内核根一致。

    批次 0 的**所有**启动/取值/轮换入口都要求隔离根存在且**位于系统临时目录下**：
    ``expect_root`` 缺失、指向非临时目录或无效 ⇒ ``IsolationError``
    （拒绝启动、不创建 token）。
    """
    if expect_root is None or not str(expect_root).strip():
        raise IsolationError(
            f"缺少 {EXPECT_ROOT_ENV}：批次 0 入口必须在已确认隔离的临时根下运行")
    base = assert_temp_root(expect_root)
    if not base.exists():
        raise IsolationError(f"临时根不存在：{base}")

    env_root = os.environ.get(DATA_ROOT_ENV)
    if not env_root or not str(env_root).strip():
        raise IsolationError(
            f"隔离运行缺少 {DATA_ROOT_ENV}；拒绝回落到项目默认数据路径")
    resolved_env = Path(env_root).resolve()
    kernel_root = kernel_data_root()
    if resolved_env != kernel_root:
        raise IsolationError(
            f"Web 数据根 {resolved_env} 与内核根 {kernel_root} 不一致；拒绝启动")

    resolved = {str(p): str(Path(p).resolve()) for p in paths}
    for path in resolved.values():
        assert_within(Path(path), base)
    return {"mode": "isolated", "expect_root": str(base),
            "data_root": str(resolved_env), "paths": resolved}


@dataclass(frozen=True)
class Settings:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    data_root: Path = Path(".")
    token_path: Path = Path("web_session.token")
    dist_dir: Path = Path("webapp") / "dist"
    expect_root: Path | None = None
    ticket_ttl: float = 60.0
    ticket_max: int = 64
    db_path: Path | None = None
    query_deadline: float = 5.0
    max_concurrency: int = 4
    quarantine_path: Path | None = None
    jobs_dir: Path | None = None
    audit_timeout: float = 600.0
    rules_path: Path | None = None

    @classmethod
    def from_env(cls, *, host: str | None = None, port: int | None = None) -> "Settings":
        data_root = resolve_data_root()
        expect = os.environ.get(EXPECT_ROOT_ENV)
        settings = cls(
            host=host or DEFAULT_HOST,
            port=int(port or DEFAULT_PORT),
            data_root=data_root,
            token_path=data_root / TOKEN_FILENAME,
            dist_dir=repo_root() / "webapp" / "dist",
            expect_root=Path(expect).resolve() if expect else None,
            db_path=Path(_default_db_path()),
            quarantine_path=Path(_default_quarantine_path()),
            jobs_dir=data_root / "web_agent_audit",
            rules_path=repo_root() / "config" / "profiles" / "mcp_only" / "alignment_rules.json",
        )
        # 共用检查：任何从环境构造的入口都先过绑定/隔离（含临时根判据）
        settings.assert_binding()
        settings.assert_isolation()
        return settings

    def resource_paths(self):
        """本批实际访问的数据资源路径（隔离断言面）。"""
        aux = gui_aux_paths()
        return (
            self.data_root,
            self.token_path,
            self.db_path or _default_db_path(),
            self.data_root / "quantstudio.db",
            self.quarantine_path or self.data_root / "quarantine.db",
            self.data_root / "quarantine.db",
            self.data_root / "batch_audit.db",
            self.data_root / "qfq_aux.db",
            aux["kernel_db"],
            aux["kernel_quarantine"],
        )

    def assert_isolation(self) -> dict:
        return assert_isolated(self.expect_root, self.resource_paths())

    def assert_binding(self) -> None:
        if self.host not in ALLOWED_HOSTS:
            raise IsolationError(
                f"host={self.host!r} 不在白名单 {sorted(ALLOWED_HOSTS)}；拒绝启动")

    def allowed_origins(self):
        hosts = ("127.0.0.1", "localhost")
        origins = {f"http://{h}:{self.port}" for h in hosts}
        origins |= {f"http://{h}:{p}" for h in hosts for p in DEV_PORTS}
        return origins

    def allowed_hosts(self):
        """完整 Host 白名单（含端口；开发态另允许无端口形态）。"""
        hosts = ("127.0.0.1", "localhost")
        allowed = {f"{h}:{self.port}" for h in hosts}
        allowed |= {f"{h}:{p}" for h in hosts for p in DEV_PORTS}
        allowed |= set(hosts)
        return allowed


def parse_host(value: str) -> str:
    """解析并强制白名单；非本机回环立即拒绝（不进入 uvicorn）。"""
    host = str(value or "").strip().lower()
    if host not in ALLOWED_HOSTS:
        raise IsolationError(
            f"host={value!r} 不在白名单 {sorted(ALLOWED_HOSTS)}；拒绝启动")
    return host

# ── 生产只读入口（M0-11；独立于 fixture 临时根语义）─────────────────────────
PRODUCTION_ACK_TEXT = "production-readonly"
PRODUCTION_DATA_CONFIG = repo_root() / "config" / "profiles" / "mcp_only" / "data_config.json"


def _resolve_config_path(raw: str) -> Path:
    p = Path(raw)
    return p.resolve() if p.is_absolute() else (repo_root() / p).resolve()


def load_production_paths(data_config: Path) -> tuple[Path, Path]:
    """从 data_config.json 解析主库与隔离区绝对路径（不做存在性/位置判断）。"""
    cfg = json.loads(Path(data_config).read_text(encoding="utf-8"))
    main = cfg.get("path")
    quarantine = (cfg.get("quarantine") or {}).get("path")
    if not main or not quarantine:
        raise IsolationError(f"{data_config} 缺少 path/quarantine.path")
    return _resolve_config_path(main), _resolve_config_path(quarantine)


@dataclass(frozen=True)
class ProductionReadOnlySettings:
    """生产只读模式配置：fail-closed，与 fixture 入口完全分离。"""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    db_path: Path = Path(".")
    quarantine_path: Path = Path(".")
    token_path: Path = Path(".")
    jobs_dir: Path = Path(".")
    data_config: Path = PRODUCTION_DATA_CONFIG
    dist_dir: Path = Path("webapp") / "dist"
    rules_path: Path | None = None
    production_readonly: bool = True
    query_deadline: float = 5.0
    max_concurrency: int = 4
    ticket_ttl: float = 60.0
    ticket_max: int = 64
    audit_timeout: float = 600.0

    @classmethod
    def from_cli(cls, *, token_file, jobs_dir, host=None, port=None,
                 data_config=None) -> "ProductionReadOnlySettings":
        # 1) 入口分离：不得同时使用 fixture 隔离根
        if os.environ.get(EXPECT_ROOT_ENV):
            raise IsolationError(
                f"生产模式禁止设置 {EXPECT_ROOT_ENV}（与 fixture 入口互斥）")
        # 2) host 白名单
        resolved_host = parse_host(host or DEFAULT_HOST)
        # 3) 显式参数必须齐全（缺失即拒启）
        if not token_file or not jobs_dir:
            raise IsolationError("生产模式必须显式提供 --token-file 与 --jobs-dir")
        # 4) 路径来自 mcp_only/data_config.json（或其副本）
        cfg_path = Path(data_config).resolve() if data_config else PRODUCTION_DATA_CONFIG
        if not cfg_path.is_file():
            raise IsolationError(f"生产数据配置不存在：{cfg_path}")
        db_path, quarantine_path = load_production_paths(cfg_path)
        if not db_path.is_file():
            raise IsolationError(f"生产主库不存在：{db_path}")
        if not quarantine_path.is_file():
            raise IsolationError(f"生产隔离区不存在：{quarantine_path}")
        # 5) 生产路径不得位于系统临时目录
        temp_base = Path(tempfile.gettempdir()).resolve()
        for label, path in (("主库", db_path), ("隔离区", quarantine_path)):
            if temp_base == path or temp_base in path.parents:
                raise IsolationError(f"生产{label}路径不得位于临时目录：{path}")
        # 6) token/jobs 必须位于生产数据根之外
        token_path = Path(token_file).resolve()
        jobs_path = Path(jobs_dir).resolve()
        production_roots = {db_path.parent, quarantine_path.parent}
        for label, path in (("token 文件", token_path), ("jobs 目录", jobs_path)):
            for root in production_roots:
                if path == root or root in path.parents:
                    raise IsolationError(f"生产{label}不得位于生产数据根内：{path}")
        if not token_path.parent.is_dir():
            raise IsolationError(f"token 文件父目录不存在：{token_path.parent}")
        if not jobs_path.is_dir():
            raise IsolationError(f"jobs 目录不存在：{jobs_path}")
        return cls(host=resolved_host, port=int(port or DEFAULT_PORT),
                   db_path=db_path, quarantine_path=quarantine_path,
                   token_path=token_path, jobs_dir=jobs_path,
                   data_config=cfg_path,
                   dist_dir=repo_root() / "webapp" / "dist",
                   rules_path=repo_root() / "config" / "profiles" / "mcp_only"
                   / "alignment_rules.json")

    # 与 Settings 同名接口，供 create_app 复用
    def assert_binding(self) -> None:
        if self.host not in ALLOWED_HOSTS:
            raise IsolationError(f"host={self.host!r} 不在白名单 {sorted(ALLOWED_HOSTS)}")

    def assert_isolation(self) -> dict:
        """生产只读校验（幂等）：临时根门不适用，但全部路径/权限/资源须可确认。"""
        if os.environ.get(EXPECT_ROOT_ENV):
            raise IsolationError(f"生产模式禁止设置 {EXPECT_ROOT_ENV}")
        self.assert_binding()
        for label, path in (("主库", self.db_path), ("隔离区", self.quarantine_path)):
            if not Path(path).is_file():
                raise IsolationError(f"生产{label}不存在：{path}")
        temp_base = Path(tempfile.gettempdir()).resolve()
        for label, path in (("主库", self.db_path), ("隔离区", self.quarantine_path)):
            resolved = Path(path).resolve()
            if resolved == temp_base or temp_base in resolved.parents:
                raise IsolationError(f"生产{label}不得位于临时目录：{resolved}")
        roots = {Path(self.db_path).resolve().parent,
                 Path(self.quarantine_path).resolve().parent}
        for label, path in (("token 文件", self.token_path), ("jobs 目录", self.jobs_dir)):
            resolved = Path(path).resolve()
            for root in roots:
                if resolved == root or root in resolved.parents:
                    raise IsolationError(f"生产{label}不得位于生产数据根内：{resolved}")
        if not Path(self.jobs_dir).is_dir():
            raise IsolationError(f"jobs 目录不存在：{self.jobs_dir}")
        return {"mode": "production-readonly", "db": str(self.db_path),
                "quarantine": str(self.quarantine_path),
                "jobs_dir": str(self.jobs_dir), "token": str(self.token_path)}

    def allowed_origins(self):
        hosts = ("127.0.0.1", "localhost")
        origins = {f"http://{h}:{self.port}" for h in hosts}
        origins |= {f"http://{h}:{p}" for h in hosts for p in DEV_PORTS}
        return origins

    def allowed_hosts(self):
        hosts = ("127.0.0.1", "localhost")
        allowed = {f"{h}:{self.port}" for h in hosts}
        allowed |= {f"{h}:{p}" for h in hosts for p in DEV_PORTS}
        allowed |= set(hosts)
        return allowed
