
"""Tab1: 采集任务（核心 Tab，80% 使用场景）"""
from __future__ import annotations

import time

import json
import logging
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QThreadPool, QRunnable, pyqtSignal
from quantstudio.delivery.readonly_diagnosis import describe, diagnose, identity, unavailable
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTableWidgetItem,
    QHeaderView, QLabel, QMessageBox, QAbstractItemView)
from qfluentwidgets import (
    PushButton, PrimaryPushButton, TableWidget, GroupHeaderCardWidget,
    StateToolTip, ComboBox)

from ..skin import PageHeader

from quantstudio.gui.db_helper import BUSY_HINT_WINDOW_S
from ..workers import LockedTaskWorker, LockedRunAllWorker
from quantstudio.pipeline.task_resume import TaskCancelled
from ..daemon_process import (
    is_daemon_running, get_daemon_status, start_daemon_subprocess,
    request_graceful_stop, force_kill_daemon, read_bootstrap_log_tail,
    check_db_openable, find_running_daemon_pids,
)
from quantstudio.pipeline.source_capabilities import capability_matrix

logger = logging.getLogger(__name__)

# 数据源 × 表 能力矩阵（基于 adapter 代码实测确认，不依赖运行时实例化）
# ✅=支持（fetch_table 有对应分支 + supports_task 不拒绝）
# 行情类表：5 源全支持（stock_daily/etf_daily/index_daily）
# 估值/财务/报表/行业类表：仅部分源支持（tushare 主，baostock/akshare 备，mootdx/xtquant 无）
SOURCE_CAPABILITY = capability_matrix()


def format_route_diag_text(report: dict) -> str:
    """QFQ 路由诊断报告的人读文本（GUI 与 CLI 同源；**只读**，不触发任何写操作）。"""
    if not isinstance(report, dict):
        return "诊断未完成：无报告"
    if report.get("error"):
        return f"诊断未完成：{report.get('error')}"
    lines = ["QFQ 路由诊断（只读，未写入任何内容）"]
    for rec in report.get("records") or []:
        flag = "可迁移" if rec.get("migratable") else "不可迁移"
        lines.append(f"[{flag}] {rec.get('cutover_id')}"
                     f"（{rec.get('source_generation')}, {rec.get('status')}）")
        lines.append(f"    aux_db_path = {rec.get('aux_db_path')}")
        for reason in rec.get("reasons") or []:
            lines.append(f"    · {reason}")
        sug = rec.get("suggested") or {}
        if sug.get("aux_db_path"):
            lines.append(f"    建议值 = {sug['aux_db_path']}（存在：{sug.get('exists')}）")
    lines.append(f"写入次数：{report.get('writes')}")
    return "\n".join(lines)



class _DiagnosisWorker(QRunnable):
    """[SDD-SYNC: v1.3 SPEC-W3-DISPLAY-001] 工作线程仅获取数据，信号送回 GUI。"""
    def __init__(self, factory, generation, ready):
        super().__init__()
        self.factory, self.generation, self.ready = factory, generation, ready

    def run(self):
        try:
            view = diagnose(self.factory())
        except Exception:
            view = unavailable("INTERNAL_ERROR")
        try:
            self.ready.emit(self.generation, view)
        except RuntimeError:
            # 窗口已销毁，不操作控件或底层占用。
            return



