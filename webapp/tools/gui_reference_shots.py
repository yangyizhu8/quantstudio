#!/usr/bin/env python
"""GUI 参考截图（M0 批次 0，复核后补正版）：主窗 + 三页。

隔离纪律（补正）：
- 唯一变量 ``QUANTSTUDIO_DATA_ROOT``（与 ``quantstudio/_paths.py`` 一致），在导入任何
  quantstudio 模块**之前**设置，并额外设置 ``QS_WEB_EXPECT_ROOT``；
- 导入后核对 **内核实际数据根**（``_paths.DATA_ROOT``）与 env 一致；
- 断言数据根、GUI 独立解析的辅助库路径（``quarantine_db_path()`` 等）均在临时根下；
- 在导入前预置 ``quantstudio._secrets`` 桩，**不读取项目凭据文件**。

用法：
    python webapp/tools/gui_reference_shots.py --root <临时根> --out <证据目录>
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))


def _configure_env(root: Path) -> None:
    root = root.resolve()
    tmp_base = Path(tempfile.gettempdir()).resolve()
    if root != tmp_base and tmp_base not in root.parents:
        raise SystemExit(f"拒绝执行：{root} 不在系统临时目录之下")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QUANTSTUDIO_DATA_ROOT"] = str(root / "data")
    os.environ["QS_WEB_EXPECT_ROOT"] = str(root)
    (root / "data").mkdir(parents=True, exist_ok=True)
    atexit_cleanup(root)


def atexit_cleanup(root: Path) -> None:
    # 不在退出时自动删除：保留现场供复核；调用方可用 --cleanup 删除
    return


def _stub_secrets() -> None:
    """预置 `quantstudio._secrets` 桩：包导入时不再读取 config/secrets.env。"""
    stub = types.ModuleType("quantstudio._secrets")
    stub.load_secrets_env = lambda force=False: False
    sys.modules.setdefault("quantstudio._secrets", stub)


def _verify_isolation(root: Path) -> dict:
    from quantstudio import _paths

    kernel_root = Path(_paths.DATA_ROOT).resolve()
    env_root = Path(os.environ["QUANTSTUDIO_DATA_ROOT"]).resolve()
    if kernel_root != env_root:
        raise SystemExit(f"隔离失败：Web/env 根 {env_root} ≠ 内核根 {kernel_root}")
    aux = {"kernel_db": Path(_paths.db_path()),
           "kernel_quarantine": Path(_paths.quarantine_db_path())}
    for name, path in [("data_root", env_root)] + list(aux.items()):
        resolved = Path(path).resolve()
        if resolved != root and root not in resolved.parents:
            raise SystemExit(f"隔离失败：{name}={resolved} 不在 {root} 之下")
    return {"kernel_root": str(kernel_root), "aux": {k: str(v) for k, v in aux.items()}}


def _seed_data(root: Path) -> None:
    import duckdb

    from quantstudio.pipeline.quarantine import Quarantine

    data = root / "data"
    con = duckdb.connect(str(data / "quantstudio.db"))
    try:
        con.execute("CREATE TABLE IF NOT EXISTS stock_daily ("
                    "code VARCHAR, trade_date DATE, open DOUBLE, high DOUBLE, "
                    "low DOUBLE, close DOUBLE, volume BIGINT)")
        con.execute("INSERT INTO stock_daily VALUES "
                    "('000001', DATE '2026-11-14', 10.1, 10.4, 10.0, 10.3, 1200000),"
                    "('600000', DATE '2026-11-14', 8.2, 8.5, 8.1, 8.4, 900000)")
        con.execute("CREATE TABLE IF NOT EXISTS etf_daily ("
                    "code VARCHAR, trade_date DATE, close DOUBLE)")
        con.execute("INSERT INTO etf_daily VALUES ('510300', DATE '2026-11-14', 4.12)")
        con.execute("CREATE TABLE IF NOT EXISTS stock_minutes ("
                    "code VARCHAR, time TIMESTAMP, close DOUBLE)")
    finally:
        con.close()

    q = Quarantine(data / "quarantine.db")
    q.write(batch_id="batch_demo_001", table="stock_daily", source="baostock",
            rows=[{"code": "000002", "close": -1.0}],
            failed_rules=["PricePositive"], error_values={"close": -1.0})


class _FakeDbHelper:
    def __init__(self, data: Path):
        self.duckdb_path = data / "quantstudio.db"
        self.batch_audit_path = data / "batch_audit.db"
        self.quarantine_path = data / "quarantine.db"

    def list_tables(self):
        import duckdb

        with duckdb.connect(str(self.duckdb_path), read_only=True) as con:
            rows = con.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='main' ORDER BY table_name").fetchall()
        return [r[0] for r in rows]

    def query_quarantine_all(self, status=None, table=None):
        """隔离区页面所需的最小读取接口（只读、仅本进程临时 fixture）。"""
        import sqlite3

        import pandas as pd

        sql = ("SELECT quarantine_id, batch_id, table_name, source, failed_rules, "
               "status, ingested_at, original_payload FROM quarantine WHERE 1=1")
        params: list = []
        if status and status != "全部":
            sql += " AND status = ?"
            params.append(status)
        if table:
            sql += " AND table_name = ?"
            params.append(table)
        with sqlite3.connect(self.quarantine_path) as conn:
            return pd.read_sql_query(sql, conn, params=params)


def _prepare_isolated_config(root: Path) -> Path:
    """隔离配置目录：只写入指向临时 fixture 的 data_config.json。"""
    import json

    cfg_dir = root / "config" / "profiles" / "mcp_only"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "data_config.json").write_text(
        json.dumps({"path": str(root / "data" / "quantstudio.db")},
                   ensure_ascii=False, indent=2),
        encoding="utf-8")
    return cfg_dir


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    root = Path(args.root)
    _configure_env(root)
    _stub_secrets()

    from quantstudio.web.core.config import assert_isolated

    status = assert_isolated(root, [root / "data"])
    print("isolation:", status)
    print("kernel:", _verify_isolation(root))

    _seed_data(root)

    from PyQt6.QtGui import QFont, QFontDatabase
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    for candidate in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simsun.ttc"):
        font_id = QFontDatabase.addApplicationFont(candidate)
        families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        if families:
            app.setFont(QFont(families[0], 9))
            print(f"font: {families[0]}")
            break

    # QApplication 必须先于 qfluentwidgets / GUI 模块导入（offscreen 下否则可能硬崩）
    from qfluentwidgets import FluentIcon

    from quantstudio.gui import main_window as mw_mod
    from quantstudio.gui import skin
    from quantstudio.gui.main_window import MainWindow

    skin.apply_app_skin(app)
    # 隔离 profile/配置：主窗按 app_root 解析 profile 状态与 config_dir，这里整体改指临时根
    isolated_cfg = _prepare_isolated_config(root)
    mw_mod.PROJECT_ROOT = root
    print(f"isolated config: {isolated_cfg}")

    config_dir = isolated_cfg
    window = MainWindow(_FakeDbHelper(root / "data"), config_dir)
    # 阻断分帧补齐（其余 11 个 tab 与本参考无关，且构造耗时会拖慢截图）
    window._build_tab_at = lambda row: None
    window.resize(1320, 820)
    window.ensurePolished()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    def grab(name: str) -> Path:
        """offscreen 下 FluentWindow.show() 会硬崩（qfluentwidgets 原生绘制），
        改用 QWidget.render() 直接离屏渲染（已实测可产出完整界面）。"""
        from PyQt6.QtGui import QPixmap

        pm = QPixmap(window.size())
        pm.fill()
        window.render(pm)
        path = out / f"gui-ref-{name}.png"
        ok = pm.save(str(path), "PNG")
        print(f"{name}: saved={ok} -> {path} ({path.stat().st_size} B)")
        return path

    grab("main")

    from quantstudio.gui.tabs.browser_tab import BrowserTab
    from quantstudio.gui.tabs.quality_tab import QualityTab
    from quantstudio.gui.tabs.quarantine_tab import QuarantineTab

    pages = {
        "browser": (BrowserTab(window), FluentIcon.SEARCH, "数据浏览"),
        "quality": (QualityTab(window), FluentIcon.CERTIFICATE, "质量检查"),
        "quarantine": (QuarantineTab(window), FluentIcon.FLAG, "隔离区"),
    }
    for name, (widget, icon, text) in pages.items():
        widget.setObjectName(f"_batch0_{name}")
        window.addSubInterface(widget, icon, text)
        window.switchTo(widget)
        if name == "quarantine":
            widget.refresh()                      # 统计 + 样本行
            if widget.table.rowCount() > 0:
                widget.table.selectRow(0)          # 选中首行 → 展示原始内容
        grab(name)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