class TaskTab(QWidget):
    """采集任务管理：加载任务列表 + 执行单任务 + 全部执行 + 刷新 + 重置水位
    + 常驻增量拉取进程开关（状态切换按钮）"""

    _diagnosis_ready = pyqtSignal(int, object)

    def __init__(self, main_window):
        super().__init__()
        self.mw = main_window
        self._diagnosis_generation = 0
        self._diagnosis_rows = {}
        self._pending_diagnosis = None
        self._diagnosis_ready.connect(self._accept_diagnosis)
        self.collector = None  # DEPRECATED v3：手动拉取改用 LockedTaskWorker 内部 from_configs
        self.tasks = []
        # v3 daemon 子进程状态（取代旧 DaemonWorker/QThread）
        self._daemon_token = None           # GUI 启动时生成的 token（握手用）
        self._daemon_proc = None            # subprocess.Popen 句柄
        self._daemon_state = "stopped"      # stopped|starting|running|stop_requested|force_stopping
        self._start_handshake_elapsed = 0   # 启动握手计时（500ms × 次数）
        self._stop_wait_elapsed = 0         # 停止等待计时（2s × 次数）
        # 运行态集合：{任务名: 模式('full_range'/'incremental')}
        # 作用：标记正在执行的任务，使 refresh() 重建表格后按钮仍保持
        # 禁用 + "执行中..." 状态，防止导航切走再切回导致按钮"复活"被反复点击。
        self._running_tasks = {}
        # 任务状态集合：{任务名: 状态文案}，用于状态列展示“就绪/执行中/成功/失败”
        self._task_status = {}
        # 批量执行模式守卫：None=空闲；'incremental'/'full_range'=批跑中
        # 作用：双批跑钮互斥（禁用互锁之外的第二道防线）+ 完成回调取模式标签。
        self._run_all_active_mode = None
        # 停止语义 v3.1：状态机 running→stop_requested→stopping→stopped
        #   _stop_requested = 协作式停止旗标（worker/collector 在日批边界查询）
        #   _stop_state     = 界面态（驱动按钮文案与状态栏文案）
        #   _active_worker  = 当前运行的一次性任务 Worker（停止谓词的目标）
        self._stop_requested = False
        self._stop_state = None
        self._active_worker = None
        # S1 去抖：daemon 身份校验未通过的连击计数（N=3 才判死，防瞬态误判永久脱钩）
        self._daemon_death_streak = 0
        self._setup_ui()
        # 只在事件循环启动后请求诊断，构造时先完成配置装配。
        # 背景：主库带大 WAL 时 duckdb.connect() 需先回放 WAL（生产实测 22.3 分钟），
        # 构造期同步读库会让 MainWindow 构造永不返回 → 窗口永不出现。
        # 拆分：读 collector_tasks.json（毫秒级，构造期同步 → self.tasks 契约不变）
        #       vs 后台共享诊断，渲染只用已返回的视图。
        self._set_loading_placeholder(True)
        self._load_tasks_config()
        QTimer.singleShot(0, self._deferred_first_render)
        # v3：低频状态同步 QTimer（3s 轮询 daemon status）
        self._daemon_poll_timer = QTimer(self)
        self._daemon_poll_timer.setInterval(3000)
        self._daemon_poll_timer.timeout.connect(self._on_daemon_poll)
        # 启动握手/停止等待专用 QTimer（500ms / 2s）
        self._handshake_timer = QTimer(self)
        self._handshake_timer.setInterval(500)
        self._handshake_timer.timeout.connect(self._on_handshake_tick)
        self._stop_wait_timer = QTimer(self)
        self._stop_wait_timer.setInterval(2000)
        self._stop_wait_timer.timeout.connect(self._on_stop_wait_tick)
        # GUI 启动时从 status 文件恢复按钮状态（关 GUI 后重开能显示"运行中"）
        self._sync_daemon_state()
        if self._daemon_state == "running":
            self._daemon_poll_timer.start()

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        # 页面头（参考效果图：英文 eyebrow + 中文标题 + 描述）
        layout.addWidget(PageHeader(
            "TASK CONSOLE", "采集任务",
            "数据源模式切换 · 任务执行 · 常驻增量拉取 · 批次审计"))

        # ---- 数据源模式（profile）切换行 ----
        # 全应用唯一真源入口，切换 config_dir（MCP默认 ↔ 传统多源）。
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("数据源模式："))
        self.data_source_combo = ComboBox()
        for value, label in self.mw.profile_options():
            self.data_source_combo.addItem(label, userData=value)
        # 设置默认选中为当前模式
        cur = self.mw.current_profile
        idx = self.data_source_combo.findData(cur)
        if idx >= 0:
            self.data_source_combo.setCurrentIndex(idx)
        self.data_source_combo.currentIndexChanged.connect(self._on_data_source_changed)
        mode_row.addWidget(self.data_source_combo)
        self.mode_hint_label = QLabel("")
        self.mode_hint_label.setText(
            "统一正式库：data/quantstudio.db（采集与QFQ同库）")
        mode_row.addWidget(self.mode_hint_label)
        mode_row.addStretch()
        layout.addLayout(mode_row)

        # 顶部工具栏（同批次双钮：增量=主色 Primary，全量=次级 PushButton）
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        # ★ 常驻增量拉取开关（状态切换按钮）
        self.daemon_btn = PushButton("🔴 进程常驻增量拉取：打开")
        self.daemon_btn.clicked.connect(self._toggle_daemon)
        toolbar.addWidget(self.daemon_btn)

        toolbar.addStretch()
        self.refresh_btn = PushButton("🔄 刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        # 批量执行×2：增量（原"全部执行"，功能不变）+ 全量（新增）。
        # clicked 信号携带 checked 参数，参数化槽必须经 lambda 传 mode。
        self.run_all_btn = PrimaryPushButton("▶ 全部执行（增量）")
        self.run_all_btn.setToolTip("遍历所有启用任务，逐个执行增量拉取（水位线→今天）")
        self.run_all_btn.clicked.connect(lambda: self._run_all("incremental"))
        # D5-c/GUI 对等：QFQ 路由诊断入口（CLI `qs-deliver cutover-diag` 的对等件）
        self.qfq_route_btn = PushButton("🧭 QFQ 路由诊断")
        self.qfq_route_btn.setToolTip(
            "只读诊断 QFQ 辅助库路由记录（跨平台迁移后可能残留旧机器路径）\n"
            "对应 CLI：qs-deliver cutover-diag")
        self.qfq_route_btn.clicked.connect(self._qfq_route_diag)
        toolbar.addWidget(self.qfq_route_btn)
        self.reset_wm_btn = PushButton("⏮ 重置水位")
        self.reset_wm_btn.clicked.connect(self._reset_watermark)
        toolbar.addWidget(self.refresh_btn)
        toolbar.addWidget(self.run_all_btn)
        # ★ 停止语义 v3.1：运行期唯一启用项（停止请求幂等，见 _request_stop）
        self.stop_btn = PushButton("⏹ 停止")
        self.stop_btn.setToolTip(
            "协作式停止：当前日批完成后收口（已完成日批保留，水位保持，下次续传）")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._request_stop)
        toolbar.addWidget(self.stop_btn)
        toolbar.addWidget(self.reset_wm_btn)
        # 最小宽兜底：长状态文本时优先裁剪 label（配合 _set_status_text 的
        # tooltip 全文可悬停查看），而不是挤压按钮/撑爆窗口。
        self.status_label = QLabel("")
        self.status_label.setMinimumWidth(80)
        toolbar.addWidget(self.status_label)
        layout.addLayout(toolbar)

        # 任务列表表格
        task_group = GroupHeaderCardWidget()
        task_group.setTitle("采集任务")
        task_layout = task_group.layout()  # reuse the card's existing QVBoxLayout
        self.task_table = TableWidget()
        # FP-1/FP-2（2026-10-18 firefly 水位线案）：列由 7 → 9，新增
        # 「数据止点」（库内 max(time)）与「水位状态」（正常/延迟提交/门控保持）。
        # 原「水位线」列语义不变（= source_watermark.last_date，下次增量起点）。
        self.task_table.setColumnCount(9)
        self.task_table.setHorizontalHeaderLabels(
            ["任务名", "数据源", "目标表", "频率", "水位线", "数据止点", "水位状态", "状态", "操作"])
        for column, text in enumerate(("正式水位（增量起点）", "本地业务止点", "质量门"), 4):
            self.task_table.horizontalHeaderItem(column).setToolTip(text)
        header = self.task_table.horizontalHeader()
        # 操作列固定宽（容纳"全量拉取"+"增量拉取"两按钮），其余列自适应拉伸
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.Fixed)  # 操作列固定
        self.task_table.setColumnWidth(8, 240)
        self.task_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.task_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.task_table.setBorderVisible(True)
        self.task_table.setBorderRadius(6)
        # 笔1：首屏「读取中」占位（构造期不再阻塞，DB 读取延后；读取完成即隐藏）
        self.loading_label = QLabel("读取中…（数据库可能正在采集或恢复，稍候自动刷新）")
        self.loading_label.setVisible(False)
        task_layout.addWidget(self.loading_label)
        task_layout.addWidget(self.task_table)
        layout.addWidget(task_group, 3)

        # 批次审计表格
        audit_group = GroupHeaderCardWidget()
        audit_group.setTitle("最近批次审计")
        audit_layout = audit_group.layout()  # reuse the card's existing QVBoxLayout
        self.audit_table = TableWidget()
        self.audit_table.setColumnCount(7)
        self.audit_table.setHorizontalHeaderLabels(
            ["批次ID", "任务", "源", "raw", "passed", "written", "状态"])
        self.audit_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.audit_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.audit_table.setBorderVisible(True)
        self.audit_table.setBorderRadius(6)
        audit_layout.addWidget(self.audit_table)
        layout.addWidget(audit_group, 2)

    def _on_data_source_changed(self, index: int):
        """数据源模式下拉变化 → 委托 MainWindow 执行切换（含守卫+确认+刷新）。"""
        value = self.data_source_combo.itemData(index)
        self.mw.apply_data_source_mode(value, self.data_source_combo)

    def _request_diagnosis(self):
        """首屏和手动刷新共用序号。只合并相同任务视图的在途请求。"""
        key = tuple((t.get("name"), identity(t)) for t in self.tasks)
        if self._pending_diagnosis == key:
            return
        self._diagnosis_generation += 1
        self._diagnosis_rows = {}
        self._pending_diagnosis = None
        factory = getattr(self.mw, "sync_diagnosis_factory", None)
        if not callable(factory):
            return
        self._pending_diagnosis = key
        worker = _DiagnosisWorker(factory, self._diagnosis_generation, self._diagnosis_ready)
        QThreadPool.globalInstance().start(worker)

    def _accept_diagnosis(self, generation, view):
        if generation != self._diagnosis_generation or self._pending_diagnosis is None:
            return
        self._pending_diagnosis = None
        self._diagnosis_rows = {row["ordinal"]: row for row in view["items"]}
        for i, task in enumerate(self.tasks):
            for column, cell in enumerate(self._diagnosis_cells(i, task), 4):
                self.task_table.setItem(i, column, cell)
        self.task_table.setToolTip("只读诊断 · " + (view["reason"] or view["state"]))

    def _diagnosis_cells(self, i, task):
        row = self._diagnosis_rows.get(i)
        if (not row or tuple(row["key"]) != identity(task) or row["task"] != task.get("name")
                or (task.get("source_priority") or [task.get("source")])[0] != row["key"][1]):
            row = {}
        tip = describe(row) if row else "身份或证据不足，待核"
        def cell(name):
            value = row.get(name)
            item = QTableWidgetItem(str(value) if value is not None else "待核")
            item.setToolTip(tip)
            return item
        return cell("committed_watermark"), cell("session_max"), cell("quality_gate")

    def closeEvent(self, event):
        self._diagnosis_generation += 1
        self._pending_diagnosis = None
        super().closeEvent(event)


    def _load_tasks(self):
        self._load_tasks_config()
        self._request_diagnosis()
        self._render_tasks()
        self._schedule_degraded_retry()

    def _load_tasks_config(self):
        """读 collector_tasks.json 的 tasks 数组（**便宜步骤**：构造期同步执行）。

        笔1 拆分依据：任务清单来自本地 JSON（毫秒级），后台诊断独立取数
        （大 WAL 时可分钟级）。只延后后者 → `self.tasks` 在构造后即可用（既有契约不变）。
        """
        tasks_path = self.mw.config_dir / "collector_tasks.json"
        try:
            with tasks_path.open("r", encoding="utf-8") as f:
                cfg = json.load(f)
            # 只加载 enabled=true 且非 hidden 的任务（hidden 任务如图可见但不在采集面板中）
            all_tasks = cfg.get("tasks", [])
            self.tasks = [t for t in all_tasks if t.get("enabled", True) and not t.get("hidden", False)]
            visible_task_names = {t.get("name", "") for t in self.tasks if t.get("name", "")}
            self._running_tasks = {k: v for k, v in self._running_tasks.items() if k in visible_task_names}
            self._task_status = {k: v for k, v in self._task_status.items() if k in visible_task_names}
            for task_name in visible_task_names:
                self._task_status.setdefault(task_name, "就绪")
        except Exception as e:
            logger.error(f"加载任务配置失败: {e}")
            self.tasks = []

    def _deferred_first_render(self):
        if self._diagnosis_generation:
            return
        self._request_diagnosis()
        self._render_tasks()
        self._schedule_degraded_retry()

    def _set_loading_placeholder(self, on: bool) -> None:
        """笔1/笔2：首屏与恢复期「读取中」占位显隐（读取成功即隐藏）。"""
        try:
            self.loading_label.setVisible(bool(on))
        except Exception:
            pass

    def _schedule_degraded_retry(self) -> None:
        """笔2（2026-09-23 案）：降级态自动重试 + 提示；手动入口 = 既有「刷新」按钮。

        设计依据（方案 §3-②）：超时降级后 UI 必须有出路——自动重试（每 30s）与手动刷新
        两者都要，避免用户停在空表无动作。成功读取时停止定时器并隐藏占位。
        """
        hint = ""
        try:
            hint = self.mw.db_helper.recovering_hint() or self.mw.db_helper.busy_hint()
        except Exception:
            hint = ""
        if hint:
            self._set_loading_placeholder(True)
            try:
                self.loading_label.setText(hint)
                self.status_label.setText("数据库忙/恢复中…")
                self.status_label.setToolTip(hint)
            except Exception:
                pass
            if getattr(self, "_degraded_retry_timer", None) is None:
                from quantstudio.gui.db_helper import AUTO_RETRY_INTERVAL_S
                self._degraded_retry_timer = QTimer(self)
                self._degraded_retry_timer.setInterval(int(AUTO_RETRY_INTERVAL_S * 1000))
                self._degraded_retry_timer.timeout.connect(self._schedule_degraded_retry)
            self._degraded_retry_timer.start()
        else:
            self._set_loading_placeholder(False)
            timer = getattr(self, "_degraded_retry_timer", None)
            if timer is not None:
                timer.stop()

    # ── busy 占位（2026-11-01 用户实测：库被采集占用时把空查询误显成"无"）──────
    def _busy_hint(self) -> bool:
        """库近 BUSY_HINT_WINDOW_S 秒内发生过 busy（跨进程写锁冲突）？

        只**读** DbHelper 已有的对外暴露属性（`_last_busy_at` / `_busy_count`），
        不改 DbHelper 本体（共享核心文件，能不碰就不碰）。
        """
        helper = getattr(self.mw, "db_helper", None)
        if helper is None:
            return False
        last = getattr(helper, "_last_busy_at", None)
        if not last:
            return False
        try:
            return (time.time() - float(last)) <= BUSY_HINT_WINDOW_S
        except Exception:
            return False

    @staticmethod
    def _busy_placeholder(original: str, busy: bool, empty_markers=("无", "—", "未知", "")) -> str:
        """busy 且原值属"空/未知"时，改用占位符；否则原样返回（正常读取不受影响）。"""
        if busy and original in empty_markers:
            return "读取中（库被采集占用）"
        return original

    def _render_tasks(self):
        self.task_table.setRowCount(len(self.tasks))
        for i, task in enumerate(self.tasks):
            self.task_table.setItem(i, 0, QTableWidgetItem(task.get("name", "")))
            # 数据源列：数据源由框架自动选择，用户无需配置
            # hidden 任务已在上层过滤不显示，这里只显示用户可见任务
            pri = task.get("source_priority") or []
            effective_source = (pri[0] if pri else None) or task.get("source") or "tushare"
            source_item = QTableWidgetItem(effective_source)
            source_item.setToolTip("数据源由 collector_tasks.json 的 source / source_priority 决定（框架实际生效）。\n切换权威源请直接编辑该配置文件后保存。")
            self.task_table.setItem(i, 1, source_item)
            table_name = task.get("table", "")
            self.task_table.setItem(i, 2, QTableWidgetItem(table_name))
            self.task_table.setItem(i, 3, QTableWidgetItem(task.get("freq", "daily")))
            watermark, bound, gate = self._diagnosis_cells(i, task)
            self.task_table.setItem(i, 4, watermark)
            self.task_table.setItem(i, 5, bound)
            self.task_table.setItem(i, 6, gate)
            task_name = task.get("name", "")
            running_mode = self._running_tasks.get(task_name)
            status_text = self._get_status_text(task_name, running_mode)
            self.task_table.setItem(i, 7, QTableWidgetItem(status_text))
            # 操作栏：全量拉取 + 增量拉取 两个按钮（替代原单个"▶ 执行"）
            op_widget = QWidget()
            op_layout = QHBoxLayout(op_widget)
            op_layout.setContentsMargins(2, 2, 2, 2)
            op_layout.setSpacing(4)
            full_btn = PushButton("全量拉取")
            full_btn.setObjectName("fullBtn")  # 供 _apply_all_task_buttons_state 定位
            full_btn.setToolTip(f"全量拉取：读取配置的 start_date~end_date")
            inc_btn = PushButton("增量拉取")
            inc_btn.setObjectName("incBtn")  # 供 _apply_all_task_buttons_state 定位
            inc_btn.setToolTip("增量拉取：水位线 → 今天")
            # 运行态：若该任务正在执行，则两按钮禁用，并把执行中的那个标"执行中..."
            self._apply_task_button_state(full_btn, inc_btn, running_mode)
            full_btn.clicked.connect(
                lambda _, t=task, fb=full_btn, ib=inc_btn: self._run_single(t, "full_range", fb, ib)
            )
            inc_btn.clicked.connect(
                lambda _, t=task, fb=full_btn, ib=inc_btn: self._run_single(t, "incremental", fb, ib)
            )
            op_layout.addWidget(full_btn)
            op_layout.addWidget(inc_btn)
            self.task_table.setCellWidget(i, 8, op_widget)

    def _apply_task_button_state(self, full_btn: PushButton, inc_btn: PushButton, running_mode: str | None):
        """统一维护单任务两颗按钮的文案/可点击状态。

        可点击态取决于“本任务是否在执行”：本任务 idle 才允许点击。
        若当前有其它任务正在执行（_running_tasks 非空），本任务即便 idle
        也要禁用，避免用户一次点击多个采集任务并行拉取。
        """
        full_btn.setText("执行中..." if running_mode == "full_range" else "全量拉取")
        inc_btn.setText("执行中..." if running_mode == "incremental" else "增量拉取")
        is_idle = running_mode is None
        # 本任务 idle 且 全局无任何任务在执行 时才允许点击
        can_click = is_idle and not self._running_tasks
        full_btn.setEnabled(can_click)
        inc_btn.setEnabled(can_click)

    def _apply_all_task_buttons_state(self):
        """就地更新所有任务行的按钮可点击态（不重查水位线、不重建表格）。

        触发时机：
          - 任一任务启动时：全局禁用所有按钮（执行中的那颗显示"执行中..."）
          - 任务完成/失败时：清空 _running_tasks 后恢复所有按钮可点击
        依赖 _render_tasks 给按钮 setObjectName('fullBtn'/'incBtn')。
        """
        for row in range(self.task_table.rowCount()):
            op_widget = self.task_table.cellWidget(row, 8)
            if op_widget is None:
                continue
            full_btn = op_widget.findChild(PushButton, "fullBtn")
            inc_btn = op_widget.findChild(PushButton, "incBtn")
            if full_btn is None or inc_btn is None:
                continue
            task_name_item = self.task_table.item(row, 0)
            task_name = task_name_item.text() if task_name_item else ""
            running_mode = self._running_tasks.get(task_name)
            self._apply_task_button_state(full_btn, inc_btn, running_mode)

    def _get_status_text(self, task_name: str, running_mode: str | None = None) -> str:
        """返回状态列文案；运行中的任务优先展示执行中状态。"""
        if running_mode == "full_range":
            return "全量执行中"
        if running_mode == "incremental":
            return "增量执行中"
        return self._task_status.get(task_name, "就绪")

    def _set_task_status(self, task_name: str, status_text: str):
        """更新任务状态缓存，并同步刷新表格中的状态列。"""
        if task_name:
            self._task_status[task_name] = status_text
        row = self._find_task_row(task_name)
        if row is None:
            return
        item = self.task_table.item(row, 7)
        if item is None:
            self.task_table.setItem(row, 7, QTableWidgetItem(status_text))
        else:
            item.setText(status_text)

    def _set_status_text(self, msg: str):
        """顶部状态栏统一写入口：setText + setToolTip。

        status_label 设了 setMinimumWidth(80)，长状态文本会被裁剪；
        tooltip 保留全文供悬停查看，信息不丢失。
        """
        self.status_label.setText(msg)
        self.status_label.setToolTip(msg)

    # ---------------- 停止语义 v3.1（协作式停止，设计 §二 L2）----------------
    def _stop_predicate(self) -> bool:
        """传给 Worker/collector 的取消谓词。

        由采集线程在日批/每股边界调用——只读旗标，不做任何 GUI 操作
        （跨线程安全：布尔读写在 CPython 下原子）。
        """
        return bool(self._stop_requested)

    def _begin_task_run(self, worker):
        """任务/批跑启动：登记活动 Worker、复位停止态、放开停止按钮。"""
        self._active_worker = worker
        self._stop_requested = False
        self._stop_state = "running"
        self.stop_btn.setText("⏹ 停止")
        self.stop_btn.setEnabled(True)

    def _request_stop(self):
        """⏹ 停止（幂等：重复点击无副作用）。

        语义：置旗标 → 当前任务在**日批/每股边界**收口（不做日批内强停）→
        已完成日批保留在库、官方水位不推进、续传游标保留 → 下次运行从游标续拉。
        """
        if self._active_worker is None or self._stop_requested:
            return
        self._stop_requested = True
        self._stop_state = "stop_requested"
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText("⏳ 正在停止…")
        # ③ 停止等待提示须覆盖 A4 修复段（A4 逐窗口重拉同样响应停止），
        #    否则文案只承诺主循环粒度，A4 段等待会被误判为「没反应」
        self._set_status_text(
            "停止已请求：A4 修复段 / 当前日批完成后停止（分钟表最长约 20-30 分钟）")

    def _finish_stop(self, status_text: str):
        """停止收口：复位旗标与按钮态，落到 stopped 稳定态。"""
        self._stop_state = "stopped"
        self._stop_requested = False
        self._active_worker = None
        self.stop_btn.setText("⏹ 停止")
        self.stop_btn.setEnabled(False)
        self._set_status_text(status_text)

    def _qfq_route_diag(self):
        """GUI 对等入口：只读诊断 + （可选）按建议换代（与 CLI 同内核）。"""
        from quantstudio.pipeline.qfq_cutover_tools import (
            CutoverToolError, apply_rehost, diagnose)
        from quantstudio.gui.db_helper import DATA_ROOT

        try:
            report = diagnose(data_root=Path(DATA_ROOT),
                              config_root=Path(self.config_dir) if getattr(self, "config_dir", None)
                              else Path("config"))
        except Exception as exc:
            QMessageBox.warning(self, "QFQ 路由诊断", f"诊断失败：{exc}")
            return
        text = format_route_diag_text(report)
        self._set_status_text("QFQ 路由诊断完成（只读）")
        bad = [r for r in (report.get("records") or []) if not r.get("migratable")]
        box = QMessageBox(self)
        box.setWindowTitle("QFQ 路由诊断（只读）")
        box.setText(text)
        if bad:
            box.setInformativeText(
                "存在不可迁移的路由记录 ⇒ 相关采集任务会在取数前失败。\n"
                "是否现在按建议值换代（写入操作，需客户授权依据）？")
            apply_btn = box.addButton("按建议换代", QMessageBox.AcceptRole)
            box.addButton("关闭", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is not apply_btn:
                return
            from PyQt6.QtWidgets import QInputDialog

            auth, ok = QInputDialog.getText(self, "客户授权依据",
                                            "请填写本次换代的授权依据（写入审计行）：")
            if not ok or not auth.strip():
                QMessageBox.information(self, "已取消", "未填写授权依据，换代未执行。")
                return
            rec = bad[0]
            try:
                apply_rehost(
                    data_root=Path(DATA_ROOT), config_root=Path("config"),
                    cutover_id=str(rec.get("cutover_id")),
                    expected_aux_db_path=str(rec.get("aux_db_path") or ""),
                    new_aux_db_path=str((rec.get("suggested") or {}).get("aux_db_path") or ""),
                    authorization=auth.strip())
            except CutoverToolError as exc:
                QMessageBox.warning(self, "换代未执行", str(exc))
            except Exception as exc:
                QMessageBox.warning(self, "换代异常", f"{type(exc).__name__}: {exc}")
            else:
                QMessageBox.information(self, "换代完成",
                                        f"已换代：{rec.get('cutover_id')} → 新记录已生效。")
        else:
            box.exec()

    def _reset_run_all_buttons(self):
        """两颗批量执行钮统一复原（文案 + 可用态 + 模式守卫清零）。

        供 _run_all 异常分支与 _on_run_all_done 共用；恢复文案与触发模式无关，
        两钮一律还原默认。
        """
        self.run_all_btn.setText("▶ 全部执行（增量）")
        self.run_all_btn.setEnabled(True)
        self._run_all_active_mode = None
        # 停止语义 v3.1：批跑收口同时复位停止态（幂等）
        self._stop_requested = False
        self._stop_state = "stopped"
        self._active_worker = None
        if hasattr(self, "stop_btn"):
            self.stop_btn.setText("⏹ 停止")
            self.stop_btn.setEnabled(False)

    # ---------------- FP-1/FP-2（2026-10-18 firefly 水位线案）----------------
    def _load_data_bounds(self) -> dict:
        """本页任务表的**真实数据止点**（只读 max(time)，带 TTL 缓存）。

        失败一律降级为空 dict → 对应单元格显示「—」，绝不阻断任务页其余列。
        """
        try:
            if getattr(self.mw.db_helper, "is_recovering", False):
                return {}          # 库忙/恢复中：不叠加查询，交由「未知」/「—」与自动重试
            tables = [t.get("table", "") for t in self.tasks if t.get("table")]
            return self.mw.db_helper.get_data_bounds(tables)
        except Exception:
            logger.warning("读取数据止点失败（降级为空）", exc_info=True)
            return {}

    def _load_gate_status(self) -> dict:
        """QFQ 水位门控状态聚合（只读；失败降级为空 → 显示「未知」）。"""
        try:
            if getattr(self.mw.db_helper, "is_recovering", False):
                return {}
            return self.mw.db_helper.get_watermark_gate_status()
        except Exception:
            logger.warning("读取水位门控状态失败（降级为空）", exc_info=True)
            return {}

    @staticmethod
    def _format_data_bound(bounds: dict, table: str) -> tuple[str, str]:
        """返回（显示文本, tooltip）。空表/查询失败 → 「—」+ 具体原因。"""
        info = (bounds or {}).get(table) or {}
        if info.get("max_date"):
            return str(info["max_date"]), (
                f"库内真实数据止点：max(time)={info['max_date']}（{table}）\n"
                f"与「水位线」语义不同：水位线是下次增量起点，落后不代表数据缺失。")
        err = str(info.get("error") or "")
        if err == "invalid_identifier":
            return "—", "表名不合法，未查询"
        if err == "no_time_column":
            return "—", (f"该表无 time 列（如股票分红按 ex_date 存储），"
                         f"不适用「数据止点」口径；请查该表自身日期字段。")
        if err:
            return "—", f"数据止点查询失败：{err}"
        return "—", "库内暂无可读数据（表为空或读取降级）"

    @staticmethod
    def _format_gate_status(gate_status: dict, table: str, freq: str) -> tuple[str, str]:
        """返回（状态标签, tooltip 原因）。

        降级区分（重要）：读不到聚合数据时返回「未知」而不是「正常」——
        否则库忙/恢复期会把"门控保持"误显示成"正常"，正是本案要消除的误导。
        """
        if not gate_status or not gate_status.get("queue"):
            return "未知", "门控状态读取降级（库忙/恢复中），请稍后刷新"
        by_table = (gate_status or {}).get("by_table") or {}
        info = by_table.get((table, freq)) or by_table.get((table, None)) or {}
        label = str(info.get("label") or "正常")
        reason = str(info.get("reason") or "")
        if reason:
            return label, reason
        return label, "水位门控：正常（本表不受 QFQ 协调约束，或门控已通过）"

    def _resolve_watermark_cached(self, wms, source, table, freq) -> tuple[str, str | None]:
        """Return display date and the source row actually used.

        Prefer the configured source. If it has no watermark but a fallback
        source does, use the most recently updated matching row so the GUI does
        not incorrectly display ``\u65e0`` after a successful fallback run.
        """
        try:
            if len(wms) == 0:
                return "\u65e0", None
            matches = wms[(wms["table_name"] == table) & (wms["freq"] == freq)]
            if len(matches) == 0:
                return "\u65e0", None
            exact = matches[matches["source"] == source]
            if len(exact) > 0:
                chosen = exact.iloc[0]
            else:
                if "updated_at" in matches.columns:
                    import pandas as pd
                    ranked = matches.copy()
                    ranked["__wm_updated"] = pd.to_datetime(
                        ranked["updated_at"], errors="coerce")
                    ranked = ranked.sort_values("__wm_updated", ascending=False,
                                                na_position="last")
                    chosen = ranked.iloc[0]
                else:
                    chosen = matches.iloc[0]
            import datetime
            ts = int(chosen["last_date"])
            return (datetime.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d"),
                    str(chosen["source"]))
        except Exception:
            return "?", None

    def _get_watermark_cached(self, wms, source, table, freq) -> str:
        """Backward-compatible date-only wrapper for tests and callers."""
        return self._resolve_watermark_cached(wms, source, table, freq)[0]

    def _get_collector(self):
        """延迟初始化 ResidentCollector（首次执行时创建）"""
        if self.collector is None:
            from quantstudio.pipeline.daemon import ResidentCollector
            ROOT = self.mw.root_path
            self.collector = ResidentCollector.from_configs(
                ROOT / "config" / "profiles" / "mcp_only" / "data_config.json",
                ROOT / "config" / "profiles" / "mcp_only" / "sources_config.json",
                ROOT / "config" / "profiles" / "mcp_only" / "collector_tasks.json",
                ROOT / "config" / "profiles" / "mcp_only" / "alignment_rules.json")
            logger.info("ResidentCollector 初始化完成")
        return self.collector

    # ---------------- 常驻增量拉取开关（v3 subprocess 版）----------------
    def _toggle_daemon(self):
        """切换常驻进程 开/停（基于实际 status 而非内存变量）。"""
        if self._daemon_state in ("starting", "stop_requested", "force_stopping"):
            return  # 过渡态，忽略点击
        # 守卫：重置水印进行中禁止启停（与 MainWindow.toggle_daemon 一致）
        if self.mw._reset_in_progress:
            QMessageBox.warning(self, "操作进行中",
                                f"正在执行重置水印（模式：{self.mw._reset_mode}），"
                                "请等待重置完成后再操作守护进程。")
            return
        # FP-4（2026-10-23 方案 §FP-4）：点击前以**实况**为准，防内存缓存滞后误导
        # （实证症状：daemon 在跑但按钮显示「已停止」，诱导用户重复点启动）。
        if self._daemon_state == "stopped":
            self._sync_daemon_state()
        if self._daemon_state == "running":
            self._stop_daemon()
        else:
            self._start_daemon()

    def _start_daemon(self):
        """启动 daemon 子进程（detached），随后 QTimer 握手轮询 status。"""
        # 已有 daemon 在跑（如用户手动 CLI 启动）→ 不重复启动
        if is_daemon_running():
            QMessageBox.information(
                self, "已在运行",
                "常驻采集进程已在运行（可能是手动 CLI 启动）。如需重启请先停止。")
            self._sync_daemon_state()
            return
        # FP-3（2026-10-23 方案 docs/daemon-gui-start-failure-design-20261023.md）：
        # `daemon_status.json` 是**单源**判据——一旦缺失/损坏（read_daemon_status 返 None），
        # 上面即判 False 而放行启动，子进程随后撞 .daemon.lock 失败退出，用户只看到
        # 「常驻进程启动后立即退出」。此处以**进程表**作第二源交叉校验（只读、不试探锁）。
        try:
            others = find_running_daemon_pids()
        except Exception:
            others = []      # 第二源异常不得阻断启动（第一源已判 False，保持原有可用性）
        if others:
            first = others[0]
            QMessageBox.warning(
                self, "已有常驻进程在运行",
                f"检测到常驻进程正在运行（PID {first['pid']}，启动于 {first['started_at']}），"
                f"但状态文件不可读；请点「刷新」同步显示，或先「停止」再启动。")
            self._sync_daemon_state()
            return
        # FP-5（2026-10-23 方案 §FP-5）：判定为「未拦住」时落一次现场诊断
        # （env QS_GUI_DAEMON_DIAG 控制，默认开；R-2 定谳后转默认关）。
        # 用于回答「当时前置闸为何返回 False」——静态证据不足以定谳。
        try:
            from ..daemon_process import diagnose_start_gate
            diagnose_start_gate(others=[d["pid"] for d in others], note="task_tab._start_daemon")
        except Exception:
            pass  # 诊断不得影响启动路径
        try:
            token, proc = start_daemon_subprocess(self.mw.config_dir)
        except Exception as e:
            QMessageBox.critical(self, "启动失败",
                f"启动常驻进程失败：\n\n{type(e).__name__}: {e}")
            return
        self._daemon_token = token
        self._daemon_proc = proc
        self._daemon_state = "starting"
        self._start_handshake_elapsed = 0
        self._update_daemon_btn()
        self._handshake_timer.start()

    def _on_handshake_tick(self):
        """启动握手 QTimer：每 500ms 检查 status 文件，最长 30s（60 次）。"""
        self._start_handshake_elapsed += 1
        # 子进程已死？
        if self._daemon_proc is not None and self._daemon_proc.poll() is not None:
            self._handshake_timer.stop()
            tail = read_bootstrap_log_tail(self._daemon_token)
            self._daemon_state = "stopped"
            self._daemon_token = None
            self._daemon_proc = None
            self._update_daemon_btn()
            QMessageBox.critical(
                self, "启动失败",
                f"常驻进程启动后立即退出。bootstrap 日志尾部：\n\n{tail[-1500:]}")
            return
        # status 文件出现且 token 匹配？
        status = get_daemon_status()
        if status and status.get("instance_token") == self._daemon_token \
                and status.get("status") == "running":
            self._handshake_timer.stop()
            self._daemon_state = "running"
            self._update_daemon_btn()
            self._set_status_text("🟢 常驻采集进程已启动")
            self._daemon_poll_timer.start()
            return
        # 超时 30s
        if self._start_handshake_elapsed >= 60:
            self._handshake_timer.stop()
            tail = read_bootstrap_log_tail(self._daemon_token)
            self._daemon_state = "stopped"
            self._daemon_token = None
            self._daemon_proc = None
            self._update_daemon_btn()
            QMessageBox.critical(
                self, "启动超时",
                f"30 秒内未收到 daemon 启动握手。bootstrap 日志尾部：\n\n{tail[-1500:]}")

    def _stop_daemon(self):
        """优雅停止：写 stop.request，QTimer 等待 status 消失，60s 超时弹窗。"""
        if not request_graceful_stop(timeout_check_token=self._daemon_token):
            # token 不匹配或 status 不存在 → 可能是手动 CLI 启动的 daemon
            status = get_daemon_status()
            if status is None:
                self._sync_daemon_state()
                return
            # 用 status 里的 token 重新尝试（CLI 启动场景）
            if not request_graceful_stop(timeout_check_token=None):
                QMessageBox.warning(self, "无法停止",
                    "无法发送停止请求（status 文件异常）。可尝试强制停止。")
                return
            self._daemon_token = status.get("instance_token")
        self._daemon_state = "stop_requested"
        self._stop_wait_elapsed = 0
        self._update_daemon_btn()
        self._stop_wait_timer.start()

    def _on_stop_wait_tick(self):
        """停止等待 QTimer：每 2s 检查 status，最长 60s（30 次）。"""
        self._stop_wait_elapsed += 1
        status = get_daemon_status()
        if status is None or not is_daemon_running():
            # daemon 已退出
            self._stop_wait_timer.stop()
            self._daemon_state = "stopped"
            self._daemon_token = None
            self._daemon_proc = None
            self._update_daemon_btn()
            self._set_status_text("🔴 常驻采集进程已停止")
            # FP-4：保留轮询（不 stop），以便发现外部重启
            return
        if self._stop_wait_elapsed >= 30:  # 60s 超时
            self._stop_wait_timer.stop()
            self._prompt_force_kill()

    def _prompt_force_kill(self):
        """60s 超时后弹窗询问是否强制终止。"""
        reply = QMessageBox.warning(
            self, "优雅停止超时",
            "常驻采集进程尚未到达安全退出点，可能正在拉取或写入数据库。\n\n"
            "强制终止可能造成当前批次残留或数据库异常，是否强制终止？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.No:
            # 不撤销 stop.request，继续等待
            self._stop_wait_elapsed = 0
            self._stop_wait_timer.start()
            return
        # 强制路径
        self._daemon_state = "force_stopping"
        self._update_daemon_btn()
        ok, msg = force_kill_daemon()
        if ok:
            self._daemon_state = "stopped"
            self._daemon_token = None
            self._daemon_proc = None
            self._update_daemon_btn()
            self._set_status_text("⚠ 常驻进程已被强制终止")
            # FP-4：保留轮询（不 stop），以便发现外部重启
            # 强制停止后检查 DB 可打开性
            db_ok, db_msg = check_db_openable()
            if not db_ok:
                QMessageBox.warning(self, "数据库检查", db_msg)
        else:
            QMessageBox.warning(self, "强制终止失败", msg)
            self._daemon_state = "stop_requested"
            self._update_daemon_btn()

    def _on_daemon_poll(self):
        """低频状态同步（3s）：daemon 异常退出时按钮自动恢复 stopped。

        S1 去抖（2026-09-14 客户 macOS 案）：身份校验未通过**单次不判死**——
        需连续 N=3 次（3s 轮询 ⇒ ~9s）才终结，防止瞬态误判造成永久脱钩
        （GUI 显示 stopped 而 daemon 持锁 → 全部读空，客户感知产品损坏）。
        期间状态栏可见进度，用户不会误判「没反应」。
        """
        if self._daemon_state == "running":
            if not is_daemon_running():
                streak = getattr(self, "_daemon_death_streak", 0) + 1
                self._daemon_death_streak = streak
                if streak < 3:
                    logger.warning(
                        "[TaskTab] daemon 身份校验未通过（第 %d/3 次），暂不清理，继续观察",
                        streak)
                    self._set_status_text(
                        f"⚠ daemon 身份校验未通过（第 {streak}/3 次），暂不清理，继续观察")
                    return
                logger.warning("[TaskTab] daemon 连续 3 次校验未通过，判定退出，按钮恢复 stopped")
                self._daemon_state = "stopped"
                self._daemon_token = None
                self._daemon_proc = None
                self._update_daemon_btn()
                # FP-4：不再 stop() 定时器——保留轮询以发现外部重启（R-1 自愈）
                self._set_status_text(self._exit_status_text())
            else:
                self._daemon_death_streak = 0
        elif self._daemon_state == "stopped":
            # FP-4（2026-10-23 方案 §FP-4）：stopped 态也探测**外部启动**
            # （CLI 手动启动 / 其他会话 / 计划任务），使按钮 ≤5s 自动同步（A11/A12）。
            # 先用便宜的 status 判据；未命中再枚举进程作第二源（覆盖 status 损坏场景）。
            try:
                alive = is_daemon_running() or bool(find_running_daemon_pids())
            except Exception:
                alive = False   # 探测异常不得改变既有显示（fail-soft）
            if alive:
                # A11 演练实测暴露（2026-10-23）：第二源命中但 status 陈旧/损坏时，
                # 不能依赖 `_sync_daemon_state()`——它**只看 status**，会立刻判回
                # stopped，使自愈失效。故此处以第二源为准直接进入 running 态。
                if not is_daemon_running():
                    st = get_daemon_status() or {}
                    self._daemon_state = "running"
                    self._daemon_token = st.get("instance_token")
                    self._daemon_proc = None
                    self._update_daemon_btn()
                    self._set_status_text(
                        "🟢 检测到外部启动的常驻进程（状态文件不可用），按钮已同步")
                else:
                    self._sync_daemon_state()
                    self._set_status_text("🟢 检测到外部启动的常驻进程，按钮已同步")

    def _exit_status_text(self) -> str:
        """daemon 消失时的文案：区分「因回测停止」与「异常退出」（spec FR-004/009）。

        因回测停止是预期行为，不能被报成故障；留痕件跨界面进程有效（重启后仍可见）。
        """
        try:
            from quantstudio.pipeline.backtest_window import read_stop_flag
            if read_stop_flag() is not None:
                return "⏸ 采集已因回测停止（不会自动重启，需要时请手动开启）"
        except Exception:  # noqa: BLE001  观测失败不得影响状态同步
            pass
        return "⚠ 常驻进程异常退出"

    def _sync_daemon_state(self):
        """从 status 文件同步 daemon 状态（GUI 启动时 + refresh 时）。

        daemon 子进程独立于 GUI，重启 GUI 后通过此函数恢复按钮显示。
        """
        if is_daemon_running():
            self._daemon_state = "running"
            status = get_daemon_status()
            self._daemon_token = status.get("instance_token") if status else None
        else:
            self._daemon_state = "stopped"
            self._daemon_token = None
        self._daemon_proc = None  # GUI 重启后无法持有旧 Popen 句柄
        self._update_daemon_btn()

    def _update_daemon_btn(self):
        """更新开关按钮的显示状态（v3 五态）。"""
        state = self._daemon_state
        if state == "running":
            self.daemon_btn.setText("🟢 进程常驻增量拉取：运行中（点击停止）")
            self.daemon_btn.setEnabled(True)
        elif state == "starting":
            self.daemon_btn.setText("⏳ 正在启动常驻进程...")
            self.daemon_btn.setEnabled(False)
        elif state == "stop_requested":
            self.daemon_btn.setText("⏳ 等待常驻进程安全退出...")
            self.daemon_btn.setEnabled(False)
        elif state == "force_stopping":
            self.daemon_btn.setText("⚠ 正在强制终止...")
            self.daemon_btn.setEnabled(False)
        else:  # stopped
            self.daemon_btn.setText("🔴 进程常驻增量拉取：已停止（点击启动）")
            self.daemon_btn.setEnabled(True)
        # FP-4（2026-10-23 方案 docs/daemon-gui-start-failure-design-20261023.md）：
        # 轮询间隔按状态自适应——running 保持既有 3s；stopped 降为 5s（A11 要求 ≤5s
        # 自愈仍满足，A13 控制开销）。并确保定时器**始终在跑**：此前 stopped 态会
        # stop() 定时器，导致外部启动的实例永不被发现、按钮永久显示「已停止」（R-1）。
        try:
            want = 3000 if state != "stopped" else 5000
            if self._daemon_poll_timer.interval() != want:
                self._daemon_poll_timer.setInterval(want)
            if not self._daemon_poll_timer.isActive():
                self._daemon_poll_timer.start()
        except Exception:  # 初始化早期（timer 未建）不得影响按钮刷新
            pass

    def _run_single(self, task: dict, mode: str, full_btn: PushButton, inc_btn: PushButton):
        """执行单个采集任务（后台 LockedTaskWorker）。
        mode: 'full_range'（全量，读配置日期）/ 'incremental'（增量，水位线→今天）
        full_btn/inc_btn: 两个按钮引用，执行时全局互禁。

        v3 评审 1+2：collector_run.lock 在 worker 线程内 acquire/release，
        from_configs/resolve_source_chain/execute_task 全在 worker 内，
        主线程零 collector 调用（不冻结 GUI、不隐式打开 DuckDB）。
        """
        table = task.get("table", "")
        freq = task.get("freq", "daily")

        # 主线程仅做纯静态检查（不创建 collector、不打开 DB，评审 2）
        # 数据源链可用性检查延后到 worker 内（resolve_source_chain 在锁内）

        if mode == "full_range":
            start = task.get("start_date", "").strip()
            if not start:
                QMessageBox.warning(self, "缺少开始日期",
                    f"全量拉取需要配置 start_date。\n\n"
                    f"请在「配置编辑」标签页为任务 '{task.get('name','?')}' 设置开始日期。")
                return

        # 全局互禁：登记运行态后立即禁用所有任务的按钮（防止用户一次点击多个任务并行拉取）
        task_name = task.get("name", "")
        self._running_tasks[task_name] = mode
        self._set_task_status(task_name, self._get_status_text(task_name, mode))
        self._apply_all_task_buttons_state()

        mode_label = "全量" if mode == "full_range" else "增量"
        self._set_status_text(f"执行中({mode_label}): {task['name']}...")
        # 加载提示弹出（数据采集后台运行中）
        if not hasattr(self, '_collect_tooltip') or self._collect_tooltip is None:
            self._collect_tooltip = StateToolTip(
                f"数据采集进行中({mode_label})", f"正在拉取 {task['name']}...", self)
            self._collect_tooltip.show()
        try:
            # v3：LockedTaskWorker 在线程内持锁、from_configs、execute、close
            worker = LockedTaskWorker(
                task=task, config_dir=self.mw.config_dir, mode=mode,
                run_quality_audit=True, cancel_check=self._stop_predicate)
            worker.progress.connect(self._on_collect_progress)
            worker.finished_ok.connect(lambda res: self._on_task_done(task, True, res))
            worker.finished_err.connect(lambda err: self._on_task_done(task, False, err))
            self.mw.hold_worker(worker)
            self._begin_task_run(worker)
            worker.start()
        except Exception as e:
            logger.exception("启动采集任务失败: %s", task_name)
            self._running_tasks.pop(task_name, None)
            self._set_task_status(task_name, "失败")
            self._apply_all_task_buttons_state()
            self._set_status_text(f"❌ 启动失败: {task_name}")
            QMessageBox.critical(self, "启动失败", f"任务 '{task_name}' 启动失败：\n\n{type(e).__name__}: {e}")

    def _get_source_config(self, source: str) -> dict:
        """从 sources_config.json 读取指定数据源的配置（含 enabled 状态）"""
        try:
            path = self.mw.config_dir / "sources_config.json"
            with path.open("r", encoding="utf-8") as f:
                sc = json.load(f)
            return sc.get("sources", {}).get(source)
        except Exception:
            return None

    def _check_source_supports(self, source: str, table: str, freq: str) -> str:
        """DEPRECATED v3：此方法在主线程调用 _get_collector()，违反评审 2
        （主线程不得隐式 from_configs 打开 DuckDB）。当前无调用方（预检查已移入
        LockedTaskWorker 内部）。保留作回退参考，新代码不应调用。
        """
        try:
            adapter = self._get_collector()._get_adapter(source)
            # 1. 检查表+频率支持
            ok, reason = adapter.supports_task(table, freq)
            if not ok:
                return f"当前配置的数据源 '{source}' 不支持该任务：\n\n{reason}\n\n请在配置编辑中修改 source 字段，更换为支持的数据源。"
            # 2. 检查复权支持（stock_daily/stock_minutes 需要 8 个复权字段）
            if table in ("stock_daily", "stock_minutes") and not adapter.supports_qfq():
                reply = QMessageBox.question(
                    self, "数据源不支持复权",
                    f"数据源 '{source}' 不支持复权价格计算：\n\n"
                    f"  · 该源返回不复权原始价\n"
                    f"  · 8 个复权字段（open_front/close_front 等）将为 NULL\n\n"
                    f"是否仍要继续执行？（复权字段留 NULL）\n"
                    f"如需复权数据，请改用 baostock / tushare / xtquant。",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if reply != QMessageBox.StandardButton.Yes:
                    return f"用户取消：{source} 不支持复权，请更换数据源。"
            return ""
        except Exception as e:
            err_str = str(e)
            # 区分常见的初始化失败原因，给出精准指引
            if "No module named" in err_str or "未安装" in err_str:
                mod_hint = {
                    "xtquant": "xtquant 需安装 miniQMT 客户端，并将 xtquant 库路径加入 PYTHONPATH",
                    "baostock": "baostock 库未安装，请运行 pip install baostock",
                    "akshare": "akshare 库未安装，请运行 pip install akshare",
                    "mootdx": "mootdx 库未安装，请运行 pip install mootdx",
                    "efinance": "efinance 库未安装，请运行 pip install efinance",
                }
                hint = ""
                for mod, h in mod_hint.items():
                    if mod in err_str:
                        hint = h
                        break
                return f"数据源 '{source}' 所需的 Python 库未安装。\n\n{hint}\n\n错误详情：{err_str}"
            elif "login" in err_str.lower() or "登录" in err_str:
                return f"数据源 '{source}' 登录失败：\n\n{e}\n\n请检查凭证配置（token/账号密码）是否正确。"
            else:
                return f"数据源 '{source}' 初始化失败：\n\n{e}\n\n请在配置编辑器中检查该数据源的配置。"

    def _find_task_row(self, task_name: str):
        """根据任务名找表格行号"""
        for i in range(self.task_table.rowCount()):
            item = self.task_table.item(i, 0)
            if item and item.text() == task_name:
                return i
        return None

    def _run_all(self, mode: str = "incremental"):
        """全部执行（v3：单 LockedRunAllWorker 持锁跑完整个队列 + 末尾审计）。

        评审 1：不每任务单独拿锁，防 daemon 插入队列中间。
        mode：'incremental'（增量，水位线→今天）/ 'full_range'（全量，配置日期），
        遍历所有 enabled 任务逐个执行，主线程零 collector 调用。
        全量路径启动前弹确认框（缺 start_date 的任务按框架默认 2018-01-01 起拉）。
        """
        if not self.tasks:
            return
        if self._run_all_active_mode is not None:  # 重入守卫（按钮禁用外的双保险）
            return
        if self._stop_requested:  # L1 批间停止：旗标悬挂时不派发新批次
            return
        mode_label = "全量" if mode == "full_range" else "增量"
        if mode == "full_range":
            missing = [t.get("name", "?") for t in self.tasks
                       if not str(t.get("start_date", "")).strip()]
            msg = (f"即将对 {len(self.tasks)} 个启用任务执行全量拉取\n"
                   f"（按各自配置 start_date~end_date 重拉，忽略水位线），\n"
                   f"耗时与流量远高于增量。")
            if missing:
                msg += ("\n\n以下任务未配置 start_date，"
                        f"将按框架默认 2018-01-01 起拉：\n" + "、".join(missing))
            msg += "\n\n确定继续？"
            reply = QMessageBox.question(
                self, "全部执行（全量）", msg,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if reply != QMessageBox.StandardButton.Yes:
                return  # 无副作用返回：不启动、不改任何按钮态
        self._run_all_active_mode = mode
        # 触发的那颗显示运行文案，另一颗仅禁用（复原由 _reset_run_all_buttons 统一处理）
        active_btn = self.run_btn_for_mode(mode)
        active_btn.setEnabled(False)
        active_btn.setText(f"⏳ 全部执行中（{mode_label}）...")
        # 全量按钮已移除（增量=全量在空表/水位回退下等价），无另一颗需禁用
        # 登记所有任务为运行态（按钮互禁），状态列口径与单任务路径一致
        for t in self.tasks:
            name = t.get("name", "")
            if name:
                self._running_tasks[name] = mode
                self._set_task_status(name, self._get_status_text(name, mode))
        self._apply_all_task_buttons_state()
        # 加载提示
        if not hasattr(self, '_collect_tooltip') or self._collect_tooltip is None:
            self._collect_tooltip = StateToolTip(
                f"全部执行（{mode_label}）进行中",
                f"正在执行 {len(self.tasks)} 个任务...", self)
            self._collect_tooltip.show()
        try:
            worker = LockedRunAllWorker(
                tasks=list(self.tasks), config_dir=self.mw.config_dir,
                mode=mode, cancel_check=self._stop_predicate)
            worker.progress.connect(self._on_collect_progress)
            worker.finished_ok.connect(self._on_run_all_done)
            worker.finished_err.connect(lambda err: self._on_run_all_done(
                {"results": [], "ok_count": 0, "total": 0, "error": err}))
            self.mw.hold_worker(worker)
            self._begin_task_run(worker)
            worker.start()
        except Exception as e:
            logger.exception("全部执行(%s)启动失败: %s", mode_label, e)
            for t in self.tasks:
                self._running_tasks.pop(t.get("name", ""), None)
            self._apply_all_task_buttons_state()
            self._reset_run_all_buttons()
            self._set_status_text(f"❌ 启动失败: {e}")
            QMessageBox.critical(
                self, "启动失败",
                f"全部执行（{mode_label}）启动失败：\n\n{type(e).__name__}: {e}")

    def run_btn_for_mode(self, mode: str):
        """返回批量执行按钮（全量按钮已移除，增量钮唯一）。"""
        return self.run_all_btn

    @staticmethod
    def _qfq_warning_from_result(result: dict) -> tuple[bool, str | None]:
        """Classify QFQ watermark outcomes without treating empty pulls as errors."""
        if not isinstance(result, dict) or not result.get("ok", result.get("task_ok", True)):
            return False, None
        cycle = result.get("qfq_cycle")
        managed = bool(result.get("qfq_managed") or cycle is not None)
        if not managed:
            return False, None
        if cycle is None:
            return True, "missing_qfq_cycle_result"
        status = cycle.get("status")
        committed = int(cycle.get("watermarks_committed", 0) or 0)
        held = int(cycle.get("watermarks_held", 0) or 0)
        if status != "finalized":
            reasons = cycle.get("gate_reasons") or []
            return True, str("; ".join(map(str, reasons))
                             or cycle.get("error") or status
                             or "qfq_gate_not_finalized")
        if held > 0:
            return True, "watermark_held"
        if (result.get("watermark_candidate_created")
                and committed == 0 and held == 0):
            return True, "watermark_candidate_without_terminal_intent"
        return False, None

    def _on_run_all_done(self, result: dict):
        """Finalize run-all and surface per-task QFQ watermark gate outcomes."""
        for t in self.tasks:
            self._running_tasks.pop(t.get("name", ""), None)
        if isinstance(result, dict) and (result.get("stopped") or result.get("cancelled")):
            # L1/L2 停止收口：不再派发后续任务；已停止任务标「已停止」
            for entry in (result.get("results") or []):
                if entry.get("cancelled"):
                    self._set_task_status(entry.get("name", ""), "已停止")
            self._reset_run_all_buttons()
            self._finish_stop("已停止（水位保持，下次续传）")
            self.refresh()
            if hasattr(self, '_collect_tooltip') and self._collect_tooltip:
                self._collect_tooltip.setContent("已停止")
                self._collect_tooltip = None
            return
        ok_count = result.get("ok_count", 0)
        total = result.get("total", 0)
        err = result.get("error")
        # 先取触发模式算标签，再统一复原两钮（_reset_run_all_buttons 会清守卫）
        mode = getattr(self, "_run_all_active_mode", None) or "incremental"
        mode_label = "全量" if mode == "full_range" else "增量"
        entries = result.get("results", []) if isinstance(result, dict) else []
        qfq_warnings = []
        qa_incomplete_names = []   # A6（Phase 1）：数据成功但审计未完整（第三态）
        for entry in entries:
            name = entry.get("name", "?")
            warned, reason = TaskTab._qfq_warning_from_result(entry)
            if entry.get("skipped"):
                self._set_task_status(name, "\u8df3\u8fc7")
            elif not entry.get("ok"):
                self._set_task_status(name, "\u5931\u8d25")
            elif entry.get("audit_global_warn"):
                # D3：数据已写入成功，仅全局段审计告警 ⇒ 第四态（不误判失败、不静默变绿）
                self._set_task_status(name, "\u5b8c\u6210\u00b7\u5168\u5c40\u5ba1\u8ba1\u544a\u8b66")
            elif entry.get("quality_audit_incomplete"):
                # A6（Phase 1，2026-10-31）：数据写入成功但审计未完整 ⇒ 第三态。
                # 不得静默显示「成功」（掩盖审计缺口），也不得显示「失败」（误判数据）。
                self._set_task_status(name, "\u5b8c\u6210\u00b7\u5ba1\u8ba1\u672a\u5b8c\u6210")
                qa_incomplete_names.append(name)
            elif warned:
                self._set_task_status(name, "\u6210\u529f\uff08\u6c34\u4f4d\u95e8\u63a7\u544a\u8b66\uff09")
                qfq_warnings.append((name, reason))
            else:
                self._set_task_status(name, "\u6210\u529f")

        self._reset_run_all_buttons()
        audit_warning = result.get("quality_audit_ok") is False
        # D3（节点⑳ ②审）：四态如实汇总——成功 / 跳过 / 完成·全局审计告警 / 失败；
        # **失败数必须显式出现**，"完成"不得作为主词掩盖部分失败（本次客户事故根因）。
        counts = result.get("counts") or {}
        n_ok = int(counts.get("ok", ok_count))
        n_skip = int(counts.get("skipped", 0))
        n_warn = int(counts.get("audit_global_warn", 0))
        n_fail = int(counts.get("failed", max(0, total - ok_count)))
        failed_names = [e.get("name", "?") for e in entries if not e.get("ok")]
        if err:
            final_text = f"\u274c \u5168\u90e8\u6267\u884c\uff08{mode_label}\uff09\u5931\u8d25: {err}"
            self._set_status_text(final_text)
            QMessageBox.warning(
                self, f"\u5168\u90e8\u6267\u884c\uff08{mode_label}\uff09",
                f"\u6267\u884c\u5931\u8d25\uff1a\n\n{err}")
        elif n_fail > 0:
            parts = [f"\u6210\u529f {n_ok}", f"\u8df3\u8fc7 {n_skip}",
                     f"\u5b8c\u6210\u00b7\u5168\u5c40\u5ba1\u8ba1\u544a\u8b66 {n_warn}",
                     f"\u5931\u8d25 {n_fail}"]
            detail = ""
            if failed_names:
                detail = ("\uff08" + ", ".join(failed_names[:3])
                          + ("\u7b49" if len(failed_names) > 3 else "") + "\uff09")
            final_text = (f"\u26a0 \u5168\u90e8\u6267\u884c\uff08{mode_label}\uff09"
                          f"\u90e8\u5206\u5931\u8d25\uff08" + "\uff0c".join(parts) + f"\uff09{detail}")
            self._set_status_text(final_text)
        elif qfq_warnings or audit_warning or qa_incomplete_names or n_warn:
            parts = [f"\u6210\u529f {n_ok}", f"\u8df3\u8fc7 {n_skip}",
                     f"\u5b8c\u6210\u00b7\u5168\u5c40\u5ba1\u8ba1\u544a\u8b66 {n_warn}"]
            if qfq_warnings:
                details = ", ".join(
                    f"{name}({reason})" if reason else name
                    for name, reason in qfq_warnings)
                parts.append(
                    f"{len(qfq_warnings)} \u4e2a QFQ \u4efb\u52a1\u6c34\u4f4d\u672a\u63d0\u4ea4: {details}")
            if qa_incomplete_names:
                parts.append(
                    f"{len(qa_incomplete_names)} \u4e2a\u4efb\u52a1\u6570\u636e\u5df2\u5199\u5165"
                    "\uff0d\u5ba1\u8ba1\u672a\u5b8c\u6210: "
                    + ", ".join(qa_incomplete_names))
            if audit_warning:
                parts.append("\u5168\u5e93\u8d28\u91cf\u5ba1\u8ba1\u672a\u901a\u8fc7")
            final_text = ("\u26a0 \u5168\u90e8\u6267\u884c\uff08" + mode_label
                          + "\uff09\u5b8c\u6210\uff08" + "\uff1b".join(parts) + "\uff09")
            self._set_status_text(final_text)
        else:
            final_text = (f"\u2705 \u5168\u90e8\u6267\u884c\uff08{mode_label}\uff09"
                          f"\u5b8c\u6210\uff08\u6210\u529f {n_ok}\uff0c\u8df3\u8fc7 {n_skip}\uff09")
            self._set_status_text(final_text)
        if hasattr(self, '_collect_tooltip') and self._collect_tooltip:
            self._collect_tooltip.setContent(final_text)
            self._collect_tooltip = None
        self.refresh()

    def _on_collect_progress(self, msg):
        """采集进度更新（同时更新 status_label + StateToolTip）。

        停止等待期（设计 §8.3）：文案改写为「正在停止…（进度）」——让用户看到
        收口仍在推进（批跑路径即「执行 X (i/N)」= 已收口数），避免误判卡死。
        """
        if self._stop_state == "stop_requested":
            self._stop_state = "stopping"
            self._set_status_text(f"正在停止…（{msg}）")
        else:
            self._set_status_text(msg)
        if hasattr(self, '_collect_tooltip') and self._collect_tooltip:
            self._collect_tooltip.setContent(msg)

    def _on_task_done(self, task: dict, ok: bool, result):
        task_name = task.get("name", "")
        if isinstance(result, TaskCancelled):
            # 结构化取消（不是失败）：水位保持，下次从续传游标起点续拉
            self._running_tasks.pop(task_name, None)
            self._apply_all_task_buttons_state()
            self._set_task_status(task_name, "已停止")
            self._finish_stop("已停止（水位保持，下次续传）")
            self.refresh()
            if hasattr(self, '_collect_tooltip') and self._collect_tooltip:
                self._collect_tooltip.setContent("已停止")
                self._collect_tooltip = None
            return
        audit_warning = (
            ok and isinstance(result, dict)
            and result.get("quality_audit_ran") is True
            and result.get("quality_audit_ok") is False
        )
        qfq_warning, qfq_reason = TaskTab._qfq_warning_from_result(
            result if ok and isinstance(result, dict) else {})
        if ok:
            if audit_warning or qfq_warning:
                logger.warning(
                    f"\u4efb\u52a1 {task_name} \u62c9\u53d6/\u5199\u5e93\u6210\u529f\uff0c"
                    f"\u4f46\u540e\u7f6e\u95e8\u63a7\u6709\u544a\u8b66: {result}")
            else:
                logger.info(f"\u4efb\u52a1 {task_name} \u5b8c\u6210: {result}")
        else:
            logger.error(f"\u4efb\u52a1 {task_name} \u5931\u8d25: {result}")

        warnings = []
        # A6（Phase 1，2026-10-31）：数据成功但审计未完整 ⇒ 第三态（不静默显示成功）。
        qa_incomplete = bool(ok and isinstance(result, dict)
                             and result.get("quality_audit_incomplete"))
        if qfq_warning:
            detail = f" ({qfq_reason})" if qfq_reason else ""
            warnings.append("QFQ \u95e8\u63a7\u672a\u63d0\u4ea4\u6c34\u4f4d\u7ebf" + detail)
        if audit_warning:
            warnings.append("\u5168\u5e93\u8d28\u91cf\u5ba1\u8ba1\u672a\u901a\u8fc7")
        if qa_incomplete:
            warnings.append("\u6570\u636e\u5df2\u5199\u5165\u00b7\u5ba1\u8ba1\u672a\u5b8c\u6210")
        if warnings:
            final_text = f"\u26a0\ufe0f {task_name} \u62c9\u53d6\u6210\u529f\uff1b" + "\uff1b".join(warnings)
            if qfq_warning:
                task_status = "\u6210\u529f\uff08\u6c34\u4f4d\u95e8\u63a7\u544a\u8b66\uff09"
            elif qa_incomplete:
                task_status = "\u5b8c\u6210\u00b7\u5ba1\u8ba1\u672a\u5b8c\u6210"
            else:
                task_status = "\u6210\u529f\uff08\u5ba1\u8ba1\u544a\u8b66\uff09"
        elif ok:
            final_text = f"\u2705 {task_name}"
            task_status = "\u6210\u529f"
        else:
            final_text = f"\u274c {task_name}"
            task_status = "\u5931\u8d25"
        self._set_status_text(final_text)

        self._running_tasks.pop(task_name, None)
        self._set_task_status(task_name, task_status)
        self.refresh()
        if not self._running_tasks and not getattr(self, '_task_queue', None):
            if hasattr(self, '_collect_tooltip') and self._collect_tooltip:
                self._collect_tooltip.setContent(final_text)
                self._collect_tooltip = None

    def _reset_watermark(self):
        """重置水位线（下次全量拉取）。

        P0 约束：
        1. 按 source 过滤 DELETE（动态收集当前可见任务的 source 集合），
           绝对不能全表 DELETE（避免误清其它数据源水位）。
        2. 统一正式库：路径取自当前 config_dir 的 data_config.json（data/quantstudio.db），
           锚定项目根，不随 config_dir 变。
        3. 空库兜底：表不存在 / 库不可开 → 友好提示，不崩。
        4. 守卫：重置进行中或 daemon 运行中禁止（防配置与运行实例冲突）。
        """
        # ---- 守卫 ----
        if self.mw._reset_in_progress:
            QMessageBox.warning(self, "操作进行中",
                                f"正在执行重置水印（模式：{self.mw._reset_mode}），请稍候。")
            return
        if self.mw._daemon_running_in_config(self.mw.config_dir):
            QMessageBox.warning(self, "禁止操作",
                                "采集守护进程正在运行，请先「停止采集」后再重置水位，"
                                "避免造脏数据。")
            return

        reply = QMessageBox.question(
            self, "确认重置水位",
            "将按当前数据源模式可见任务的【源集合】重置水位线，"
            "下次采集从该源全量拉取。确认？\n\n"
            "（仅清除当前模式涉及的源，不影响其它模式水位。）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return

        # ---- 解析统一正式库路径（当前 config_dir 的 data_config.json）----
        try:
            dc = json.loads((self.mw.config_dir / "data_config.json")
                            .read_text(encoding="utf-8"))
            rel = dc.get("path", "data/quantstudio.db")
            db_file = (self.mw.app_root / rel).resolve() if not Path(rel).is_absolute() \
                else Path(rel).resolve()
        except Exception as e:
            QMessageBox.critical(self, "配置读取失败",
                                 f"无法读取 {self.mw.config_dir}/data_config.json：{e}")
            return

        if not db_file.exists():
            QMessageBox.information(self, "空库",
                                    f"数据库文件尚不存在：{db_file}\n"
                                    "首次启动无需重置水位（采集将从全量开始）。")
            return

        # ---- 动态收集 source 集合（仅当前可见任务涉及的源）----
        sources = sorted({t.get("source") for t in self.tasks
                          if t.get("source")})
        if not sources:
            QMessageBox.information(self, "无源", "当前模式无可见采集任务，无需重置。")
            return

        # ---- 执行：按 source 过滤 DELETE（绝不全表）----
        # 3A 写锁（task_tab:882 GUI 重置水印写路径）：操作即持锁；失败弹窗提示持有者（禁止静默）
        try:
            from quantstudio.pipeline.snapshot_lock import acquire_write_lock, WriteLockHeld
            _lk = acquire_write_lock("gui_task_reset", timeout_s=5)
        except WriteLockHeld as e:
            QMessageBox.warning(
                self, "写锁被占用",
                "无法重置水位线：另一写任务正持有写锁。\n{}\n\n"
                "请等待该任务完成后重试。".format(e))
            return
        try:
            import duckdb
            self.mw._reset_in_progress = True
            self.mw._reset_mode = self.mw.current_profile
            self.mw._reset_sources = sources
            self.mw.show_reset_progress("重置水印中", f"正在清除源：{', '.join(sources)}")
            with duckdb.connect(str(db_file), read_only=False) as conn:
                # 空库兜底：表不存在则视为已重置（无需操作）
                tbl = conn.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='main' AND table_name='source_watermark'"
                ).fetchall()
                if not tbl:
                    logger.info("source_watermark 表不存在（空库），无需重置")
                else:
                    for src in sources:
                        conn.execute(
                            "DELETE FROM source_watermark WHERE source = ?", [src])
                    logger.info(f"水位线已重置（按源过滤）: {sources}")
            self.mw._reset_in_progress = False
            self.mw._reset_mode = None
            self.mw._reset_sources = []
            QMessageBox.information(
                self, "重置完成",
                f"已按源重置水位线：{', '.join(sources)}\n下次采集将从该源全量拉取。")
            self.refresh()
        except Exception as e:
            self.mw._reset_in_progress = False
            self.mw._reset_mode = None
            self.mw._reset_sources = []
            logger.error(f"重置水位失败: {e}")
            QMessageBox.critical(self, "重置失败", f"重置水位失败：{e}")
        finally:
            _lk.release()  # 3A 写锁随操作结束释放

    def refresh(self):
        """刷新任务列表（重新从 collector_tasks.json 加载配置 + 水位线 + 批次审计 + 按钮状态）"""
        self._load_tasks()  # 重新从配置文件加载（修复：配置编辑器改 source 后刷新可生效）
        # v3：从 daemon status 文件同步按钮状态（不再依赖内存 daemon_worker）
        if self._daemon_state not in ("starting", "stop_requested", "force_stopping"):
            self._sync_daemon_state()
        else:
            self._update_daemon_btn()
        # 批次审计
        try:
            audits = self.mw.db_helper.query_batch_audit(20)
            self.audit_table.setRowCount(len(audits))
            for i, (_, r) in enumerate(audits.iterrows()):
                self.audit_table.setItem(i, 0, QTableWidgetItem(str(r.get("batch_id",""))))
                self.audit_table.setItem(i, 1, QTableWidgetItem(str(r.get("task_name",""))))
                self.audit_table.setItem(i, 2, QTableWidgetItem(str(r.get("source",""))))
                self.audit_table.setItem(i, 3, QTableWidgetItem(str(r.get("rows_raw",""))))
                self.audit_table.setItem(i, 4, QTableWidgetItem(str(r.get("rows_passed",""))))
                self.audit_table.setItem(i, 5, QTableWidgetItem(str(r.get("rows_written",""))))
                self.audit_table.setItem(i, 6, QTableWidgetItem(str(r.get("status",""))))
        except Exception:
            self.audit_table.setRowCount(0)
