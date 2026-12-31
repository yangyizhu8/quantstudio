"""QMT（迅投 XtQuant）source 路径转换器 —— M2b 架构 D 独立模块（块 1/3）。

依据 ``docs/qmt/inner-api/`` 转写册行级引用实现（07-行情函数.md / 08-交易函数.md /
05-枚举常量.md / 06-系统函数.md），所有产物侧注释均标注行级依据（无标注视为未查）。

架构定位（M2b 架构 D）：
- 独立于 PTrade 侧 ``source_import.SourceConverter``：本模块**禁止** import
  ``quantstudio.strategy_compiler.source_import``（SourceImportResult 等一律不得引用），
  复用面严格限定为：
      from quantstudio.backtest.libs.security_code_rules import normalize_to_qmt
      from quantstudio.strategy_compiler.design_metadata import find_design_for_strategy
- PTrade 转换器零改动；QMT 侧扩展常量独立命名（_QS_QMT_*_EXT），
  严禁触碰 PTrade 侧 _QS_FUNDAMENTALS_EXT 等模板常量。

块 1 范围（已落盘）：
- [x] 模块骨架 + AST 工具族（自 source_import.py:3350-3452 逐字复制）
- [x] QmtSourceResult / QmtAction 结果承载
- [x] 视图 shim 完整实现：context / data / log / g（机制①别名注入式视图）
- [x] QmtSourceConverter 改写链：(e) 编码头 / (d) .SS→.SH 归一 / (f) DENY 剥除 /
      (h) 生命周期映射 / (i) run_daily 时间坍缩登记；注入序组装 + _apply_replacements 多趟改写
- [x] EXT 模板常量：log/context/data/position/order/ashares/trade_days/stock_info/fundamentals

块 2 范围（本文件当前状态，已落盘）：
- [x] 19 件 wrapper 函数体补全：视图扩展（log 补 warning/critical、portfolio 补
      market_value、data 补 high_limit/low_limit/preclose、position 补 enable_amount）+
      history 家族（E1 口径：count+1 取数剔当日 bar）+ 下单 + 财务批式 + 状态三判
      （ST/HALT/DELISTING）+ 池/日历/信息 + 门控实装（_qs_should_run_daily/_after）
- [x] 机制②同名遮蔽接线：14 个 PTrade 原同名产物内定义（_QS_QMT_WRAPPER_ZONE +
      EXT 区 get_position/get_stock_status/current_price），调用点零改动；
      未接线名（get_price）经转换器 warnings 如实登记「运行期不可用」
- [x] 机制③ keyword/位置双形态：get_history 双签名识别（本地 ptrade_api.py:1407-1423
      同款：首参 int → count-first）+ 各 wrapper 形参名与本地签名对齐
- [x] convert_source_qmt() 模块级编排入口（读源 utf-8-sig→gbk 回退、strategy_id
      缺省推导、design_metadata 解析、不写盘——写盘由编排层负责）
- [ ] 块 3（编排层，不在本文件范围）：产物写盘（GBK 物理编码）/ api_portability
      校验挂接 / quick_validate 联动

产物物理编码契约：converted_code 首行为 ``#coding:gbk``，落盘时写出方（块 3 / orchestrator）
必须以 GBK 物理编码写出（见 QS_QMT_PRODUCT_PHYSICAL_ENCODING），首行声明与物理编码一致。
"""

from __future__ import annotations

import ast
import io
import re
import textwrap
import tokenize
from dataclasses import asdict, dataclass
from pathlib import Path

from quantstudio.backtest.libs.security_code_rules import normalize_to_qmt
from quantstudio.strategy_compiler.design_metadata import find_design_for_strategy

__all__ = [
    "QS_QMT_PRODUCT_PHYSICAL_ENCODING",
    "QmtAction",
    "QmtSourceResult",
    "QmtSourceConverter",
    "convert_source_qmt",
]

QS_QMT_PRODUCT_PHYSICAL_ENCODING = "gbk"

_QS_QMT_MODULE_VERSION = "M2b-block2-rev1"


# ============================================================================
# QMT 行为差异声明（DEAL-07 §4.1，2026-10-24 落地）—— 纯声明面（documentation-grade）
#   内容：portability_rules.BEHAVIOR_WARN_RULES 八条 WARN 规则的 ID + 差异一句话；
#   用途：供文档/人工复核/CI linter 引用（"该版本转换面已知行为差异清单"）。
#   边界（写死，防误用）：
#   - 本常量**不参与产物渲染**（_assemble 不消费），改它不影响任何产物；
#   - **不在 _QMT_HASH_SCOPE 契约哈希面内**（scripts/check_fund_matrix.py），
#     新增/修改本区不触发 qmt_wrapper_hash 追认；
#   - 规则**实现唯一来源**是 quantstudio/strategy_compiler/portability_rules.py
#     的 scan_behavior_warns/BEHAVIOR_WARN_RULES——本表为其人工镜像，为守本模块
#     「复用面严格限定」（docstring 架构定位）不 import，两处须同步维护；
#   - 全部为 WARN 级提示，零 BLOCK（不构成转换门禁）。
# ============================================================================
QMT_BEHAVIOR_DIFF_DECLS: tuple[tuple[str, str], ...] = (
    ("QMT-POS-FIELD-UNIMPL",
     "POS 7 缺口字段本地 Position 未实现（PTrade 有，registry 已裁接受）"),
    ("QMT-FEE-COMMISSION-TRI",
     "QMT 面板佣金三项分设，本地单一费率须三项同值映射（FEE-02）"),
    ("QMT-FEE-STAMP-BUY",
     "本地印花仅卖出，QMT 买入印花税必须置 0（FEE-03）"),
    ("QMT-FEE-TRANSFER-ALIAS",
     "过户费本地有公式、QMT 回测恒 0 且面板无专名（FEE-04）"),
    ("QMT-DAT-NULL-TRIPLE",
     "字符串字段空串≠None / 持仓零视图恒真，判空形态双端不同（QD-0008/0009）"),
    ("QMT-CODE-FORM-MASK",
     "码形态 .SS(本地)↔.SH(QMT) 跨端静默 miss；混用后缀码与裸码同险（QD-0009）"),
    ("QMT-FEE-STAMP-PERIOD",
     "跨 2023-08-28 印花切换日：本地分期间封顶 0.0005 vs QMT 单一费率（QD-0010）"),
    ("QMT-LIMIT-BOARD-FIDELITY",
     "本地涨跌停拒单 vs QMT 回测不拦封板（QMCH-02），check_limit 依赖策略双端分歧"),
)


# ============================================================================
# AST 工具族 —— 自 source_import.py:3350-3452 逐字复制（不得改动其逻辑）。
# 其依赖常量 LOCAL_ONLY_PASSTHROUGH_BLOCK 的原文定义不在授权行号区间（3350-3459）内，
# 且 PTrade 侧 curated 清单不适用于 QMT 目标——QMT 侧以空集起底（引用级拦截零误杀）。
# 块2 任务书（19 件清单）未含 QMT curated 清单填充 → 维持空集，如实登记为待定项
# （块3/编排层按 QMT 侧平台差异清单另行立项，不静默默认无差异）。
# ============================================================================
LOCAL_ONLY_PASSTHROUGH_BLOCK: set[str] = set()


def _line_of(node: ast.AST) -> int:
    return int(getattr(node, "lineno", 1))


def _analyze_aliases(tree: ast.AST) -> dict[str, str]:
    """H3：构建 import 别名映射（别名 → 原名）。"""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    aliases[a.asname] = a.name
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.asname:
                    aliases[a.asname] = a.name
    return aliases


def _collect_defined_names(tree: ast.AST) -> set[str]:
    """收集源码内全部绑定名（2026-09-08 转换门禁通用 else 的排除集来源，终审补强 1 完整配方）。

    配方：
    - FunctionDef / AsyncFunctionDef / ClassDef 名；
    - Import/ImportFrom 绑定：asname 或原名（点号导入无 asname 时取首段，import os.path → os）；
    - 全部 Store 上下文的 ast.Name（一网打尽 Assign/For/With/walrus/except-as/推导式绑定目标）；
    - 全部 ast.arg 形参名（含 lambda、*args/**kwargs）。

    设计取舍：收集为全局集合、不做 per-scope 精确化——过近似（宁多排不误杀）是
    转换门禁的正确方向（宁让个别未定义名漏过通用 else，也不误杀合法源码定义名）。
    """
    defined: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                defined.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                defined.add(a.asname or a.name)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            defined.add(node.id)
    return defined


def _collect_local_only_refs(tree: ast.AST, aliases: dict[str, str]) -> list[ast.AST]:
    """收集本地专用 API 的全部 Load 上下文引用（终审补强 2 引用级拦截）。

    不限 Call func 位置：调用/别名赋值（f = get_index_day_bar）/传参（df.apply(get_index_day_bar)）
    任一引用形态均捕获——平台不存在的名字任何引用都通向 NameError，对 curated 集合
    引用级拦截无误杀面。经别名归一化匹配（H3）。
    """
    refs: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            name = aliases.get(node.id, node.id)
            if name in LOCAL_ONLY_PASSTHROUGH_BLOCK:
                refs.append(node)
    return refs


def _else_block_excluded(defined_names: set[str]) -> set[str]:
    """通用 else BLOCK 的排除集：Python builtins ∪ 源码定义名（含 import/赋值/形参）。"""
    import builtins
    return set(dir(builtins)) | defined_names


def _apply_replacements(src: str, replacements: list[tuple[int, int, int, int, str]]) -> str:
    """按 (start_line, start_col, end_line, end_col, new_text)（1-based 行号、0-based 列）
    从后往前应用替换，避免行号/偏移漂移。"""
    if not replacements:
        return src
    lines = src.splitlines(keepends=True)
    offsets: list[int] = []
    pos = 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln)

    def abs_pos(line: int, col: int) -> int:
        return offsets[line - 1] + col

    ordered = sorted(replacements, key=lambda r: -abs_pos(r[0], r[1]))
    for sl, sc, el, ec, new in ordered:
        s, e = abs_pos(sl, sc), abs_pos(el, ec)
        src = src[:s] + new + src[e:]
    return src


def _is_bare_expr_stmt(node: ast.AST, tree: ast.AST) -> bool:
    """该 Call 节点是否直接作为裸表达式语句（档 1 判定）。"""
    parent = None
    for n in ast.walk(tree):
        for child in ast.iter_child_nodes(n):
            if child is node:
                parent = n
                break
        if parent is not None:
            break
    return isinstance(parent, ast.Expr)


# ============================================================================
# 结果承载（与 PTrade 侧 SourceImportResult 同构，独立定义、零引用）
# ============================================================================


@dataclass
class QmtAction:
    """转换动作审计记录（轻量）。"""

    action_type: str
    rule_id: str
    api_name: str
    line: int
    severity: str
    message: str


@dataclass
class QmtSourceResult:
    """QMT source 转换结果（字段与 PTrade 侧 SourceImportResult 同构）。"""

    converted_code: str
    errors: list[str]
    warnings: list[str]
    actions: list
    design_metadata_resolution: dict | None = None


# ============================================================================
# QMT 扩展常量（独立；严禁触碰 PTrade 侧 _QS_FUNDAMENTALS_EXT 等模板常量）
# 每件 EXT 串内含行级依据注释（docs/qmt/inner-api/）。
# ============================================================================

# ---- log 视图（机制①：模块级名字 log，别名注入式视图）------------------------
_QS_QMT_LOG_EXT = '''
# ---- QS-QMT log view shim（机制①别名注入式视图）----------------------------
# PTrade 侧 log.info/warn/error → QMT 内置 Python 无注入 log 对象，统一 print 前缀化。
# （print 为 Python 内建，无平台文档依赖）


class _QmtLogView(object):
    """PTrade log 语义子集：debug / info / warning(warn) / error / critical。"""

    def info(self, msg):
        print('[QS-QMT log.info] %s' % (msg,))

    def warn(self, msg):
        print('[QS-QMT log.warn] %s' % (msg,))

    def warning(self, msg):
        print('[QS-QMT log.warning] %s' % (msg,))

    def error(self, msg):
        print('[QS-QMT log.error] %s' % (msg,))

    def critical(self, msg):
        print('[QS-QMT log.critical] %s' % (msg,))

    def debug(self, msg):
        print('[QS-QMT log.debug] %s' % (msg,))


def _qs_log_view():
    return _QmtLogView()


# ---- D-24 进度审计行（漏斗取数层可观测性）------------------------------------
# 设计依据：docs/qmt-progress-audit-design.md v1.2 §4.2（六步流水线②审计两轮闭环）。
# 判型＝新增检测型：只 print，不改任何既有返回值/计数/调用顺序/分支语义。
# 动机：首个 bar 的漏斗取数（≈14000 次逐只 API 调用）全程静默，用户无法区分
#       「在计算」与「已死锁」（2026-10-12 16:34 实测两行日志后长时间无输出）。
_QS_QMT_PROGRESS_EVERY = 500


def _qs_progress_start():
    """批次起算点（D-24）。局部 import：产物头部仅 import pandas
    （_QS_QMT_MODULE_HEADER），不得依赖模块级 time——与本模块 re/datetime
    既有局部 import 纪律同款。失败返回 None（elapsed 记 0.0，不抛）。"""
    try:
        import time as _qs_t
        return _qs_t.time()
    except Exception:
        return None


def _qs_progress(func, done, total, t0=None, phase='tick', extra=None):
    """批次进度审计行（D-24）：仅 total >= 阈值时按固定步长打印，防刷屏。

    行形态（七字段契约）：
      QS_QMT_PROGRESS func=<name> done=<n>/<total> pct=<p> elapsed=<s> phase=<tick|begin|end>[ extra=...]
    节流（用户裁定）：固定步长 500；批 <500 全静默（小批刷屏风险 > 可见性价值）；
    done==total 收尾恒打印（总量非 500 整数倍亦可观测批次结束）。
    零行为影响：只 print，无返回值。
    """
    if not total or total < _QS_QMT_PROGRESS_EVERY:
        return
    if phase == 'tick' and done % _QS_QMT_PROGRESS_EVERY and done != total:
        return
    elapsed = 0.0
    try:
        import time as _qs_t
        # t0 须为有效正时间戳（_qs_progress_start() 的返回值）；0/负数视为无效 →
        # 记 0.0，避免把 epoch 零点误算成天文数字 elapsed（如 1791806094.2s）误导判读。
        if t0 is not None and t0 > 0:
            elapsed = _qs_t.time() - t0
    except Exception:
        elapsed = 0.0
    line = ('QS_QMT_PROGRESS func=%s done=%d/%d pct=%.1f elapsed=%.1fs phase=%s'
            % (func, done, total, 100.0 * done / float(total), elapsed, phase))
    if extra:
        line += ' extra=%s' % (extra,)
    print(line)
'''

# ---- context 视图 + C 捕获底座（机制①；_qs_pick_ctx 为机制② wrapper 的 C 捕获源）---- [SDD-SYNC: v1.0.5 SPEC-CONV-QMT-VIEW-001 SPEC-CONV-FILTER-BATCH-001 SPEC-CONV-FILTER-ONLY-001]
_QS_QMT_CONTEXT_VIEW_EXT = '''
# ---- QS-QMT context view shim（机制①别名注入式视图）------------------------
# PTrade context → QMT ContextInfo 视图：portfolio 经持仓明细实现（行级依据见
# _QS_QMT_POSITION_EXT）；未显式映射属性经 __getattr__ 透传 C（不发明语义）。
# 行级依据（docs/qmt/inner-api/07-行情函数.md）：
#   C.get_market_data_ex(['close'], [code], period='1d', count=1, dividend_type='none')
#     :81/:96；dividend_type 枚举 :122（'front' 前复权 / 'none' 不复权——市值用不复权价）。


def _qs_pick_ctx(C):
    """机制②的 C 捕获源：显式传参优先，否则取模块级别名 g（init/handlebar 内刷新）。"""
    if C is not None:
        return C
    if g is None:
        raise RuntimeError('QS-QMT: ContextInfo 尚未注入（init/handlebar 执行前调用了 wrapper）')
    return g


def _qs_snap_kwargs(C):
    """快照类取数锚定（D-1 配套，2026-10-10）：count=1=全局最新一根，回测语境
    构成未来函数。改窗口（end=当前 bar 当日、start=回退 10 自然日，消费端
    tail(1)）——实盘语境 end=今日、回测语境 end=回测当日，两语境统一正确。
    timetag 不可得（异常语境）→ 回退 count=1（原实盘语义，fail-safe）。"""
    try:
        import datetime as _qs_dtg
        ts = C.get_bar_timetag(C.barpos)
        end_dt = _qs_dtg.datetime.fromtimestamp(ts / 1000.0)
        start_dt = end_dt - _qs_dtg.timedelta(days=10)
        return {'start_time': start_dt.strftime('%Y%m%d'),
                'end_time': end_dt.strftime('%Y%m%d')}
    except Exception:
        return {'count': 1}


class _QmtPortfolioView(object):
    """组合视图（PTrade portfolio 语义子集）。

    cash / positions / positions_value / total_value；持仓侧字段行级依据见
    _QS_QMT_POSITION_EXT（08-交易函数.md:583/:648/:649）。
    资金侧 ACCOUNT 明细字段未入本次行级索引 →【M5 实测项】。
    """

    def __init__(self, C):
        object.__setattr__(self, '_qs_C', C)

    def _last_close(self, code):
        try:
            mkt = self._qs_C.get_market_data_ex(['close'], [code], period='1d', **_qs_snap_kwargs(self._qs_C),
                                                dividend_type='none')
            df = mkt.get(code) if isinstance(mkt, dict) else None
            if df is not None and len(df) > 0:
                return float(df.iloc[-1]['close'])
        except Exception:
            pass
        return None

    @property
    def cash(self):
        # D-18 修复（2026-10-11）：实盘链字段名实测修正——ACCOUNT 明细可用
        # 金额字段为 m_dAvailable（08-交易函数.md:655 示例；v1 假设的 m_dCash
        # 不存在于 04-数据结构 ACCOUNT 字段表）。
        try:
            acc = get_trade_detail_data(getattr(self._qs_C, 'accountID', ''), 'STOCK', 'ACCOUNT')
            for a in acc or []:
                v = getattr(a, 'm_dAvailable', None)
                if v is not None:
                    return float(v)
        except Exception:
            pass
        # D-18 修复：回测语境无柜台查询通道（C.accountID 探针 v1 实证不存在；
        # 模块级 account 变量探针 v2 实证 NOGLOBAL；get_trade_detail_data 存在
        # 但无账号可查）——C.capital 回测初始资金（03-变量约定.md:168-186，
        # 探针 v1 实证存在，默认 1000000）推导近似：cash = capital - 持仓市值。
        cap = getattr(self._qs_C, 'capital', None)
        if cap is not None:
            try:
                return max(float(cap) - self.positions_value, 0.0)
            except Exception:
                pass
        return 0.0

    @property
    def positions(self):
        return _qs_get_positions(self._qs_C)

    @property
    def positions_value(self):
        total = 0.0
        for code, pos in list(self.positions.items()):
            close = self._last_close(code)
            if close is not None:
                total += pos.amount * close
        return total

    @property
    def total_value(self):
        return self.cash + self.positions_value

    @property
    def market_value(self):
        return self.positions_value  # PTrade portfolio.market_value 别名（持仓市值）

    # T2 统一修复（v1.0.5）：补齐 PTrade portfolio 只读别名，不新增独立语义
    # portfolio_value → total_value；available_cash → cash
    @property
    def portfolio_value(self):
        """PTrade portfolio.portfolio_value 标准别名（等同 total_value）。"""
        return self.total_value

    @property
    def available_cash(self):
        """可用资金别名（与 cash 同源，不独立取值）。"""
        return self.cash

    def __getattr__(self, name):
        # getattr 回退链：未映射属性显式 None（getattr(portfolio,'x',默认) 不抛错，
        # 不发明语义）
        return None


class _QmtContextView(object):
    """PTrade context → ContextInfo 视图（机制①）。

    显式映射：portfolio；current_dt / previous_date 由 get_bar_timetag 推导
    （M5 批2 实测落锤：bar_date / pre_bar_date 属性不存在，D-10；timetag 为
    北京午夜锚定毫秒 int，M5-13）。其余属性 __getattr__ 透传 C。
    """

    def __init__(self, C):
        object.__setattr__(self, '_qs_C', C)

    @property
    def portfolio(self):
        return _QmtPortfolioView(self._qs_C)

    @property
    def current_dt(self):
        # M5 批2 实测落锤：C.bar_date 不存在（getattr→None→daily_logic strftime 崩溃，
        # 证据 docs/evidence/qmt-m5-batch2-probe-20261010.md D-10）。
        # 改由 get_bar_timetag(barpos)（M5-13 实测：北京午夜锚定毫秒 int）推导 bar 时点
        # datetime；消费面为日期级（strftime/.date()/isocalendar/日期算术），
        # 本地时区=北京时间（QMT 国内交易端前提，方案 §2.1 登记）。
        import datetime as _qs_dtc
        try:
            ts = self._qs_C.get_bar_timetag(self._qs_C.barpos)
            return _qs_dtc.datetime.fromtimestamp(ts / 1000.0)
        except Exception as _qs_exc:
            print('QS_QMT_CONTEXT_DT_UNAVAILABLE: %r' % (_qs_exc,))
            return None

    @property
    def previous_date(self):
        # M5 实测：pre_bar_date 不存在；用 barpos-1 的 timetag 推导前一交易 bar 时点。
        # 首 bar（barpos<=0）→ None：QMT 侧边界语义差（PTrade 侧首日形态未核实，
        # 不声称一致）；六产物策略主体现无消费（潜伏机制修复）。
        import datetime as _qs_dtp
        try:
            bp = self._qs_C.barpos
            if bp is None or bp <= 0:
                return None
            ts = self._qs_C.get_bar_timetag(bp - 1)
            return _qs_dtp.datetime.fromtimestamp(ts / 1000.0)
        except Exception as _qs_exc:
            print('QS_QMT_CONTEXT_DT_UNAVAILABLE: %r' % (_qs_exc,))
            return None

    @property
    def portfolio_value(self):
        return self.portfolio.total_value  # PTrade context.portfolio_value 别名

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, '_qs_C'), name)


def _qs_context_view(C):
    return _QmtContextView(C)
'''

# ---- data 视图（机制①；E1 铁律：仅限执行层判断）------------------------------
_QS_QMT_DATA_VIEW_EXT = '''
# ---- QS-QMT data view shim（机制①别名注入式视图）---------------------------
# PTrade data[code] 当日快照 → QMT 最新一根日 bar（count=1，不复权）。
# 行级依据（docs/qmt/inner-api/07-行情函数.md）：
#   C.get_market_data_ex(...) :81/:96；dividend_type 枚举 :122（'front' 前复权 / 'none' 不复权）。
# 【E1 铁律（AGENTS.md 2026-09-22）】data[code] 当日 raw 快照仅限执行层判断（涨跌停/停牌），
# 不得作为信号输入——信号价格一律来自 get_history(..., fq='pre', include=False) 的 D-1
# 口径（块 2 _qs_get_history wrapper 落地）。


class _QmtDataBar(object):
    """单标的数据视图（PTrade UnitData 语义子集）。

    行情字段 last_price/open/high/low/close/volume ← get_market_data_ex
    （07:81/:96；dividend_type 枚举 :122，快照用不复权）；
    昨收与涨跌停 ← get_instrument_detail 快照：PreClose(:2490)、UpStopPrice(:2492)、
    DownStopPrice(:2493)——QMT 无 bar 内涨跌停字段，快照口径（盘中静态值）→【M5 实测项】。
    """

    _FIELDS = ('open', 'high', 'low', 'close', 'volume')

    def __init__(self, C, code):
        vals = {}
        try:
            mkt = C.get_market_data_ex(list(self._FIELDS), [code], period='1d', **_qs_snap_kwargs(C),
                                       dividend_type='none')
            df = mkt.get(code) if isinstance(mkt, dict) else None
            if df is not None and len(df) > 0:
                last = df.iloc[-1]
                for k in self._FIELDS:
                    # D-16a 修复（2026-10-11）：QMT volume=手（04-数据结构.md:24），
                    # 本地/PTrade 语义=股——快照口径层同步 ×100（与 _qs_fetch_bars 一致）
                    vals[k] = float(last[k]) * (100.0 if k == 'volume' else 1.0)
        except Exception:
            vals = {}
        det = _qs_instr_detail(code, C)  # D-30 快照层：非 None 即冻结值（跳过 live）
        if det is None:
            try:
                det = C.get_instrument_detail(code) or {}  # M5-8 实测签名：单位置参数（iscomplete 非位置参，3 参 TypeError）
            except Exception:
                det = {}
        vals['preclose'] = det.get('PreClose')        # :2490
        vals['high_limit'] = det.get('UpStopPrice')   # :2492
        vals['low_limit'] = det.get('DownStopPrice')  # :2493
        object.__setattr__(self, '_code', code)
        object.__setattr__(self, '_vals', vals)

    @property
    def code(self):
        return self._code

    @property
    def open(self):
        return self._vals.get('open')

    @property
    def high(self):
        return self._vals.get('high')

    @property
    def low(self):
        return self._vals.get('low')

    @property
    def close(self):
        return self._vals.get('close')

    @property
    def volume(self):
        return self._vals.get('volume')

    @property
    def last_price(self):
        return self._vals.get('close')

    @property
    def preclose(self):
        return self._vals.get('preclose')  # PreClose :2490

    @property
    def high_limit(self):
        return self._vals.get('high_limit')  # UpStopPrice :2492

    @property
    def low_limit(self):
        return self._vals.get('low_limit')  # DownStopPrice :2493

    def __getattr__(self, name):
        return None  # 未映射字段显式 None（不抛错，不发明语义）


class _QmtDataView(object):
    """PTrade data 参数视图：data[code] → _QmtDataBar。

    _qs_C 经 __init__ 持有——data 作形参传给 helper 函数后仍可继续索引
    （视图对象自包含，不依赖调用点局部名）。
    """

    def __init__(self, C):
        object.__setattr__(self, '_qs_C', C)

    def __getitem__(self, code):
        return _QmtDataBar(self._qs_C, code)


def _qs_data_view(C):
    return _QmtDataView(C)
'''

# ---- history 取数（E1 铁律口径；机制② get_history/get_history_batch 底座）------
_QS_QMT_HISTORY_EXT = '''
# ---- QS-QMT history 取数（E1 铁律口径）---------------------------------------
# 行级依据（docs/qmt/inner-api/07-行情函数.md）：
#   C.get_market_data_ex(field_list, stock_list, period='1d', count=N,
#                        dividend_type=...) :81/:96；dividend_type 枚举 :122
#   （'front' 前复权 / 'none' 不复权；'back' 后复权在枚举表内 →【M5 实测项】）。
# 【E1 铁律（AGENTS.md 2026-09-22）】执行日以 include=False 读取前一交易日（D-1）
#   日线——QMT 侧实现 = count+1 根取数后剔最末根（当日 bar，对齐 source_import.py
#   侧 count>=2 取 [-2] 惯例），取数 API 口径层恒不返回当前回调所在交易日日线。
#   「handlebar 语境 get_market_data_ex 最末根为当日 bar」→【M5 实测项】。
# 字段别名映射（对齐本地 ptrade_api.py:1441 field_map）：money→amount、price→close、
#   factor→pctChg、preclose→preClose；pctChg/preClose 在 get_market_data_ex 的
#   可用性未入行级索引 →【M5 实测项】（缺列时不在 wrapper 内发明合成语义）。

_QS_QMT_FQ_MAP = {
    # fq → dividend_type（07:122；'post'→'back' 与 'none' 透传 →【M5 实测项】）
    'pre': 'front',
    'post': 'back',
    None: 'none',
    '': 'none',
    'none': 'none',
}


def _qs_norm_history_fields(fields):
    """字段请求归一：None→['close']；str→list；本地别名映射（ptrade_api.py:1441 同款）。"""
    if fields is None:
        return ['close']
    if isinstance(fields, str):
        fields = [fields]
    alias = {'money': 'amount', 'amount': 'amount', 'price': 'close',
             'factor': 'pctChg', 'pctChg': 'pctChg',
             'preclose': 'preClose', 'is_open': 'volume'}
    return [alias.get(f, f) for f in fields]


# ---- QFQ 因子快照层·嵌入式（qfq factor snapshot embedded，2026-11-08）----------
# 设计：docs/qmt-adjust-basis-align-design-20261106.md §二（甲案：QMT 侧向本地
# 对齐）；V0 探测：docs/evidence/qmt-qfq-snapshot-probe-20261106.md（快照源 =
# stock_daily 的 *_front_ratio 物化列；qfq_aux.db 不在取数路径，弃用）。
# 动机：QMT dividend_type='front' 的除权事件集/累积因子与本地不同源（C2 价格
# 层分叉；V0-4 同段因子差 0.45% = 实测远端偏差）——改为取不复权原始价（'none'）
# 后按本地比率跳变点换算 P_adj(t) = P_raw(t) * F(t) / F(base)（F 为快照中 <= t
# 的最后跳变值），数学上必然复现本地 front 值；无跳变记录的 code 比率恒 1.0
# （值不变，零扰动）。
# 沿革：R331 文件版（运行期读 JSON 快照文件）真机证伪——QMT 沙箱
# PermissionError 禁一切策略级文件读取 -> 本版改嵌入式：数据常量在转换期由
# QmtSourceConverter.convert(qfq_embed=<emit-py 路径>) 注入产物源码（产出：
# scripts/export_qfq_factor_snapshot.py --emit-py），运行期零文件 IO。
# 三态（常量在位判，契约仿 D-30 而非其文件形态）：两常量缺省 -> absent（回退
# dividend_type='front'，行为与今日一致）；在位但结构校验失败 -> broken（带
# 原因，同样回退）；全过 -> embedded。禁用 = 重转产物不传 qfq_embed（常量即不
# 在产物内）；刷新 = 重跑导出脚本 + 重转产物（三态缓存下运行中不可变）。
# 【实盘风险】同 D-30：wrapper 无语境判别能力——embedded 即任何语境消费（含
# 同机 QMT 实盘运行）：实盘产物不得携带嵌入常量（重转不传 qfq_embed 即消）。
# 【可复现性铁律】本层一切常量与日志字符串禁任何转换时刻戳字段——同一导出
# 数据+同一配置 => 产物字节级一致；观测性锚 = n+base 两值。

# 嵌入区定位标记：convert(qfq_embed=...) 把 emit-py 常量源文本（DATA/META 两条
# 模块级赋值）原样替换本行；不注入（默认）保持注释形态 -> 运行期 absent 态。
# @@QS_QMT_EPS_SNAP_EMBED@@
# ---- EPS 嵌入式快照层（QD-2026-0023-E1，2026-11-10）---------------------------
# 背景：QMT 侧 EPS 面板（PERSHAREINDEX.s_fa_eps_basic）由平台实时供数，比本地采集库
#   新一个季度（实证 002568：QMT m_timetag=2026-06-29 / m_anntime=2026-08-04 /
#   s_fa_eps_basic=0.46，而本地最新报告期仅到 2026-03-31）=> 选股因子偏离。
#   本层以「本地导出的 EPS 快照」覆盖面板值，使两侧同源（与 QFQ 嵌入式快照同构：
#   运行期零文件 IO、可复现、三态 fail-loud）。
# 产物形态（scripts/export_eps_snapshot.py --emit-py 产出；体积 > 1.5MB 用压缩形态）：
#   _QS_QMT_EPS_SNAP_META = {'enabled': True, 'base': 20260801, 'since': 20150101, 'n': 5206}
#   _QS_QMT_EPS_SNAP_DATA = {'002568': [[end_d8, ann_d8, eps], ...], ...}   # 明文
#   _QS_QMT_EPS_SNAP_ZB64 = '<base64(zlib(utf8(json)))>'                   # 压缩
# PIT 口径：ann_d8 <= D-1 取最近一期；d8 换算一律北京墙钟（固定 +8）——库内 end_date /
#   ann_date 的毫秒 epoch 均为**北京午夜锚**，按 UTC 换算会使全库 d8 早一天（导出端已由
#   T9 回归守卫；消费端同样必须 +8）。
# 纪律：策略源码零改动（铁律 07）；本层只做「读常量 -> 取值」纯函数，不改取数时机。
_QS_QMT_EPS_STATE = None


def _qs_eps_d8(ms):
    """毫秒 epoch -> YYYYMMDD 整数；北京午夜锚（固定 +8），异常返回 None。"""
    try:
        v = int(ms)
    except Exception:
        return None
    if v <= 0:
        return None
    try:
        return int(_qs_dt.datetime.utcfromtimestamp(v / 1000.0 + 28800.0)
                   .strftime('%Y%m%d'))
    except Exception:
        return None


def _qs_eps_snap_state():
    """EPS 嵌入式快照三态探测（embedded/absent/broken）+ 单次缓存。

    判据（常量在位判，运行期零文件 IO）：META 与 DATA（或压缩形态 ZB64）均不在
    globals => absent；在位但校验失败（DATA 缺/非 dict/空、META 缺/非 dict、enabled
    非真、base 非 YYYYMMDD 量级、三元组不可数值化）=> broken（带原因）；全过 =>
    embedded（records 按 ann_d8 升序）。态首印审计行恰一次（absent/broken 必打 =
    fail-loud，静默回退会让下一轮对照误判「差异已消除」；embedded 观测锚只有 n+base，
    禁时间戳——可复现性铁律）：
      QS_QMT_EPS_SNAP embedded n=<标的数> base=<YYYYMMDD> mode=<plain|zlib>
      QS_QMT_EPS_SNAP absent
      QS_QMT_EPS_SNAP broken <原因>
    """
    global _QS_QMT_EPS_STATE
    if _QS_QMT_EPS_STATE is not None:
        return _QS_QMT_EPS_STATE
    st = {'state': 'absent', 'reason': 'no embedded constants', 'base8': 0,
          'records': None, 'n': 0, 'mode': 'plain'}
    meta = globals().get('_QS_QMT_EPS_SNAP_META')
    data = globals().get('_QS_QMT_EPS_SNAP_DATA')
    zb64 = globals().get('_QS_QMT_EPS_SNAP_ZB64')
    if meta is None and data is None and zb64 is None:
        print('QS_QMT_EPS_SNAP absent')
        _QS_QMT_EPS_STATE = st
        return st
    st['state'] = 'broken'
    if meta is None or not isinstance(meta, dict):
        st['reason'] = 'SNAP_META missing or not dict'
    elif not meta.get('enabled'):
        st['reason'] = 'SNAP_META enabled not true'
    else:
        try:
            base8 = int(meta.get('base'))
        except Exception:
            base8 = 0
        if not (19900101 <= base8 <= 20991231):
            st['reason'] = 'SNAP_META base invalid'
        else:
            st['base8'] = base8
            try:
                if data is None and zb64:
                    import base64 as _b64
                    import json as _json
                    import zlib as _zlib
                    _raw = _zlib.decompress(_b64.b64decode(zb64))
                    data = _json.loads(_raw.decode('utf-8'))
                    st['mode'] = 'zlib'
                if not isinstance(data, dict) or not data:
                    st['reason'] = 'SNAP_DATA missing/not dict/empty'
                else:
                    rec = {}
                    bad = 0
                    for _k, _seq in data.items():
                        _code = str(_k).strip()
                        if len(_code) != 6 or not _code.isdigit():
                            bad += 1
                            continue
                        _arr = []
                        for _t in (_seq or []):
                            try:
                                _end8 = int(_t[0])
                                _ann8 = int(_t[1])
                                _eps = float(_t[2])
                            except Exception:
                                bad += 1
                                continue
                            if _end8 < 19900101 or _ann8 < 19900101:
                                bad += 1
                                continue
                            if _eps != _eps:
                                bad += 1
                                continue
                            _arr.append((_ann8, _end8, _eps))
                        if _arr:
                            _arr.sort()
                            rec[_code] = _arr
                    if bad:
                        st['reason'] = 'SNAP_DATA %d malformed triples' % bad
                    elif not rec:
                        st['reason'] = 'SNAP_DATA no valid records'
                    else:
                        st['state'] = 'embedded'
                        st['records'] = rec
                        st['n'] = len(rec)
                        st['reason'] = ''
            except Exception as _exc:
                st['reason'] = 'SNAP_DATA parse failed: %s' % type(_exc).__name__
    if st['state'] == 'embedded':
        print('QS_QMT_EPS_SNAP embedded n=%d base=%d mode=%s'
              % (st['n'], st['base8'], st['mode']))
    else:
        print('QS_QMT_EPS_SNAP %s %s' % (st['state'], st['reason']))
    _QS_QMT_EPS_STATE = st
    return st


def _qs_eps_code6(code):
    """标的代码归一化为 6 位纯数字（QD-2026-0023-F，2026-11-11）。

    动机（真机实证）：QMT 面板返回的 code 带市场后缀（'002568.SZ' / '600000.SH' /
    '830799.BJ'），而嵌入式快照的 records key 是 6 位纯数字（'002568'）——与本地库
    口径一致。**未归一化会让 recs.get() 恒 miss**，进而把每一行都误计入 span_short
    （真机实测 overridden=0 的直接根因）。

    规则：去空白 -> 取 '.' 前段 -> 去内部空白 -> 大写 -> 须为 6 位数字；不合法返回
    None（由调用方按 miss 处理，不抛异常——本函数在热路径上，异常会污染回测）。
    覆盖形态：'002568.SZ' / '600000.SH' / '830799.BJ' / '002568' / ' 002568.sz '。
    """
    try:
        s = str(code).strip()
    except Exception:
        return None
    if not s:
        return None
    if '.' in s:
        s = s.split('.', 1)[0]
    s = s.strip().upper()
    if len(s) != 6 or not s.isdigit():
        return None
    return s


def _qs_eps_pick(code, d8):
    """按 PIT（ann_d8 <= d8）取该 code 最近一期 eps；无可用期返回 None。

    code 为 6 位字符串；d8 为信号日（调用方传 D-1 对应的 YYYYMMDD 整数）；
    ann_d8 为公告日（可见性锚）。本函数纯读缓存，不触碰文件与网络。
    """
    st = _qs_eps_snap_state()
    if st['state'] != 'embedded' or d8 is None:
        return None
    _seq = (st['records'] or {}).get(_qs_eps_code6(code) or '')
    if not _seq:
        return None
    try:
        _d = int(d8)
    except Exception:
        return None
    _pick = None
    for _ann8, _end8, _eps in _seq:
        if _ann8 <= _d:
            if _pick is None or _ann8 >= _pick[0]:
                _pick = (_ann8, _end8, _eps)
        else:
            break
    return None if _pick is None else _pick[2]


def _qs_eps_align_rows(rows_h, fmap):
    """EPS 面板行按 (code, end_d8) 同键逐期对齐本地快照（QD-2026-0023-E1 段二）。

    输入：rows_h = {code: [行 dict, ...]}，行键为**原生字段名**（source_import_qmt
      的 _qs_fin_to_rows_hist 输出）；fmap = {'eps': 's_fa_eps_basic', 'publ_date':
      'm_anntime', 'end_date': 'm_timetag'} 形态的本地名→原生名映射。
    口径（§14.2 定谳）：**只替换 eps 数值**，publ_date/end_date 原样保留 => 行结构、
      期数、PIT 语义全不变；按 (code, end_d8) 同键匹配，不做「按 D 取最近一期」。
    stats 四计数（absent 态直接原样返回）：overridden 覆盖成功 / mismatch 面板≠本地
      （超 1e-6，打印前 3 例）/ span_short 本地缺该期（保留面板值）/ unmatched 无 end
      键或不可换算。
    返回 (rows_h, stats)。本函数纯内存操作，零文件 IO。
    """
    st = _qs_eps_snap_state()
    stats = {'overridden': 0, 'mismatch': 0, 'span_short': 0,
             'code_miss': 0, 'unmatched': 0}
    if st['state'] != 'embedded' or not rows_h:
        return rows_h, stats
    k_eps = fmap.get('eps', 'eps')
    k_end = fmap.get('end_date', 'end_date')
    recs = st['records'] or {}
    _sample_mismatch = []
    _sample_short = []
    for _code, _rows in list(rows_h.items()):
        if not _rows:
            continue
        _seq = recs.get(_qs_eps_code6(_code) or '')
        _by_end = {}
        if _seq:
            for _ann8, _end8, _eps in _seq:
                _by_end[_end8] = _eps
        for _row in _rows:
            if not isinstance(_row, dict):
                continue
            _end8 = _qs_eps_d8(_row.get(k_end))
            if _end8 is None:
                stats['unmatched'] += 1
                continue
            if not _by_end:
                # code 不在快照（后缀未剥/新股/非 A 股）——与「期次缺失」
                # 分列统计：混算会让 next 轮排查再次误判为 span 范围问题。
                stats['code_miss'] += 1
                continue
            if _end8 not in _by_end:
                stats['span_short'] += 1
                if len(_sample_short) < 3:
                    _sample_short.append('%s@%s' % (_code, _end8))
                continue
            _local = _by_end[_end8]
            try:
                _panel = float(_row.get(k_eps))
            except Exception:
                _panel = None
            if _panel is not None and abs(_panel - _local) > 1e-6:
                stats['mismatch'] += 1
                if len(_sample_mismatch) < 3:
                    _sample_mismatch.append('%s@%s:panel=%s,local=%s'
                                            % (_code, _end8, _panel, _local))
            _row[k_eps] = _local
            stats['overridden'] += 1
    print('QS_QMT_EPS_ALIGN overridden=%d mismatch=%d span_short=%d '
          'code_miss=%d unmatched=%d'
          % (stats['overridden'], stats['mismatch'], stats['span_short'],
             stats['code_miss'], stats['unmatched']))
    if stats['mismatch']:
        print('QS_QMT_EPS_MISMATCH n=%d sample=%s'
              % (stats['mismatch'], ' | '.join(_sample_mismatch)))
    if stats['span_short']:
        print('QS_QMT_EPS_SPAN_SHORT n=%d sample=%s'
              % (stats['span_short'], ' | '.join(_sample_short)))
    return rows_h, stats


# @@QS_QMT_QFQ_SNAP_EMBED@@

# 三态缓存载体：None=未探测；否则 dict(state/reason/base8/records/n)——
# embedded/absent/broken 三态均缓存，运行中不可变（嵌入常量是产物源码的一部
# 分，重转才变更）。模块级理由同 _QS_QMT_SNAP_STATE（局部变量跨调用丢失；每
# 产物文件独立模块命名空间，多策略同进程加载不串味）。
_QS_QMT_QFQ_STATE = None


def _qs_qfq_snap_state():
    """QFQ 嵌入式快照三态探测（embedded/absent/broken）+ 单次缓存。

    判据（常量在位判，运行期零文件 IO）：_QS_QMT_QFQ_SNAP_DATA /
    _QS_QMT_QFQ_SNAP_META 两常量均不在 globals（产物未嵌入即此态）-> absent；
    在位但校验失败（DATA 缺/非 dict/空、META 缺/非 dict、enabled 非 true、
    base 非 YYYYMMDD 量级 int、跳变对 [date8, ratio] 不可数值化）-> broken
    （带原因）；全过 -> embedded（跳变对逐对转 (int, float) 并升序，缓存
    base8/records）。探测期任何异常一律坍缩为 broken 不抛出（消费点回落原
    front 路径）。态首印审计行恰一次（态缓存后不再打印；absent/broken 必打
    = fail-loud，QD-2026-0022 纪律——静默回退会让下一轮对照误判「差异已
    消除」；embedded 观测锚 = n+base 两值，禁一切时间戳——可复现性铁律：
    同一导出数据+同一配置 => 产物字节级一致）：
      QS_QMT_QFQ_SNAP embedded n=<标的数> base=<YYYYMMDD>
      QS_QMT_QFQ_SNAP absent
      QS_QMT_QFQ_SNAP broken <原因>
    """
    global _QS_QMT_QFQ_STATE
    if _QS_QMT_QFQ_STATE is not None:
        return _QS_QMT_QFQ_STATE
    st = {'state': 'absent', 'reason': 'no embedded constants', 'base8': 0,
          'records': None, 'n': 0}
    data = globals().get('_QS_QMT_QFQ_SNAP_DATA')
    meta = globals().get('_QS_QMT_QFQ_SNAP_META')
    if data is None:
        # 压缩形态兜底（R-20261111-01）：**明文优先**——DATA 在位即走既有
        # 明文判序（零漂移）；仅 DATA 缺席时才解 ZB64。解压失败 -> broken
        # 并打印，**绝不静默回落 absent**（QD-2026-0022 fail-loud 纪律）。
        # 解出后复用下方全部既有校验链（单一实现，不复制校验逻辑）。
        _zb64 = globals().get('_QS_QMT_QFQ_SNAP_ZB64')
        if _zb64 is not None:
            try:
                import base64 as _b64q
                import json as _jsq
                import zlib as _zlq
                data = _jsq.loads(
                    _zlq.decompress(_b64q.b64decode(_zb64)).decode('utf-8'))
            except Exception as _exc:
                st['state'] = 'broken'
                st['reason'] = ('SNAP_ZB64 decode failed: %s'
                                % (type(_exc).__name__,))
                print('QS_QMT_QFQ_SNAP broken %s' % (st['reason'],))
                _QS_QMT_QFQ_STATE = st
                return st
    if data is not None or meta is not None:
        # 常量在位：逐项校验，任一失败即 broken（判序对齐 D-30 _qs_snapshot_load
        # ——enabled 先于 base/records；两常量任一缺省亦按在位坏形态处置）
        st['state'] = 'broken'
        if data is None:
            st['reason'] = 'SNAP_DATA missing'
        elif not isinstance(data, dict):
            st['reason'] = 'SNAP_DATA not dict'
        elif not data:
            st['reason'] = 'SNAP_DATA empty'
        elif meta is None:
            st['reason'] = 'SNAP_META missing'
        elif not isinstance(meta, dict):
            st['reason'] = 'SNAP_META not dict'
        elif meta.get('enabled') is not True:
            st['reason'] = 'enabled is not true'
        else:
            base8 = meta.get('base')
            if isinstance(base8, bool) or not isinstance(base8, int) \
                    or base8 < 10000101 or base8 > 99991231:
                st['reason'] = 'base invalid: %r' % (base8,)
            else:
                norm = {}
                bad = ''
                for _k, _pairs in data.items():
                    npairs = []
                    try:
                        for _p in _pairs:
                            npairs.append((int(_p[0]), float(_p[1])))
                    except Exception:
                        bad = 'records pair invalid: %s' % (_k,)
                        break
                    npairs.sort()
                    norm[str(_k)] = npairs
                if bad:
                    st['reason'] = bad
                else:
                    st['state'] = 'embedded'
                    st['base8'] = base8
                    st['records'] = norm
                    st['n'] = len(norm)
    _QS_QMT_QFQ_STATE = st
    if st['state'] == 'embedded':
        print('QS_QMT_QFQ_SNAP embedded n=%d base=%d' % (st['n'], st['base8']))
    elif st['state'] == 'absent':
        print('QS_QMT_QFQ_SNAP absent')
    else:
        print('QS_QMT_QFQ_SNAP broken %s' % (st['reason'],))
    return st


def _qs_qfq_factor(pairs, d8):
    """比率插值：升序 pairs [(date8, ratio), ...] 中 <= d8 的最后跳变值（无则 1.0）。"""
    f = 1.0
    for d, r in pairs:
        if d <= d8:
            f = r
        else:
            break
    return f


def _qs_qfq_convert_df(code, df, st):
    """QFQ 快照换算（仅 embedded 态调用）：open/high/low/close/preClose 五列乘
    F(t)/F_base（t = 行 index 日期 8 位数字提取，与 E1 防御段同款；F/F_base
    见 _qs_qfq_factor）；volume 不换算（复权不涉量，QMT 侧已折股）。code 无
    快照记录、或整窗比率与 F_base 全同 -> 原样返回（值逐位不变）。columns
    取值显式 try/set（禁对 columns 走 or 真值兜底——pandas Index 布尔求值抛
    ValueError 被外层 except 吞掉，R325 教训）。任何异常 fail-loud 打印
    conv_fail 后原样返回（不部分换算、不抛出）。
    """
    try:
        try:
            cols = set(df.columns)
        except Exception:
            cols = set()
        price_cols = [c for c in ('open', 'high', 'low', 'close', 'preClose')
                      if c in cols]
        if not price_cols:
            return df
        recs = st.get('records') or {}
        key = str(code)
        if key not in recs and '.' in key:
            key = key.split('.')[0]  # '600971.SH' -> '600971'（快照键 6 位码）
        pairs = recs.get(key)
        if not pairs:
            return df
        fbase = _qs_qfq_factor(pairs, st.get('base8') or 0)
        if not fbase:
            return df  # 比率 0 防御（正常数据不可达）：拒绝除零
        fac = []
        for _iv in df.index:
            _ds = ''.join(_ch for _ch in str(_iv) if _ch.isdigit())[:8]
            try:
                _di = int(_ds)
            except Exception:
                fac.append(1.0)
                continue
            fac.append(_qs_qfq_factor(pairs, _di))
        if all(_f == fbase for _f in fac):
            return df  # 整窗比率与 F_base 全同：恒等乘 1.0，跳过（保 dtype）
        _conv = [_f / fbase for _f in fac]
        df = df.copy()
        for _c in price_cols:
            df[_c] = df[_c] * _conv
        return df
    except Exception as _exc:
        print('QS_QMT_QFQ_SNAP conv_fail code=%s: %s' % (code, _exc))
        return df


def _qs_fetch_bars(C, codes, fields, fq, count, period):
    """D-1 修复（2026-10-10）：count 形态实测=全局最新 N 根（回测未来函数，
    探针证据 docs/evidence/qmt-m5-batch2-probe-20261010.md M5-2/D-11 探针）。
    改 start_time/end_time 显式窗口：end=当前 bar 前一自然日（E1 语义），
    start=自然日粗窗（2x+30，宁可多取仅更早历史，方向安全），取回 tail 截尾。
    审计要点①（M5.1b ②审）：实际取得数 < count 时如实返回（停牌/长假/上市晚），
    不凑数；E1 端点含当日与否未定谳 → 末行日期 >= bar 当日则剔（防御性双保险）。
    """
    div = _QS_QMT_FQ_MAP.get(fq, 'front')  # 未知 fq 按本地默认 fq='pre' → front
    # QFQ 快照（2026-11-08 嵌入式，方案 docs/qmt-adjust-basis-align-design-20261106.md
    # §2.3）：embedded -> 取不复权原始价自行换算（dividend_type='none'）；
    # absent/broken -> 维持原 div（行为与嵌入前一致；状态行 fail-loud 见
    # _qs_qfq_snap_state）。
    _qfq_st = _qs_qfq_snap_state()
    if _qfq_st.get('state') == 'embedded':
        div = 'none'
    want = max(int(count or 1), 1)
    try:
        import datetime as _qs_dtf
        ts = C.get_bar_timetag(C.barpos)
        bar_dt = _qs_dtf.datetime.fromtimestamp(ts / 1000.0)
        end_dt = bar_dt - _qs_dtf.timedelta(days=1)
        start_dt = end_dt - _qs_dtf.timedelta(days=want * 2 + 30)
        mkt = C.get_market_data_ex(list(fields), [str(c) for c in codes],
                                   period=period,
                                   start_time=start_dt.strftime('%Y%m%d'),
                                   end_time=end_dt.strftime('%Y%m%d'),
                                   dividend_type=div)
    except Exception as exc:
        print('QS_QMT_WRAPPER_FETCH_FAIL: get_market_data_ex window period=%s: %s'
              % (period, exc))
        return {}
    out = {}
    for code, df in (mkt or {}).items():
        try:
            if df is None or len(df) == 0:
                out[code] = df
                continue
            # D-16a 修复（2026-10-11）：QMT volume 单位=手（docs/qmt/inner-api/
            # 04-数据结构.md:24「成交总量（手）」，pvolume=原始股数但文档标注不
            # 推荐），本地/PTrade 语义 volume=股——成交额类计算 close*volume 低估
            # 100 倍（D-15/D-16 探针实证：平安银行 amt20=1123万 vs 真实~15亿；
            # 修正后过线率 23/500→491/500）。wrapper 口径层统一 ×100 股数换算。
            if 'volume' in fields:
                try:
                    if 'volume' in df.columns:
                        df = df.copy()
                        df['volume'] = df['volume'] * 100
                except Exception as vexc:
                    print('QS_QMT_WRAPPER_VOLUME_CONV_FAIL: %s %r' % (code, vexc))
            if period == '1d':
                # E1 防御：QMT end_time 端点语义（含不含当日）未定谳——
                # 末行日期串 >= bar 当日则剔末根（索引兼容 int/str/时间戳形态）
                try:
                    _last = ''.join(ch for ch in str(df.index[-1])
                                    if ch.isdigit())[:8]
                    if len(_last) == 8 and _last >= bar_dt.strftime('%Y%m%d'):
                        df = df.iloc[:-1]
                except Exception:
                    pass
            if len(df) > want:
                df = df.tail(want)  # 只截多不凑少（审计要点①）
            if _qfq_st.get('state') == 'embedded':
                # QFQ 快照换算：作用于最终将返回的 df（volume 折股与 E1 末行
                # 剔除之后）；无记录 code 比率恒 1.0 原样返回（零扰动）。
                df = _qs_qfq_convert_df(code, df, _qfq_st)
            out[code] = df
        except Exception:
            out[code] = df
    return out


def _qs_get_history(codes, count, unit='1d', fields=None, fq='pre', include=False,
                    C=None):
    """历史行情（{code: DataFrame}；E1：日线恒不含执行日 bar）。

    include 参数仅为签名兼容——日线一律剔当日（E1 铁律，API 口径层杜绝未来
    函数，不依赖调用方自觉）；分钟周期 include 语义 →【M5 实测项】（块2 不做
    分钟合成）。
    """
    C = _qs_pick_ctx(C)
    period = str(unit or '1d')
    if period in ('daily', 'day'):
        period = '1d'
    if period == '1min':
        period = '1m'
    flds = _qs_norm_history_fields(fields)
    return _qs_fetch_bars(C, codes, flds, fq, count, period)


def _qs_get_history_batch(codes, count, unit='1d', fields=None, fq='pre',
                          include=False, C=None):
    """批式历史行情（同构：循环 + 合并；本地 B1 契约 {code: DataFrame}）。"""
    C = _qs_pick_ctx(C)
    out = {}
    for code in list(codes):
        try:
            out.update(_qs_get_history([code], count, unit=unit, fields=fields,
                                       fq=fq, include=include, C=C))
        except Exception as exc:
            print('QS_QMT_WRAPPER_SKIP: get_history_batch %s: %s' % (code, exc))
    return out
'''

# QFQ 嵌入区定位标记值（HISTORY_EXT 内注释行原文）：convert(qfq_embed=...) 以
# emit-py 常量源文本原样替换之；标记缺失即模板漂移，注入通道 fail-closed
# （RuntimeError 经 convert 入 errors，不静默产出无嵌入产物）。
_QS_QMT_QFQ_EMBED_MARK = '# @@QS_QMT_QFQ_SNAP_EMBED@@'

# EPS 嵌入区定位标记值（HISTORY_EXT 内 EPS 层注释行原文）：convert(eps_embed=...)
# 以 emit-py 常量源文本原样替换之（QD-2026-0023-E1 段二，2026-11-10）；标记缺失
# 即模板漂移，注入通道 fail-closed（RuntimeError 经 convert 入 errors）。
_QS_QMT_EPS_EMBED_MARK = '# @@QS_QMT_EPS_SNAP_EMBED@@'

# ---- 持仓视图 + get_position（机制②同名遮蔽面之一）----------------------------
_QS_QMT_POSITION_EXT = '''
# ---- QS-QMT position 视图 ---------------------------------------------------
# D-18 修复（2026-10-11）：QMT 以模块 globals 预注入原生回测交易函数族（探针
# v3 15:54 实证 order_target_value/order_value/order_shares/order_lots/
# order_target_percent/get_trade_detail_data in_globals=True、in_builtins=
# False，Boost.Python C++ 绑定）。机制②同名遮蔽 def 执行后原生引用丢失——
# 在首个遮蔽 def 之前捕获原生 order_target_value 供回测语境转发（引擎虚拟
# 账户自管持仓差额/可卖仓位，08-交易函数.md:1517「仅回测可用」段）。
_qs_native_otv = globals().get('order_target_value')

# 行级依据（docs/qmt/inner-api/08-交易函数.md）：
#   get_trade_detail_data(accountID, 'STOCK', 'POSITION') :583；
#   m_nVolume（总持仓量）/ m_nCanUseVolume（可用持仓量） :648；m_dOpenPrice（开仓价） :649。
# D-18 修复：账号解析链 C.accountID（实盘属性）→ 模块级 account 变量（08:623
# 文档形态：策略交易界面运行时被赋值）→ '' 兜底；回测语境两者皆无（探针 v1/v2
# 实证）→ 查询返回空，交易走原生函数转发分支。


def _qs_get_trade_detail(C, biz_type):
    acc = getattr(C, 'accountID', None) or globals().get('account') or ''
    return get_trade_detail_data(acc, 'STOCK', biz_type)


class _QmtPositionView(object):
    """单标的持仓视图（PTrade Position 语义子集）。"""

    def __init__(self, code, amount, closeable_amount, avg_cost):
        self.code = code
        self.sid = code
        self.amount = float(amount or 0.0)
        self.closeable_amount = float(closeable_amount or 0.0)
        self.avg_cost = float(avg_cost or 0.0)

    @property
    def total_amount(self):
        return self.amount

    @property
    def enable_amount(self):
        return self.closeable_amount  # m_nCanUseVolume（08:649）别名（本地 enable_amount 契约）

    def __getattr__(self, name):
        return None  # 未映射字段显式 None（不抛错）


def _qs_get_positions(C=None):
    """全持仓 dict {code: _QmtPositionView}（08:583/:648/:649）。"""
    C = _qs_pick_ctx(C)
    out = {}
    try:
        details = _qs_get_trade_detail(C, 'POSITION')
    except Exception:
        return out
    for d in details or []:
        code = getattr(d, 'm_strInstrumentID', '') or ''
        exch = getattr(d, 'm_strExchangeID', '') or ''
        if exch and '.' not in code:
            code = '%s.%s' % (code, exch)  # 交易所后缀拼装 →【M5 实测项】字段名/后缀形态复核
        out[code] = _QmtPositionView(code,
                                     getattr(d, 'm_nVolume', 0),
                                     getattr(d, 'm_nCanUseVolume', 0),
                                     getattr(d, 'm_dOpenPrice', 0.0))
    return out


# 码形态不匹配诊断开关（QD-2026-0009 S1）：默认开；置 False 即完全恢复旧行为（零输出）
_QS_QMT_DIAG_FORM_MISS = True


def get_position(code, C=None):
    """PTrade get_position 同名遮蔽（机制②）。

    本地契约（ptrade_api.py:1832-1835）：空仓返回 amount=0 的 Position 对象而非
    None——策略常写 get_position(code).amount == 0 判空仓，据此返回零持仓视图。

    QD-2026-0009 S1（诊断行·新增检测型·纯增益）：未命中且「裸码在持仓键中以其它
    交易所形态存在」时打一行 [QS_QMT_CODE_FORM_MISS] 审计行；返回值与行为不变。
    仅覆盖单标查询路径；成员测试（code in get_positions()）属行为变更，另立项。
    """
    pos_map = _qs_get_positions(C)   # 只取一次；诊断复用同一字典，避免二次取数
    pos = pos_map.get(code)
    if pos is not None:
        return pos
    try:
        if _QS_QMT_DIAG_FORM_MISS:
            _bare = code.split('.')[0] if isinstance(code, str) else code
            _other = [k for k in pos_map.keys()
                      if isinstance(k, str) and k.split('.')[0] == _bare and k != code]
            if _other:
                print('[QS_QMT_CODE_FORM_MISS] code=%r hit_forms=%r' % (code, _other[:3]))
    except Exception:
        pass                          # 诊断体整体兜底，永不影响主路径
    return _QmtPositionView(code, 0, 0, 0.0)
'''

# ---- 下单 wrapper（passorder 底座）-------------------------------------------
_QS_QMT_ORDER_EXT = '''
# ---- QS-QMT order wrapper ---------------------------------------------------
# 行级依据：
#   passorder(opType, orderType, accountID, orderCode, prType, price, volume, ContextInfo)
#     docs/qmt/inner-api/08-交易函数.md:8/:27/:84/:85；
#   opType 23=买入 / 24=卖出：05-枚举常量.md:43-44；
#   单股交易 orderType：05-枚举常量.md:135-143（具体枚举值未摘录 →【M5 实测项】，
#     此处取迅投示例常用单股单代码形态 1101）；
#   prType=5 最新价：05-枚举常量.md:132 示例（价格参数传 0，由平台按最新价撮合）。

_QS_QMT_OPTYPE_BUY = 23    # 05-枚举常量.md:43
_QS_QMT_OPTYPE_SELL = 24   # 05-枚举常量.md:44
_QS_QMT_ORDERTYPE_STOCK = 1101  # 【M5 实测项】05:135-143（单股交易 orderType 值未摘录）
_QS_QMT_PRTYPE_LATEST = 5  # 05-枚举常量.md:132（最新价）


def _qs_order_dt(C):
    """审计行 date 推导（格式 A/B 共用，docs/qmt-order-audit-line-design-20261104.md §三）。

    bar 时间戳（get_bar_timetag，M5-13 实测北京午夜锚定毫秒 int）→ 'YYYY-MM-DD'
    （同款推导先例：_qs_snap_kwargs / current_dt）。timetag 不可得（异常语境）→
    返回空串：date= 渲染为空值 → 对照器 TOKEN_RE 不匹配 → excluded_no_date
    （非坏行）——fail-safe 降级，方案件 §三口径。
    """
    try:
        import datetime as _qs_dto
        return _qs_dto.datetime.fromtimestamp(
            C.get_bar_timetag(C.barpos) / 1000.0).strftime('%Y-%m-%d')
    except Exception:
        return ''


def _qs_passorder(op_type, order_code, volume, price=0, C=None, pr_type=_QS_QMT_PRTYPE_LATEST):
    C = _qs_pick_ctx(C)
    # 格式 A 订单审计行（进五维对照；冻结词法方案件 §三；date 空值 → 对照器
    # excluded_no_date 排除，非坏行）——先记后下单，保下单尝试可观测。
    print('[QS-QMT log.info] QS_QMT_ORDER date=%s code=%s op=%d qty=%d price=%.4f prType=%d'
          % (_qs_order_dt(C), str(order_code).split('.')[0], op_type,
             int(volume), float(price), int(pr_type)))
    passorder(op_type, _QS_QMT_ORDERTYPE_STOCK, getattr(C, 'accountID', ''),
              order_code, pr_type, price, int(volume), C)


def _qs_order(code, amount, C=None):
    """PTrade order(code, amount) 语义：amount>0 买入 / <0 卖出（股数）。

    取整规则：买入向下取整、卖出取可用上限（零股可全清）→【M5 实测项】（整手/零股
    规则以实盘复核为准）。
    """
    C = _qs_pick_ctx(C)
    if not amount:
        return
    if amount > 0:
        _qs_passorder(_QS_QMT_OPTYPE_BUY, code, int(amount), C=C)
    else:
        pos = get_position(code, C)
        closeable = pos.closeable_amount if pos is not None else 0
        sell = min(int(-amount), int(closeable))
        if sell > 0:
            _qs_passorder(_QS_QMT_OPTYPE_SELL, code, sell, C=C)


def _qs_order_target_value(code, value, C=None):
    """PTrade order_target_value(code, value) 语义：调仓至目标市值（元）。

    回测语境（D-18 修复）：转发 QMT 原生 order_target_value（08:1517「仅回测
    可用」）——引擎虚拟账户自管持仓差额与可卖仓位；现 passorder 链在回测语境
    positions 恒空（accountID/account 双无，探针 v1/v2 实证）→ 每 bar 重复
    建仓买入 + closeable=0 卖单全灭（03:24 复测 buy_submitted=0 实证）。
    实盘语境：现价以最新收盘价近似（get_market_data_ex count=1 不复权，
    07:81/:96/:122）；目标卖超可用持仓时按可用上限卖出（清仓零股全清）。
    取整规则【M5 实测项】。静默跳过分支（_qs_noop_target 式）：现价不可得 /
    delta=0 / 目标卖超空仓 → 原地返回不下单（PTrade noop 语义，无声不抛错）。
    """
    C = _qs_pick_ctx(C)
    # D-18 修复：回测语境（无实盘账号——C.accountID 探针 v1 实证不存在）且有
    # 原生引用（模块加载期捕获，本地/异常语境 None 回退实盘链）→ 转发原生
    # （Boost.Python 签名 (str)code, (float)value, (object)C，探针 v3 实证）。
    if getattr(C, 'accountID', None) is None and _qs_native_otv is not None:
        # 格式 B 观测行（纯观测不进五维；冻结词法方案件 §三）：回测语境订单交
        # QMT 原生引擎，wrapper 观测不到股数/价格 → 只记发生与目标市值（禁令②：
        # 禁脑补 qty）；date 空值 → excluded_no_date，同格式 A 口径。
        print('[QS-QMT log.info] QS_QMT_ORDER_TARGET_NATIVE date=%s code=%s target_value=%.2f'
              % (_qs_order_dt(C), str(code).split('.')[0], float(value)))
        _qs_native_otv(code, float(value), C)
        return
    price = current_price(code, C)
    if price is None or price != price:
        return
    pos = get_position(code, C)
    cur_val = (pos.amount if pos is not None else 0.0) * float(price)
    delta = float(value) - cur_val
    if delta > 0:
        shares = int(delta // float(price))
        if shares > 0:
            _qs_passorder(_QS_QMT_OPTYPE_BUY, code, shares, C=C)
    elif delta < 0:
        if pos is None:
            return
        want = int((-delta) // float(price))
        sell = min(want, int(pos.closeable_amount))
        if sell > 0:
            _qs_passorder(_QS_QMT_OPTYPE_SELL, code, sell, C=C)
'''

# ---- A 股池 ------------------------------------------------------------------
_QS_QMT_ASHARES_EXT = '''
# ---- QS-QMT A 股池 ----------------------------------------------------------
# 行级依据（docs/qmt/inner-api/07-行情函数.md）：
#   C.get_stock_list_in_sector(sectorname, realtime) :3288/:3297。
# 板块名 '沪深A股' 与 realtime=1（实时）取值 →【M5 实测项】（以迅投知识库板块表为准）。


def _qs_get_ashares(date=None, exclude_bse=None, include_delisted=None, C=None):
    """全 A 股池（07:3288/:3297）。

    date 非 None → 打印 QS_QMT_SEMANTIC_DIFF PIT 登记行（QMT sector=当前上市
    名单，无历史 PIT——历史时点池需编排层/数据层另行固化，不静默）。
    exclude_bse/include_delisted 不消费（'沪深A股' 板块自身即沪深口径，北交不在
    该 sector 内；本地默认剔北交口径 ptrade_api.py:1859）→【M5 实测项】
    （板块成员以迅投知识库板块表为准）。
    """
    C = _qs_pick_ctx(C)
    if date is not None:
        print('QS_QMT_SEMANTIC_DIFF: get_Ashares date=%r 不消费'
              '（QMT sector=当前上市名单，无历史 PIT）' % (date,))
    # D-30 快照层：loaded 时直接返回 sorted 冻结名单（零 live；严禁 realtime）。
    # 登记行在快照分支之上——冻结名单同样非历史 PIT，登记语义仍真（设计 §三⑤）。
    lst = _qs_instr_list()
    if lst is not None:
        return lst
    try:
        # D-12 final（2026-10-11 PROBE 定谳）：realtime 实参传任何值（毫秒时间戳
        # 或数字 1）回测模式均返回空；唯一可用形态 = 单参调用（板块当前全名单
        # 5227 只）。与上方 SEMANTIC_DIFF 声明一致（sector=当前上市名单，无 PIT）。
        return list(C.get_stock_list_in_sector('沪深A股'))
    except Exception:
        return []
'''

# ---- 交易日历 ----------------------------------------------------------------
_QS_QMT_TRADE_DAYS_EXT = '''
# ---- QS-QMT 交易日历 --------------------------------------------------------
# 行级依据（docs/qmt/inner-api/07-行情函数.md）：
#   C.get_trading_dates(stockcode, start_date, end_date, count, period='1d') :3341/:3350。
# 【init 内不可用】（06-系统函数.md:12）——调用点必须在 handlebar 阶段，init 阶段取不到；
# 锚定证券默认 '000001.SH'、count=-1（区间语义）→【M5 实测项】（参数形态以实测复核）。


def _qs_get_trade_days(start_date=None, end_date=None, count=-1, C=None):
    """交易日历（07:3341/:3350）。

    【init 内不可用】（06-系统函数.md:12）→ 捕获异常打印 QS_QMT_SEMANTIC_DIFF
    登记行 + 安全回退 []（不抛错）。返回元素归一 'YYYY-MM-DD' 字符串；数值元素
    按毫秒时间戳转换（get_trading_dates 返回元素形态 →【M5 实测项】）。
    本地契约返回 ndarray（ptrade_api.py:1801-1803）→ 此处返回 list（索引/len/
    成员判定同构；numpy 向量化用法不保证 →【M5 实测项】，如实登记）。
    """
    C = _qs_pick_ctx(C)
    try:
        raw = list(C.get_trading_dates('000001.SH', start_date or '', end_date or '',
                                       count, period='1d'))
    except Exception as exc:
        print('QS_QMT_SEMANTIC_DIFF: get_trade_days 不可用（init 阶段禁用，06:12）：%s'
              % (exc,))
        return []
    from datetime import datetime as _qs_dtd
    out = []
    for t in raw:
        try:
            if isinstance(t, (int, float)):
                out.append(_qs_dtd.fromtimestamp(float(t) / 1000.0).strftime('%Y%m%d'))
            else:
                out.append(str(t))
        except Exception:
            out.append(str(t))
    return out
'''

# ---- 证券信息 / 状态 / 现价 ---------------------------------------------------
_QS_QMT_STOCK_INFO_EXT = '''
# ---- QS-QMT stock info / status / current price ------------------------------
# 行级依据（docs/qmt/inner-api/07-行情函数.md）：
#   C.get_instrument_detail(stockcode) :2446/:2459——M5-8 实测签名：单位置参数
#   （iscomplete 非位置参数，3 参 TypeError；文档签名与实测不符，实测优先）；
#   字段 :2479-2511：InstrumentName :2481、OpenDate :2488、ExpireDate :2489、
#   UpStopPrice :2492、DownStopPrice :2493、FloatVolume :2494、
#   InstrumentStatus（停牌状态）:2502、IsTrading :2503；
#   行情现价：C.get_market_data_ex(['close'], ...) :81/:96；dividend_type 枚举 :122。


def _qs_norm_ymd(value):
    """QMT 日期字段归一为本地契约形态 'YYYY-MM-DD'（取不到 → None）。

    D-13（2026-10-11 PROBE 实测）定谳：QMT C.get_instrument_detail 的
    OpenDate（:2488）/ ExpireDate（:2489）为 **int YYYYMMDD**
    （OpenDate=19910403、ExpireDate=99999999=永续标记）。
    本地契约（ptrade_api.py:2481-2523 get_stock_info）：
      listed_date = pd.Timestamp(start_date).strftime('%Y-%m-%d')
    即 'YYYY-MM-DD' 字符串；本函数把 QMT 形态映射为该契约形态。
    以下一律返回 None（=本地「取不到」语义，策略侧 `if not listed: continue`
    保守跳过，双端同判）：0 / 负数 / None / bool / 非 8 位整数 /
    非法月日（含 99999999 永续标记 → strptime 自然 ValueError）。
    L1 阻断根因（2026-10-12 QMT_WEEKLY_SMALLCAP 复测 L1_listed=0）：
    本模块 get_stock_info 原返回字典无 'listed_date' 键，field=['listed_date']
    白名单取键恒 None → 全部标的被跳过（L0_all=5227 → L1_listed=0）。
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            iv = int(value)
            if iv <= 0:
                return None
            txt = str(iv)
            if len(txt) != 8:
                return None
        else:
            txt = str(value).strip().replace('-', '').replace('/', '')
            if len(txt) != 8 or not txt.isdigit():
                return None
        from datetime import datetime as _qs_ymd_dt
        return _qs_ymd_dt.strptime(txt, '%Y%m%d').strftime('%Y-%m-%d')
    except Exception:
        return None


def _qs_get_stock_info(code, C=None):
    C = _qs_pick_ctx(C)
    d = _qs_instr_detail(code, C)  # D-30 快照层：非 None 即冻结值（跳过 live）
    if d is None:
        try:
            d = C.get_instrument_detail(code) or {}  # M5-8 实测签名：单位置参数
        except Exception:
            d = {}
    return {
        'display_name': d.get('InstrumentName'),        # :2481
        'name': d.get('InstrumentName'),                # :2481
        'start_date': d.get('OpenDate'),                # :2488
        'end_date': d.get('ExpireDate'),                # :2489
        'high_limit': d.get('UpStopPrice'),             # :2492
        'low_limit': d.get('DownStopPrice'),            # :2493
        'float_shares': d.get('FloatVolume'),           # :2494
        'instrument_status': d.get('InstrumentStatus'), # :2502（停牌状态）
        'is_trading': d.get('IsTrading'),               # :2503
        # ---- 本地契约键（ptrade_api.py:2481-2523）——上列键名系 QMT 原生字段名，
        #      本地 get_stock_info 契约键名为 listed_date / de_listed_date
        #      （'YYYY-MM-DD' 字符串）。D-14（2026-10-12）：补契约键以消 L1 阻断；
        #      既有键一律不动（零回归），键名差异其余项登记 docs/ISSUES.md 待批。
        'listed_date': _qs_norm_ymd(d.get('OpenDate')),      # ← 本地契约键
        'de_listed_date': _qs_norm_ymd(d.get('ExpireDate')),  # ← 本地契约键
    }


def _qs_status_flags(code, C):
    """状态三判（ST/HALT/DELISTING）→ ({type: bool}, 可判定否)。

    数据源 get_instrument_detail（:2479-2511）：
      ST：InstrumentName 含 'ST'（:2481）；
      HALT：InstrumentStatus >= 1（:2502，唯一权威判据）；IsTrading（:2503）
      不作停牌判据（QMT 回测语境恒 False，曾致全误判停牌；QD-2026-0021）；
      DELISTING：ExpireDate（:2489）有效且已过期（当日 > ExpireDate）。
    详情取不到 → ({}, False)（不可判定，调用方保守处置 + 审计行）。
    ExpireDate 形态：D-13 定谳（2026-10-11 PROBE 实测）= int YYYYMMDD
    （99999999=永续标记，OpenDate 同形态佐证）；>=1e10 数值按毫秒时间戳
    防御解析（实测未现）；日期串双形态保留。
    """
    C = _qs_pick_ctx(C)
    d = _qs_instr_detail(code, C)  # D-30 快照层：非 None 即冻结值（跳过 live）
    if d is None:
        try:
            d = C.get_instrument_detail(code) or {}  # M5-8 实测签名：单位置参数  # 07:2459
        except Exception:
            return {}, False
        if not d:  # live 空结果仍 ({}, False)；快照命中不经本分支（设计 §三：命中即 raw dict）
            return {}, False
    flags = {}
    flags['ST'] = 'ST' in str(d.get('InstrumentName') or '').upper()  # :2481
    halted = False
    # 权威停牌字段缺失/假值/不可解析 -> 不可判定（调用方保守保留 + 审计行）。
    # 禁用 :2503 字段兜底：QMT 回测语境下该字段对全部标的恒为 False，
    # 曾致 5224 只全部误判停牌（QD-2026-0021，2026-11-05 真机定谳）。
    # 注：此处不得沿用 `or 0` 默认值——它会把 None/[]/{} 这类假值静默吞成 0
    #     （判「正常」），与本次修复的病根「凭缺失推断正常」同族。
    _qs_st_raw = d.get('InstrumentStatus') if 'InstrumentStatus' in d else None
    if _qs_st_raw is None:
        return {}, False
    try:
        halted = int(_qs_st_raw) >= 1                                # :2502
    except (TypeError, ValueError):
        return {}, False
    flags['HALT'] = halted
    dl = False
    exp = d.get('ExpireDate')                                         # :2489
    if exp:
        try:
            from datetime import datetime as _qs_dte
            exp_dt = None
            if isinstance(exp, (int, float)):
                # D-13 定谳（2026-10-11 PROBE 实测，新建策略文件8）：QMT
                # ExpireDate 为 int YYYYMMDD 形态（99999999=永续标记，
                # OpenDate=19910403 同形态佐证）。旧代码误按毫秒 /1000 →
                # fromtimestamp(99999.999)=1970-01-02 → now()>1970 恒真 →
                # 5227 只全部误判退市（复测 F=0）。仅当数值达到毫秒时间戳
                # 量级（>=1e10）才按时间戳解析（防御形态，实测未现）。
                if float(exp) >= 1e10:
                    exp_dt = _qs_dte.fromtimestamp(float(exp) / 1000.0)
                else:
                    txt = str(int(exp))
                    if len(txt) == 8:
                        try:
                            exp_dt = _qs_dte.strptime(txt, '%Y%m%d')
                        except ValueError:
                            # 99999999 永续标记（99 月 99 日非法）及其他非法
                            # 月日 → 不过期（保守保留，不误剔）。
                            exp_dt = None
            else:
                txt = str(exp).replace('-', '').replace('/', '')[:8]
                exp_dt = _qs_dte.strptime(txt, '%Y%m%d') if len(txt) == 8 else None
            if exp_dt is not None and _qs_dte.now() > exp_dt:
                dl = True
        except Exception:
            dl = False
    flags['DELISTING'] = dl
    return flags, True


def get_stock_status(stocks, query_type='ST', query_date=None, C=None):
    """PTrade get_stock_status 同名遮蔽（机制②）：{code: bool}（本地契约
    ptrade_api.py:2552-2566——单码/多码皆返回按调用方原码键控的 dict）。

    query_type：'ST' / 'HALT' / 'DELISTING'（'DELISTING_SORTING' 本地别名 →
    并入 DELISTING）；query_date 不消费（QMT 详情为当前快照，无历史 PIT）→
    非 None 时打印 QS_QMT_SEMANTIC_DIFF 登记行。
    """
    lst = [stocks] if isinstance(stocks, str) else list(stocks or [])
    qt = str(query_type or 'ST').upper()
    if qt == 'DELISTING_SORTING':
        qt = 'DELISTING'
    if query_date is not None:
        print('QS_QMT_SEMANTIC_DIFF: get_stock_status query_date=%r 不消费'
              '（QMT 详情为当前快照，无历史 PIT）' % (query_date,))
    result = {}
    for s in lst:
        flags, ok = _qs_status_flags(s, C)
        if not ok:
            print('QS_QMT_UNDETERMINED: get_stock_status %s 状态不可判定 → False' % (s,))
            result[s] = False
        else:
            result[s] = bool(flags.get(qt, False))
    return result


def current_price(code, C=None):
    """最新收盘价（count=1，不复权；07:81/:96/:122）。取不到返回 None。"""
    C = _qs_pick_ctx(C)
    try:
        mkt = C.get_market_data_ex(['close'], [code], period='1d', **_qs_snap_kwargs(C),
                                   dividend_type='none')
        df = mkt.get(code) if isinstance(mkt, dict) else None
        if df is not None and len(df) > 0:
            return float(df.iloc[-1]['close'])
    except Exception:
        pass
    return None


def _qs_filter_stock_by_status(stocks, filter_type=None, query_date=None, C=None):
    """按交易状态过滤（ST/HALT/DELISTING 三判；机制②遮蔽面委托此实现）。

    filter_type 语义（本地对齐 ptrade_api.py:1103-1105）：None/空 →
    ['ST','HALT','DELISTING'] 全查；单字符串/列表 → 按所列类型剔除非命中项。
    不可判定（详情取不到）→ 保守保留 + QS_QMT_UNDETERMINED 审计行——与本地
    「无数据行→按 DELISTING 剔除」口径不同：QMT 侧取不到详情不等于已退市
    （语义差如实登记，M5 复核）。query_date 同 get_stock_status 不消费。
    """
    C = _qs_pick_ctx(C)
    if not filter_type:
        filter_type = ['ST', 'HALT', 'DELISTING']
    types = [filter_type] if isinstance(filter_type, str) else list(filter_type)
    types = [str(t).upper() for t in types]
    if query_date is not None:
        print('QS_QMT_SEMANTIC_DIFF: filter_stock_by_status query_date=%r 不消费'
              '（QMT 详情为当前快照，无历史 PIT）' % (query_date,))
    out = []
    _src = list(stocks)
    _t0 = _qs_progress_start()  # D-24 进度审计（批 <500 自动静默）
    for _i, s in enumerate(_src):
        flags, ok = _qs_status_flags(s, C)
        _qs_progress('filter_stock_by_status', _i + 1, len(_src), _t0)
        if not ok:
            print('QS_QMT_UNDETERMINED: filter_stock_by_status %s 状态不可判定，'
                  '保守保留' % (s,))
            out.append(s)
            continue
        if any(flags.get(t, False) for t in types):
            continue
        out.append(s)
    return out
'''

# ---- 财务取数映射（M2b 定稿映射表，不得更动）----------------------------------
_QS_QMT_FUNDAMENTALS_EXT = '''
# ---- QS-QMT fundamentals 取数映射（M2b 定稿映射表，不得更动）------------------
# 行级依据（docs/qmt/inner-api/07-行情函数.md）：
#   C.get_financial_data(fieldList, stockList, startDate, endDate,
#                        report_type='announce_time')
#     :1839/:1852/:1863/:1867；PIT：report_time 可能取到未来数据 :1875、
#     announce_time 不会 :1877；公告日与报表截止日为毫秒时间戳 :1837。
#   字段表：ASHAREINCOME :2303；CAPITALSTRUCTURE :2371（total_capital :2375、
#     circulating_capital :2376）；PERSHAREINDEX :2382（s_fa_eps_basic :2388、
#     inc_revenue_rate :2395）；公共字段 m_timetag（报告截止日）:2329、
#     m_anntime（公告日）:2330——PERSHAREINDEX 字段表未显式列 m_anntime/m_timetag
#     →【M5 实测项】。
#   行情价：C.get_market_data_ex(['close'], [code], period='1d', count=1,
#     dividend_type='none') :81/:96；dividend_type 枚举 :122（'front' 前复权 /
#     'none' 不复权——市值计算用不复权价）。
# 定稿映射表（不得更动）：
#   table='eps'            → PERSHAREINDEX：eps→s_fa_eps_basic、publ_date→m_anntime、
#                            end_date→m_timetag
#   table='growth_ability' → PERSHAREINDEX：or_yoy→inc_revenue_rate、publ_date→m_anntime、
#                            end_date→m_timetag
#   table='valuation'      → CAPITALSTRUCTURE + 行情价：
#                            float_value(流通市值,元) = circulating_capital(股) × close(元)
# 取数统一 report_type='announce_time'（显式钉死，不依赖默认值）。
# 返回契约：DataFrame(index=code, columns=请求字段本地名)；空→NaN 契约行，不抛错。
# startDate/endDate 窗口语义与返回形态 →【M5 实测项】（:1863/:1867 已核签名，
#   窗口语义按「startDate 起至 endDate 止的公告记录」实现，实测复核）。
import datetime as _qs_dt


def _qs_fin_ms_to_date(ms):
    """毫秒时间戳 → 'YYYYMMDD' 字符串（07:1837：公告日/报表截止日为毫秒时间戳）。"""
    try:
        return _qs_dt.datetime.fromtimestamp(float(ms) / 1000.0).strftime('%Y%m%d')
    except Exception:
        return None


def _qs_last_close(C, code):
    try:
        mkt = C.get_market_data_ex(['close'], [code], period='1d', **_qs_snap_kwargs(C),
                                   dividend_type='none')
        df = mkt.get(code) if isinstance(mkt, dict) else None
        if df is not None and len(df) > 0:
            return float(df.iloc[-1]['close'])
    except Exception:
        pass
    return None


def _qs_close_batch(codes, C=None, batch=400):
    """D-27b 件 C（2026-10-13，方案 §2.3；判型＝纯性能型）：close 批量预取。

    与 _qs_last_close 逐只调用**取数语义逐位对齐**（同 _qs_snap_kwargs 窗口 /
    同 dividend_type='none' / 同 df.iloc[-1]['close'] 末行取法，:1181-1185 同式），
    仅以单批调用替代 N 次逐只（端测 3666 次 × ~39ms ≈ 144s → ~10 批次）。
    五态回落（方案 §2.3 审计 #2 钉死）：
      ① 批内缺码（code 不在返回 dict）→ 该码回落逐只；
      ② 空表（len(df)==0）→ 该码回落逐只；
      ③ 单码取值异常（iloc[-1]['close'] 抛错/非数值——含 NaN，float(NaN) 不抛
         但无可用值，且逐只回落同得 NaN → float_value 同为 NaN，逐位等价）→
         该码回落逐只；
      ④ 返回非 dict（isinstance 判定；_qs_last_close:1183 已防备的真实形态）→
         整批回退逐只；
      ⑤ 批级异常（整批调用抛错）→ 整批回退逐只。
    任何情况下不抛异常冒泡；失败码一律记 None 交调用方回落（回落数计入 miss，
    绝不静默吞掉失败批——D-26b「批量 miss → kept=0 → 零交易」先例）。
    批间审计行 QS_QMT_CLOSE_BATCH 仅首次 valuation 调用打印（_QS_QMT_ONCE
    ['close_batch_log'] 限定，防每 bar ×10 行日志膨胀——方案 §2.3 审计 #10）。
    """
    out = {}
    _scodes = [str(c) for c in (codes or [])]
    if not _scodes:
        return out
    _bs = max(int(batch), 1)
    _nb = (len(_scodes) + _bs - 1) // _bs
    _log = _QS_QMT_ONCE.get('close_batch_log') is None
    _QS_QMT_ONCE['close_batch_log'] = 1
    _asc = True  # M1（2026-10-13 用户批复方案 A）：首调批量帧时间升序机检，
    # 逐帧 df.index.is_monotonic_increasing 取与；结果汇入 CLOSE_EQC 行
    # asc=1|0（-1＝首调无有效帧，未知——防零帧时的 vacuous-true 误导）。
    _asc_n = 0
    try:
        _kw = _qs_snap_kwargs(C)
    except Exception:
        _kw = {'count': 1}  # 与 _qs_snap_kwargs 内部回退同款 fail-safe
    for _k in range(_nb):
        _bc = _scodes[_k * _bs:(_k + 1) * _bs]
        _t0 = _qs_progress_start()
        _hit = 0
        mkt = None
        try:
            mkt = C.get_market_data_ex(['close'], _bc, period='1d', **_kw,
                                       dividend_type='none')
        except Exception:
            mkt = None  # 态⑤批级异常 → 整批回退逐只
        if not isinstance(mkt, dict):  # 态④返回非 dict → 整批回退逐只
            mkt = None
        for _code in _bc:
            _v = None
            if mkt is not None:
                df = mkt.get(_code)  # 态①缺码 → get 得 None → 回落
                try:
                    if df is not None and len(df) > 0:  # 态②空表 → 回落
                        _v = float(df.iloc[-1]['close'])  # 态③非数值 → 回落
                        if _v != _v:  # NaN 视非数值（双哨兵之一）→ 回落
                            _v = None
                except Exception:
                    _v = None
            out[_code] = _v
            if _v is not None:
                _hit += 1
                if _log:  # M1：升序机检独立 try（异常不污染取值路径）
                    try:
                        if not bool(df.index.is_monotonic_increasing):
                            _asc = False
                    except Exception:
                        _asc = False
                    _asc_n += 1
        if _log:
            _el = 0.0
            _t1 = _qs_progress_start()
            if _t0 is not None and _t0 > 0 and _t1 is not None and _t1 > 0:
                _el = _t1 - _t0
            print('[QS-QMT log.info] QS_QMT_CLOSE_BATCH i=%d/%d size=%d hit=%d '
                  'miss=%d elapsed=%.1fs'
                  % (_k + 1, _nb, len(_bc), _hit, len(_bc) - _hit, _el))
    if _log:
        _QS_QMT_ONCE['close_asc'] = (1 if _asc else 0) if _asc_n else -1
    return out


def _qs_fin_to_rows(raw, shape=None, codes=None):
    """get_financial_data 原始返回 → {code: {field: value}} 归一（M3.1 双轨修复 F-1）。

    轨 A（主）**显式形态声明**：``shape='code_major'`` / ``'field_major'`` 时按声明解析、
    **零猜测**——M5-1 钉死真实返回形态后由调用方经此路径接入（**声明优先于识别**）。

    轨 B（兜底）**证券代码模式识别**：``shape=None`` 时以「六位数字 + 点 + SH/SZ/BJ 后缀」的
    正则（函数体 ``code_re`` 处，完整形态见该行代码）判定哪一层是 code 层（抽样 ≤5 键）。

    **不确定即保守**（②审裁定）：两层均不命中代码形态、**或两层同时命中（歧义）** → 返回 ``{}``
    并打印 ``QS_QMT_FIN_SHAPE_UNDETERMINED`` 审计行——**绝不猜**。原实现按「两层 value 是否 dict」
    探测，而 ``{code:{field:v}}`` 与 ``{field:{code:v}}`` 结构同构不可区分 → 纯 dict 形态被误判，
    致全 NaN 且与「真的缺数」不可区分（静默错值；M3 桩冒烟发现 F-1）。

    D-9 轨（2026-10-10，M5.1b ②审要点②）：get_financial_data 实测两形态——多代码 =
    ``pandas.Panel``（items=codes × major=dates × minor=fields）、单代码 = ``DataFrame``
    （index=date_str，columns=无前缀字段名；证据 probe 17:18 / M5-1b）。原 ``to_dict('index')``
    轨对两形态均产出 **date 层嵌套**，与消费方 ``{code:{field:v}}`` 契约错位 → 全 NaN
    （不可与真缺数区分）。新轨：逐 code 取其 DataFrame **末行**（report_type='announce_time'
    过滤后的最新宣告记录，as-of 近似）投影为字段映射；Panel 判定用 duck-typing
    （``major_axis`` 为 Panel 独有签名，QMT 内置旧版 pandas 有 Panel、本仓新版无——避免直接 import）。
    **不放宽轨 A/B 与 UNDETERMINED 保守语义**（第三形态扩展，原 dict 路径零改动）。

    DataFrame 形态（``to_dict('index')``，依据 07-行情函数.md:1889 投影）路径**不变**
    （D-9 轨在前拦截实测两形态后，该路径保留给未实测的其余 DataFrame 场景）。
    """
    import re as _qs_re  # 局部 import：不依赖产物头部 import 面（产物仅 import pandas）
    code_re = _qs_re.compile(r'^\\d{6}\\.(SH|SZ|BJ)$', _qs_re.IGNORECASE)

    rows = {}
    if raw is None:
        return rows
    # ---- D-9 轨：实测形态（Panel / 单代码 DataFrame）→ {code: 末行字段映射} ----
    try:
        if hasattr(raw, 'major_axis'):  # Panel（多代码实测形态，duck-typing）
            for _code in list(raw.items):
                df_one = raw[_code]
                if df_one is not None and len(df_one) > 0:
                    rows[str(_code)] = {str(_k): _v for _k, _v in
                                        df_one.iloc[-1].to_dict().items()}
            return rows
    except Exception:
        return rows
    if codes and hasattr(raw, 'loc') and hasattr(raw, 'columns') \
            and not isinstance(raw, dict):  # 单代码 DataFrame 实测形态
        try:
            if len(raw) > 0 and len(codes) == 1:
                rows[str(codes[0])] = {str(_k): _v for _k, _v in
                                       raw.iloc[-1].to_dict().items()}
            return rows
        except Exception:
            return rows
    if hasattr(raw, 'to_dict'):
        try:
            return raw.to_dict('index')
        except Exception:
            return rows
    if not isinstance(raw, dict):
        return rows

    def _code_major(d):
        for code, fdict in d.items():
            if isinstance(fdict, dict):
                rows.setdefault(str(code), {}).update(fdict)

    def _field_major(d):
        for field, cmap in d.items():
            if isinstance(cmap, dict):
                for code, v in cmap.items():
                    rows.setdefault(str(code), {})[field] = v

    # 轨 A：显式声明（零猜测）
    if shape == 'code_major':
        _code_major(raw)
        return rows
    if shape == 'field_major':
        _field_major(raw)
        return rows

    # 轨 B：证券代码模式识别（抽样 ≤5 键；歧义/均不命中 → 保守）
    outer_keys = [str(k) for k in list(raw.keys())[:5]]
    outer_is_code = bool(outer_keys) and all(code_re.match(k) for k in outer_keys)
    first = next(iter(raw.values()), None)
    inner_is_code = False
    if isinstance(first, dict) and first:
        inner_keys = [str(k) for k in list(first.keys())[:5]]
        inner_is_code = all(code_re.match(k) for k in inner_keys)

    if outer_is_code and not inner_is_code:
        _code_major(raw)
        return rows
    if inner_is_code and not outer_is_code:
        _field_major(raw)
        return rows
    print('QS_QMT_FIN_SHAPE_UNDETERMINED: get_financial_data 返回形态无法判定'
          '（outer_code=%s inner_code=%s）——保守返回空，不猜'
          % (outer_is_code, inner_is_code))
    return rows


def _qs_hist_fold(_one, table=None, code=None):
    """D-28 报告期折叠 helper（2026-10-15，方案 §三①；判型＝数据修正型——
    QMT 端回归本地「PIT 全报告期」契约口径）。

    hist 表（eps/growth_ability/profit_ability——与 _qs_get_fundamentals 内
    既有 hist 表集一致）原始帧为**日频全历史填充**（值列与 m_anntime 均
    ffill；首只全史 8740 行、均值 ≈2655 行/只），本地契约为「每报告期一行
    （最新公告版）」（首只 79 期、均值 ≈24 期/只）。HISTDBG3 定谳：组合键
    (m_anntime, m_timetag) 一一对应报告期（ua=ut=uk=79 << rows=8740、
    after=uk）→ 以该组合键 drop_duplicates(keep='last') 折叠——keep='last'
    保留组内**末行**＝最新填充值，与本地「最新公告版」语义一致（§9.2 钉死；
    NaN 键视相等——drop_duplicates 口径，组合键全 NaN 行折叠为一行）。

    回落保护（设计 §三①）：缺任一键列 / 折叠表达式异常 → dropna(how='all')
    （D-26d 既有保护语义降为回落路径）；dropna 亦异常或对象非 DataFrame
    （无 drop_duplicates 面）→ 原帧直通（与 D-27a 块的 except-pass 终态
    同款）。任何异常不外抛。

    table/code 仅供 HISTFOLD 审计行标注（每表一次、仅首只、不进热路径——
    设计 §三⑤），不参与取值逻辑（与 _qs_fin_to_rows_hist 的 table 参数
    同款定位；code 为触发首折叠的证券代码，即审计行 code=<首只> 的取值源）：
      [QS-QMT log.info] QS_QMT_HISTFOLD t=<table> code=<code> before=<n>
      after=<n> intravar=<k>
    intravar＝首只**折叠前**帧上 (m_anntime, m_timetag) 组内值列（排除两键）
    不全等（NaN 视相等）的组数——设计 §四「组内恒等」前提的运行时哨兵，
    >0 即披露；无值列/计算异常打 -1（HISTDBG3 uv 哨兵同款）。NaN 键组
    groupby 默认弃组不计入（生产数据 ffill 后无 NaN 键——HISTDBG3 实证，
    该局限如实披露）。审计代码任何异常必须吞掉不得外抛。
    """
    try:
        if _one is None or not hasattr(_one, 'drop_duplicates'):
            return _one
        _cols = list(_one.columns)
        _folded = None
        if 'm_anntime' in _cols and 'm_timetag' in _cols:
            try:
                _folded = _one.drop_duplicates(
                    subset=['m_anntime', 'm_timetag'], keep='last')
            except Exception:
                _folded = None  # 折叠表达式异常 → 回落 dropna（设计 §三①）
            if _folded is not None:
                # HISTFOLD 审计行（每表一次，_QS_QMT_ONCE 范式——与 HISTDBG3
                # 'histdbg3:<table>' 同款；仅折叠路径打印，before/after 语义恒为
                # 「折叠前后行数」；全段 try/except 吞异常，绝不外抛、不进热路径）
                try:
                    if _QS_QMT_ONCE.get('histfold:' + str(table)) is None:
                        _QS_QMT_ONCE['histfold:' + str(table)] = 1
                        _iv = -1
                        try:
                            _vc = [c for c in _cols
                                   if c not in ('m_anntime', 'm_timetag')]
                            if _vc:
                                _bad = 0
                                for _k, _gf in _one.groupby(
                                        ['m_anntime', 'm_timetag'], sort=False):
                                    for _c in _vc:
                                        _nv = _gf[_c].dropna()
                                        if len(_nv) > 1 and \
                                                len(_nv.unique()) > 1:
                                            _bad += 1
                                            break
                                _iv = _bad
                        except Exception:
                            _iv = -1
                        print('[QS-QMT log.info] QS_QMT_HISTFOLD t=%s code=%s '
                              'before=%d after=%d intravar=%d'
                              % (table, code, len(_one), len(_folded), _iv))
                except Exception:
                    pass
        if _folded is None:
            try:
                _folded = _one.dropna(how='all')
            except Exception:
                _folded = _one
        return _folded
    except Exception:
        return _one


def _qs_fin_to_rows_hist(raw, shape=None, codes=None, table=None):
    """get_financial_data 原始返回 → {code: [行字段映射, ...]} 全历史行收集
    （D-19 二层修复，2026-10-11）。

    table（D-27b 件 B，方案 §2.3 审计 N5）：缺省 None 保持既有调用兼容；
    调用方 _qs_get_fundamentals 显式传入，仅供 HISTDBG3 探针行标注表名，
    不参与任何取值逻辑。

    与 _qs_fin_to_rows 同一实测形态族（D-9：多代码 Panel / 单代码 DataFrame），
    但按本地契约收集**全部报告期行**而非仅末行——本地 ptrade_api.py:1022-1027
    eps/profit_ability/growth_ability 走 get_financial 返回 PIT 窗口全报告期行
    （index=code 重复多行）；消费方实证：CANSLIM:406 groupby('code') 逐期拆
    单季算 C（当季加速）/A（3 年 CAGR），weekly:138-163 _latest_by_code 按
    (end_date, publ_date) 取最新有值行。实测形态命中即多行收集；其余形态
    （dict / 未实测 DataFrame）委托 _qs_fin_to_rows 单行语义包装单元素列表
    （识别 / 保守语义与其完全一致，不新增猜测路径）。
    """
    rows = {}
    if raw is None:
        return rows
    try:
        if hasattr(raw, 'major_axis'):  # Panel（多代码实测形态，duck-typing）
            # D-26 修复（2026-10-12）：per-code `raw[_code]` + `iterrows()` 双反模式
            # 实测 0.55s/只 × 3666 只 ≈ 35 分钟（21:23-21:37 端测：500→263s /
            # 1000→539s / 1500→848s，近似线性）。改双路径：
            #   path=batch   —— 一次 raw.to_frame()（Panel → MultiIndex DataFrame）后按
            #                    code 取子表，避免 3666 次 Panel 取值；
            #   path=percode —— to_frame 不可用/结构不匹配时回落（仍逐 code 取值）；
            # 两路径的行展开一律以 to_dict('records') 取代 iterrows()（消除逐行 Series
            # 构造）。输出结构（dict-of-list-of-dict、键 str 化、行序）与修复前逐位一致
            # —— 判型＝纯性能型，任何输出 diff 即验收失败回退。
            _codes = list(raw.items)
            _t0 = _qs_progress_start()
            _frame = None
            try:
                _frame = raw.to_frame() if hasattr(raw, 'to_frame') else None
            except Exception:
                _frame = None
            _path = 'batch' if (_frame is not None and hasattr(_frame, 'loc')
                                and hasattr(_frame, 'index')) else 'percode'
            _qs_progress('fin_to_rows_hist', 0, len(_codes), _t0, 'begin',
                         'path=%s' % _path)
            # D-26c 结构探针（2026-10-12）：一次打印、不进热路径。目的＝定位
            #   ① `.loc` 全 miss 的真实结构原因（B 计划依据：frame_levels=2 而非
            #      pandas Panel 的 3 层 (items, major, minor)）；
            #   ② 单只行数量级（是否 2651 行/只——对照「PIT 全报告期」契约是否合理）。
            # 安全约束：frame index 可达千万行，一律切片取值，禁止 list(完整 index)。
            try:
                _c0 = _codes[0] if _codes else None
                _o0 = raw[_c0] if _c0 is not None else None
                _ix = getattr(_frame, 'index', None)
                # 注意：names/columns 可能是 Index 对象，对 Index 求布尔会抛
                # 「truth value of a Index is ambiguous」——一律显式 None 判定，
                # 禁用 `x or []`（2026-10-12 22:59 端测实证的探针自身缺陷）。
                _nm = getattr(_ix, 'names', None)
                _nm = list(_nm) if _nm is not None else None
                _cl = getattr(_frame, 'columns', None)
                _cl = list(_cl)[:4] if _cl is not None else None
                _oix = getattr(_o0, 'index', None)
                _oih = list(_oix[:3]) if _oix is not None else None
                _oic = type(_oix).__name__ if _oix is not None else None
                print('[QS-QMT log.info] QS_QMT_HISTDBG2 raw=%s frame=%s levels=%s '
                      'idx_names=%s idx_head=%s cols=%s one_shape=%s one_idxcls=%s '
                      'one_idx_head=%s'
                      % (type(raw).__name__, type(_frame).__name__,
                         len(_nm) if _nm is not None else -1, _nm,
                         list(_ix[:2]) if _ix is not None else None,
                         _cl, getattr(_o0, 'shape', None), _oic, _oih))
            except Exception as _e0:
                print('[QS-QMT log.info] QS_QMT_HISTDBG2 err=%r' % (_e0,))
            # D-27b 件 B 探针（2026-10-13，方案 §2.2 v1.3 定稿；判型＝新增检测型）：
            #   每表首只 code 一次打印。读数定位「按报告期去重折叠键」（§9.2，D-28
            #   下轮立项）可用性——uk=unique(m_anntime,m_timetag) 组合数为**定谳读数**
            #   （≈报告期数→键可用 / ≈行数→放弃 / 中间值→呈报裁定，三分支不预设）；
            #   after=§9.2 折叠表达式**预演读数**（数值恒等于 uk——drop_duplicates
            #   (subset=K) 行数与 keep 无关，保留仅提前暴露该表达式在真实数据上的
            #   异常路径，审计 N4）。
            #   字段口径（审计 #5 钉死）：ua/ut/uk/uv 一律 drop_duplicates 口径
            #   （NaN 视相等），**禁 nunique()**——其默认弃 NaN，m_anntime 全 NaN
            #   时 ua=0 而 uk≈40 会误判键可用性；uv=值列（排除 m_anntime/m_timetag
            #   两列）上的 drop_duplicates 行数。
            # 安全约束（D-26c 教训，§2.2）：全段 try/except 静默 pass（异常绝不影响
            #   主流程）；切片取值、禁 list(完整 index)、禁对 pandas 对象求布尔
            #   （禁 x or []）；打印前取值显式 None 判定；一次打印、不进热路径。
            try:
                if _QS_QMT_ONCE.get('histdbg3:' + str(table)) is None:
                    _c0 = _codes[0] if _codes else None
                    _o0 = raw[_c0] if _c0 is not None else None
                    if _o0 is not None and hasattr(_o0, 'drop_duplicates'):
                        _ua = len(_o0.drop_duplicates(subset=['m_anntime']))
                        _ut = len(_o0.drop_duplicates(subset=['m_timetag']))
                        _uk = len(_o0.drop_duplicates(
                            subset=['m_anntime', 'm_timetag']))
                        _vc = [c for c in list(_o0.columns)
                               if c not in ('m_anntime', 'm_timetag')]
                        _uv = (len(_o0.drop_duplicates(subset=_vc))
                               if _vc else -1)  # 无值列哨兵 -1（防御）
                        _after = len(_o0.drop_duplicates(
                            subset=['m_anntime', 'm_timetag'], keep='last'))
                        # 单行纪律（验收期局部修复 2026-10-13）：DataFrame repr
                        # 天然多行，须空白折叠为单行，否则审计行断行、grep 失效。
                        print('[QS-QMT log.info] QS_QMT_HISTDBG3 t=%s code=%s '
                              'rows=%d ua=%d ut=%d uk=%d uv=%d after=%d '
                              'head=%s tail=%s'
                              % (table, _c0, len(_o0), _ua, _ut, _uk, _uv,
                                 _after,
                                 ' '.join(repr(_o0.iloc[:3]).split())[:120],
                                 ' '.join(repr(_o0.iloc[-3:]).split())[:120]))
                        _QS_QMT_ONCE['histdbg3:' + str(table)] = 1
            except Exception:
                pass
            _miss = 0
            for _i, _code in enumerate(_codes):
                _qs_progress('fin_to_rows_hist', _i + 1, len(_codes), _t0)
                _one = None
                if _path == 'batch':
                    try:
                        _one = _frame.loc[_code]
                    except Exception:
                        _one = None
                    if _one is None or len(_one) == 0:
                        # D-26b 回落（2026-10-12 端测实证）：batch 仅为加速尝试。
                        # 真实 QMT Panel 的 to_frame() index 结构与本地假设不同 →
                        # .loc[_code] 取不到 → rows 空 → QSFUNDHIST kept=0 cc=0 →
                        # L3v_complete=0（22:19 复测实证）。取不到即退回原路径，
                        # 保证行为不劣于修复前。miss 计数由下方诊断行输出。
                        _miss += 1
                        try:
                            _one = raw[_code]
                        except Exception:
                            _one = None
                else:
                    try:
                        _one = raw[_code]
                    except Exception:
                        _one = None
                if _one is not None and len(_one) > 0:
                    # [沿革·D-26d dropna(how='all') → D-27a m_anntime notna 自保护
                    #  收敛 → D-28 报告期折叠取代（2026-10-15，方案 §三②）] QMT Panel
                    # 按 (日期 × 字段) 展开为**日频全历史**（实测 one_shape=(8739,3)、
                    # 首只全史 8740 行、均值 ≈2655 行/只），而本地「PIT 全报告期」契约
                    # 为每报告期一行（首只 79 期、均值 ≈24 期/只）——行集 ~110× 冗余
                    # 即处理段 226s 的根因。HISTDBG3 定谳：m_anntime 亦被 ffill 填充
                    # → D-27a 的 notna 过滤在当前数据形态下恒为空操作；组合键
                    # (m_anntime, m_timetag) 一一对应报告期（ua=ut=uk=79、after=uk）
                    # → D-28 改按组合键 drop_duplicates(keep='last') 折叠（判型＝
                    # 数据修正型：QMT 端回归本地契约口径；三可达消费点结果逐位
                    # 不变——不变式论证见设计 §四）。缺键列/异常 → helper 内回落
                    # dropna(how='all')（D-26d 保护语义降为回落路径）；HISTFOLD
                    # 审计行（每表一次）在 helper 内打印，不进热路径。
                    _one = _qs_hist_fold(_one, table, _code)
                if _one is not None and len(_one) > 0:
                    try:
                        _rs = _one.to_dict('records')
                        rows[str(_code)] = [{str(_k): _v for _k, _v in _r.items()}
                                            for _r in _rs]
                    except Exception:
                        rows[str(_code)] = [
                            {str(_k): _v for _k, _v in _r.items()}
                            for _, _r in _one.iterrows()]
            # D-26b 诊断行（每批一次）：直接回答「.loc 是否取到」与「回落是否生效」，
            # 用于二分「本地 `.loc` 假设错」与「D-19 既有契约问题」。
            if _path == 'batch':
                print('[QS-QMT log.info] QS_QMT_HISTDBG path=batch '
                      'frame_levels=%d miss=%d rows=%d n=%d'
                      % (len(getattr(getattr(_frame, 'index', None), 'names', []) or []),
                         _miss, len(rows), len(_codes)))
            _qs_progress('fin_to_rows_hist', len(_codes), len(_codes), _t0, 'end')
            return rows
    except Exception:
        return rows
    if codes and hasattr(raw, 'loc') and hasattr(raw, 'columns') \
            and not isinstance(raw, dict):  # 单代码 DataFrame 实测形态
        try:
            if len(raw) > 0 and len(codes) == 1:
                # D-28 ③（2026-10-15，方案 §三③）：单码 DataFrame 路径对称接入
                # 同一折叠 helper（与 Panel 路径同一口径，消除不对称——此前该
                # 路径无任何收敛）。缺键列帧回落 dropna(how='all') 的二阶变化
                # （此前全 NaN 行存活到策略）见设计 §四⑥——当前无可达单码
                # hist 调用，实害为零，披露入册。
                _one = _qs_hist_fold(raw, table, codes[0])
                rows[str(codes[0])] = [{str(_k): _v for _k, _v in _r.items()}
                                       for _, _r in _one.iterrows()]
            return rows
        except Exception:
            return rows
    single = _qs_fin_to_rows(raw, shape=shape, codes=codes)
    return {str(_c): [_r] for _c, _r in single.items()}


# D-27b 一次性标志（2026-10-13，方案 §2.3 审计 #6 钉死）：产物文件**模块级** dict。
# 局部变量跨调用丢失；g 即 ContextInfo（:308），挂任意属性属 M5 未实测项——均
# 不可用。每产物文件独立模块命名空间 → 多策略同进程加载不串味。
# 键：'histdbg3:<table>'（HISTDBG3 探针每表一次）/ 'close_batch_log'
# （CLOSE_BATCH 批间行仅首次 valuation 调用打印）/ 'close_eqc'（CLOSE_EQC
# 自检仅首次 valuation 调用执行）。
_QS_QMT_ONCE = {}

_QS_QMT_FUND_FIELD_MAP = {
    # table → (QMT 原生表, {本地字段 → 原生字段})
    'eps': ('PERSHAREINDEX', {'eps': 's_fa_eps_basic',          # :2388
                              'publ_date': 'm_anntime',         # :2330【M5 实测项】
                              'end_date': 'm_timetag'}),        # :2329【M5 实测项】
    'growth_ability': ('PERSHAREINDEX', {'or_yoy': 'inc_revenue_rate',  # :2395
                                         'publ_date': 'm_anntime',
                                         'end_date': 'm_timetag'}),
    'valuation': ('CAPITALSTRUCTURE', {'float_value': 'circulating_capital'}),  # :2376 派生
    'profit_ability': ('PERSHAREINDEX', {'roe': 'du_return_on_equity',  # D-29：净资产收益率
                                    'net_profit_margin': 'net_profit',  # D-29：净利率
                                    'publ_date': 'm_anntime',
                                    'end_date': 'm_timetag'}),
    # D-29（2026-10-17）：profit_ability 原生比率字段映射。依据 Context7
    # /websites/dict_thinktrader_net（nativeApi/xtdata.html）：PERSHAREINDEX 比率类字段**无
    # s_fa_ 前缀**（du_return_on_equity/equity_roe/net_roe/net_profit 等）；v5 生产口径探针
    # （docs/probe/qmt_profit_ability_probe_v5-20261017.py，2026-10-17 00:21 端测）实测：
    # du_return_on_equity valid=9460/ratio=0.541/sample=7.81；net_profit 9460/0.541/22.75；
    # equity_roe 7891/0.451/sample=16.0（覆盖率低+整数异常，②审明确排除）；
    # total_roe/gross_profit 0 命中（不纳入）。映射口径未确证（本地 profit_ability 无口径定义）
    # + 消费面仅排序（契约矩阵 L82/RD-2）→ 实施后 A/B 对照一次定口径，见方案
    # docs/qmt-profit-ability-mapping-design.md §三。余项字段（roa/roic/…）本轮不映射。
}


def _qs_get_fundamentals(table, codes, date=None, fields=None, C=None):
    """PTrade get_fundamentals 语义映射（定稿映射表）。"""
    C = _qs_pick_ctx(C)
    if fields is None:
        fields = sorted(_QS_QMT_FUND_FIELD_MAP.get(table, ({}, {}))[1].keys())
    fields = list(fields)
    codes = [str(c) for c in codes]
    frame = pd.DataFrame(index=codes, columns=fields)  # 空→NaN 契约行（不抛错）
    if table not in _QS_QMT_FUND_FIELD_MAP or not codes:
        return frame
    native_table, fmap = _QS_QMT_FUND_FIELD_MAP[table]
    # fieldList 元素须为 '表名.字段名' 前缀形态：07-行情函数.md:1863（示例
    # ['ASHAREBALANCESHEET.fix_assets', '利润表.净利润']）、:1906（'CAPITALSTRUCTURE.total_capital'）；
    # :1837 建议使用对照表中的英文表名和迅投英文字段。
    native_fields = sorted(set([f"{native_table}.{fmap.get(f, f)}" for f in fields]))
    # D-28 键字段恒附（2026-10-15，方案 §三④·审计 P1-1）：hist 表（表集与下方
    # hist 装配段既有 hist 集一致）请求列恒附两折叠键原生字段——实测「返回列=
    # 请求列」结构（one_shape=(8739,3)，weekly 请求 3 字段得 3 列）下，消费点
    # 不请求 publ_date 时帧缺 m_anntime，折叠无从生效（SG-MS-PEG:358
    # fields=['roe','end_date']、F-Score:329 fields=['roe'] 缺键实例）。已存在
    # 则幂等跳过（不重复、不改既有键序，仅在表尾追加）；辅助键经下方既有投影
    # 段（for _lf in fields / columns=fields——只遍历调用方请求列）自动剥离，
    # 返回帧契约零变化（内部帧列数 +2，one_shape 读数变化属披露项，设计 §四
    # 影响面④）。
    if table in ('eps', 'growth_ability', 'profit_ability'):
        for _kf in ('%s.m_anntime' % native_table,
                    '%s.m_timetag' % native_table):
            if _kf not in native_fields:
                native_fields.append(_kf)
    # D-24：单次大批量调用是静默黑洞 → begin/end 哨兵成对（finally 保证配对，
    # 异常路径亦不留孤儿 begin——否则「批失败」与「死锁」在日志上不可区分）。
    _n = len(codes)
    _t0 = _qs_progress_start()
    _qs_progress('get_financial_data', 0, _n, _t0, 'begin', 'table=%s' % (table,))
    _err = 0
    try:
        # endDate 为必填字符串（Context7 /websites/dict_thinktrader_net·
        # innerApi/data_function.html：startDate/endDate required；示例
        # '20171209'→'20231204'）——date 缺省时空串属未定义行为（17:31 复测
        # QSFUNDHIST cc=0 定谳候选：get_financial_data 返回空）。补安全终点
        # '20991231'：report_type='announce_time' 自身保证不取未来数据（文档：
        # 'announce_time' ensures data is not from the future），窗口右界拉大
        # 仅放宽取数范围；PIT 过滤由消费方按 publ_date/end_date 自行执行
        # （本地契约同构：ptrade_api get_financial 回窗口全行、策略侧自滤）。
        raw = C.get_financial_data(native_fields, codes, '19900101',
                                   str(date) if date else '20991231',
                                   report_type='announce_time')  # 显式钉死 :1867/:1877
    except Exception:
        _err = 1  # D-24 新增语句（既有 return 语义零变：仍静默返回空契约行）
        return frame
    finally:
        _qs_progress('get_financial_data', _n, _n, _t0, 'end',
                     'table=%s err=%d' % (table, _err))
    # 形态声明（轨 A，M3.1）：M5-1 钉死真实返回形态后，此处改传 'code_major'/'field_major'
    # 即由显式声明路径解析（声明优先于识别）；当前传 None → 走 D-9 实测形态轨（Panel/
    # 单代码 DataFrame），未命中再落轨 B 证券代码模式识别。
    # D-19 二层修复（2026-10-11 16:05 复测定谳）：eps/growth_ability/profit_ability
    # （本地 ptrade_api.py:1022 get_financial 支持表）契约 = PIT 窗口全报告期多行
    # （index=code 重复）且只回完整行；wrapper 此前「每 code 单行 + 缺数 NaN 契约行」
    # 双重错位：①CANSLIM:406 需跨季度序列拆单季算 C/A，单行使 EPS 因子静默退化
    # 纯价量；②NaN end_date 行令策略 :391-392 to_datetime→NaT→strftime('NaT')→
    # astype('Int64') 即 int('NaT') 崩（16:05 复测每 FUN 行 warning 实证）。
    # 修复：全历史行收集 + 完整行过滤（任一请求字段 float 不可转或 NaN → 整行
    # 剔除，对齐本地只回完整行契约）；valuation（快照语义）路径不动。
    if table in ('eps', 'growth_ability', 'profit_ability'):
        rows_h = _qs_fin_to_rows_hist(raw, shape=None, codes=codes, table=table)
        # QD-2026-0023-E1 段二（2026-11-10）：EPS 面板按 (code, end_d8) 同键逐期对齐
        # 本地嵌入式快照（§14.2 定谳：只换 eps 数值，publ_date/end_date 不动 =>
        # 行结构/期数/PIT 语义不变）。absent 态原样返回（零行为漂移）；覆盖数与
        # 面板≠本地（MISMATCH）/本地缺期（SPAN_SHORT）由 align 内 fail-loud 打印。
        if table == 'eps':
            rows_h, _eps_stats = _qs_eps_align_rows(rows_h, fmap)
        recs = []
        for _code in codes:
            for _row in rows_h.get(_code) or []:
                _rec = {}
                _ok = True
                for _lf in fields:
                    _v = _row.get(fmap.get(_lf, _lf))
                    try:
                        _fv = float(_v)
                    except (TypeError, ValueError):
                        _ok = False
                        break
                    if _fv != _fv:  # NaN 自不等（None 经 float 已抛 TypeError）
                        _ok = False
                        break
                    _rec[_lf] = _fv
                if _ok:
                    recs.append((_code, _rec))
        if recs:
            frame = pd.DataFrame([_r for _, _r in recs], columns=fields)
            frame.index = [_c for _c, _ in recs]
        else:
            frame = pd.DataFrame(columns=fields)
        # D-19 验收审计行（2026-10-11 17:0x 复测补证，新增检测型·纯增益）：
        # kept=完整行数 / drop=被完整行过滤剔除数 / cc=有完整行的代码数 / n=请求
        # 代码数。消费方 composite 为 NaN 按剩余权重归一（CANSLIM _composite_score
        # :489-494），C/A 全 NaN 与有值在选股结果上不可区分——本行是 C/A 因子
        # 是否真有数据流入的唯一可机检判据（kept>0 即历史表多行契约生效）。
        try:
            _tot = sum(len(rows_h.get(_c) or []) for _c in codes)
            _rt = type(raw).__name__
            _rl = ''
            try:
                if raw is None:
                    _rl = '0'
                elif hasattr(raw, 'major_axis'):
                    _rl = 'items=%d' % len(list(raw.items))
                elif hasattr(raw, '__len__'):
                    _rl = 'len=%d' % len(raw)
            except Exception:
                _rl = '?'
            print('[QS-QMT log.info] QSFUNDHIST t=%s kept=%d drop=%d cc=%d n=%d raw=%s %s'
                  % (table, len(recs), _tot - len(recs),
                     len(set(_c for _c, _ in recs)), len(codes), _rt, _rl))
        except Exception:
            pass
        return frame
    rows = _qs_fin_to_rows(raw, shape=None, codes=codes)
    _t0 = _qs_progress_start()  # D-24 进度审计（批 <500 自动静默）
    # D-27b 件 D（2026-10-13，方案 §2.3；判型＝纯性能型）：valuation 循环前对
    # 「row 非空码集」分批预取 close（批 400），循环内查表——预取命中且值非
    # None 即用之（与 _qs_last_close 同窗口/同末行取法/同 float 转换，值逐位
    # 一致）；未命中或 None → 回落 _qs_last_close 逐只（现行为逐位不变）。
    # 预取集合＝row 非空码集（对齐下方 `if not row: continue` 条件，不对无
    # row 码做无效取数——方案 §2.3 审计 #11；hit/miss 口径与该集合对齐）。
    _close_map = {}
    if table == 'valuation' and 'float_value' in fields:
        _pref = [c for c in codes if rows.get(c)]
        if _pref:
            _close_map = _qs_close_batch(_pref, C=C, batch=400)
        # D-27b 件 E EQC 自检（2026-10-13；判型＝新增检测型，一次性——
        # _QS_QMT_ONCE['close_eqc']）：首次 valuation 调用对**批量命中码集**
        # 前 ≤20 只，批量值 vs _qs_last_close 逐只值真实差分。分母＝批量命中
        # 码集（防回落码自指空转：五态回落后双测同源恒 diff=0——审计 N6）；
        # None/NaN 双哨兵归一记 miss、不计 diff；diff 仅对双侧均有值计数；
        # hit+miss==n 对账；批量命中数为 0 → 显式 n=0 SKIP（禁止误导性
        # diff=0）。自检只 print，不改任何返回值。
        try:
            if _QS_QMT_ONCE.get('close_eqc') is None:
                _QS_QMT_ONCE['close_eqc'] = 1
                _hitc = [c for c in _pref if _close_map.get(c) is not None]
                if not _hitc:
                    print('[QS-QMT log.info] QS_QMT_CLOSE_EQC n=0 SKIP asc=%s'
                          % _QS_QMT_ONCE.get('close_asc', -1))
                else:
                    _smp = _hitc[:20]
                    _h = _d = _m = 0
                    for c in _smp:
                        _b = _close_map.get(c)
                        _r = _qs_last_close(C, c)
                        if _r is None or _r != _r or _b != _b:  # 双哨兵归一
                            _m += 1
                        else:
                            _h += 1
                            if _b != _r:
                                _d += 1
                    print('[QS-QMT log.info] QS_QMT_CLOSE_EQC n=%d hit=%d '
                          'diff=%d miss=%d asc=%s'
                          % (len(_smp), _h, _d, _m,
                             _QS_QMT_ONCE.get('close_asc', -1)))
        except Exception:
            pass
    for _i, code in enumerate(codes):
        row = rows.get(code)
        _qs_progress('query_last_close', _i + 1, len(codes), _t0)
        if not row:
            continue  # 缺数保持 NaN 契约行
        rec = {}
        for lf in fields:
            v = row.get(fmap.get(lf, lf))
            # D-19 修复（2026-10-11）：本地契约 publ_date/end_date = epoch 毫秒
            # 数值（消费方实证：CANSLIM:389 to_datetime(unit='ms') 自转 /
            # weekly_smallcap:154 与 周频三层:150 astype(float)；fall_reversal
            # / tech_etf 不消费）。wrapper 此前 _qs_fin_ms_to_date 过度归一成
            # 'YYYYMMDD' 字符串制造三方错位，且缺失毫秒→None→策略 strftime 产
            # 'NaT' 字符串→astype('Int64') 即 int('NaT') 崩（03:24 复测每 bar
            # get_fundamentals failed: invalid literal for int() 实证）。
            # 修复：原始毫秒值直通（缺失保持 NaN 契约行，消费方 dropna/fillna
            # 天然剔除）；_qs_fin_ms_to_date 函数保留备用但不再于此调用。
            rec[lf] = v
        if table == 'valuation' and 'float_value' in fields:
            cap = row.get('circulating_capital')      # 股 :2376
            # D-27b 件 D：优先查预取表（命中且值非 None → 用之，与逐只取数
            # 同式逐位一致）；未命中或 None → 回落 _qs_last_close 逐只
            # （与现行为逐位一致——五态回落钉死于此）。
            close = _close_map.get(code)
            if close is None:
                close = _qs_last_close(C, code)       # 元（不复权 :122）
            try:
                usable = cap is not None and close is not None
                rec['float_value'] = float(cap) * float(close) if usable else float('nan')
            except (TypeError, ValueError):
                rec['float_value'] = float('nan')
        for k, v in rec.items():
            frame.loc[code, k] = v
    return frame


def _qs_get_fundamentals_batch(table, codes, date=None, fields=None, C=None):
    """批式财务取数（与单式同构）。

    get_financial_data 原生 stockList 批量（07:1839/:1852）——无逐只循环必要，
    直接委托 _qs_get_fundamentals（定稿映射表 + report_type='announce_time'
    钉死口径 + 空→NaN 契约行 + 毫秒→'YYYYMMDD' 归一，全部继承）。
    """
    return _qs_get_fundamentals(table, codes, date=date, fields=fields, C=C)
'''

# ---- wrapper 遮蔽区（机制②：PTrade 原同名遮蔽 + 机制③：keyword/位置双形态）------
_QS_QMT_WRAPPER_ZONE = '''
# ==== QS-QMT wrapper 遮蔽区（机制②：同名遮蔽 + C 捕获）—— M2b 块2 落地 ====
# 同名遮蔽形态参照 source_import.py:448-456（get_history 同名重绑定 + C 捕获）：
# 产物内以 PTrade 原同名定义 wrapper，策略调用点零改动即解析到产物内定义；
# C 捕获统一经 _qs_pick_ctx（显式传参优先，否则模块级 g——init/handlebar 内刷新）。
# 机制③（keyword/位置双形态）：由形参名与本地签名对齐天然承载；
# get_history 双签名识别规则与本地 ptrade_api.py:1407-1423 同款（首参 int →
# count-first 模式）。
# 已接线（14 名）：get_history / get_history_batch / order / order_target_value /
#   get_positions / get_fundamentals / get_fundamentals_batch /
#   filter_stock_by_status / get_Ashares / get_trade_days / get_stock_info（本区）+
#   get_position / get_stock_status / current_price（定义于 EXT 区，不重复）。
# 未接线（转换器 warnings 如实登记「运行期不可用」，不静默）：get_price——
#   日期区间语义（本地签名 ptrade_api.py:1669）超出块2 19 件清单，块3 编排层处置。


def get_history(security=None, count=None, unit='1d', fields=None, frequency=None,
                field=None, security_list=None, fq='pre', include=False,
                fill='nan', is_dict=False, C=None):
    """机制②同名遮蔽：本地 get_history 双签名（ptrade_api.py:1392-1404）。

    签名 A（security-first）：get_history(security, count, unit='1d', fields=None)
    签名 B（count-first，Ptrade 官方）：get_history(count, frequency='1d',
        field='close', security_list=None, ...)——识别规则（本地同款）：
        第一个位置参数为 int → count-first 模式（位置参数重映射）。
    返回：is_dict=True 或多标的 → {code: DataFrame}（E1：日线恒不含执行日 bar）；
    单标的 + is_dict=False → 该标的 DataFrame（无数据 → 空 DataFrame）。
    多标的 + is_dict=False 的本地面板形态未对齐（此处返回 dict）→【M5 实测项】。
    fill 参数仅为签名兼容（QMT fill_data 语义未映射 →【M5 实测项】）。
    """
    if isinstance(security, int):
        _count, _freq, _field, _sec_list = security, count, unit, fields
        count = _count
        unit = _freq or frequency or '1d'
        if field is not None:
            fields = field
        elif _field and _field != '1d':
            fields = _field
        security = security_list if security_list is not None else _sec_list
    if security is None:
        security = security_list
    if security is None:
        return {} if is_dict else pd.DataFrame()
    if count is None:
        count = 20
    if frequency and unit == '1d':
        unit = frequency
    # D-17 修复（2026-10-11）：纯关键字调用形态（count=/frequency=/field=/
    # security_list= 全关键字，无位置参数）不进上方 int 重映射分支——
    # field 关键字被丢弃、fields 恒 None → wrapper 默认 ['close'] →
    # high/volume 根本未请求 → 产物门槛 len(high/volume)<260 全灭（q=0，
    # 03:12 复测实证；H=4414 因 close 列在而自洽）。无条件归一：field
    # 显式给则覆盖 fields（与重映射分支优先级一致，幂等不冲突）。
    if field is not None:
        fields = field
    codes = [security] if isinstance(security, str) else list(security)
    out = _qs_get_history(codes, count, unit=unit, fields=fields, fq=fq,
                          include=include, C=C)
    if not is_dict and len(codes) == 1:
        df = out.get(codes[0])
        return df if df is not None else pd.DataFrame()
    return out


def get_history_batch(security_list, count, unit='1d', fields=None, fq='pre',
                      include=False, is_dict=True, C=None, **kwargs):
    """机制②同名遮蔽（本地 B1 契约 ptrade_api.py:1757-1760）：强制 {code: DataFrame}。"""
    return _qs_get_history_batch(security_list, count, unit=unit, fields=fields,
                                 fq=fq, include=include, C=C)


def order(security, amount, limit_price=None, C=None):
    """机制②同名遮蔽（本地签名 ptrade_api.py:1258）：amount>0 买 / <0 卖（股数）。"""
    return _qs_order(security, amount, C=C)


def order_target_value(security, value, limit_price=None, C=None):
    """机制②同名遮蔽（本地签名 ptrade_api.py:1240）：调仓至目标市值（元）。

    keyword/位置双形态由形参名天然承载（机制③：order_target_value(security=,
    value=) 与位置式皆收）；limit_price 不消费（prType=5 最新价，
    05-枚举常量.md:132）；静默跳过分支（_qs_noop_target 式）见 _qs_order_target_value。
    """
    return _qs_order_target_value(security, value, C=C)


def get_positions(security=None, C=None):
    """机制②同名遮蔽（本地签名 ptrade_api.py:1211）：{code: Position 视图}。"""
    pos = _qs_get_positions(C)
    if security is None:
        return pos
    return dict((k, v) for k, v in pos.items() if k == security)


def get_fundamentals(security, table='valuation', fields=None, date=None,
                     start_year=None, end_year=None, report_types=None,
                     merge_type=None, is_dataframe=False, C=None, **kwargs):
    """机制②同名遮蔽（本地签名 ptrade_api.py:938-940）。

    QMT 映射仅覆盖定稿映射表 3 表（eps/growth_ability/valuation，见
    _QS_QMT_FUNDAMENTALS_EXT）；其余表 → 空 NaN 契约行 + QS_QMT_SEMANTIC_DIFF
    登记行。start_year/end_year/report_types/merge_type 不消费
    （get_financial_data 公告窗口语义，07:1863/:1867）→【M5 实测项】。
    """
    codes = [security] if isinstance(security, str) else list(security or [])
    if table not in ('eps', 'growth_ability', 'valuation'):
        print('QS_QMT_SEMANTIC_DIFF: get_fundamentals table=%r 未入定稿映射表'
              '（eps/growth_ability/valuation）→ 空 NaN 契约行' % (table,))
    return _qs_get_fundamentals(table, codes, date=date, fields=fields, C=C)


def get_fundamentals_batch(security_list, table='valuation', fields=None,
                           date=None, is_dataframe=True, C=None, **kwargs):
    """机制②同名遮蔽（本地签名 ptrade_api.py:1734-1735）。

    get_financial_data 原生 stockList 批量（07:1839/:1852），委托
    _qs_get_fundamentals_batch（定稿映射表 + announce_time 钉死口径全继承）。
    """
    return _qs_get_fundamentals_batch(table, list(security_list or []),
                                      date=date, fields=fields, C=C)


def filter_stock_by_status(stocks, filter_type=None, query_date=None, C=None):
    """机制②同名遮蔽（本地签名 ptrade_api.py:1078）——判定细节见
    _qs_filter_stock_by_status（ST/HALT/DELISTING 三判 + 不可判定保守保留）。"""
    return _qs_filter_stock_by_status(stocks, filter_type=filter_type,
                                      query_date=query_date, C=C)


def get_Ashares(date=None, exclude_bse=None, include_delisted=None, C=None):
    """机制②同名遮蔽（本地签名 ptrade_api.py:1859）。"""
    return _qs_get_ashares(date=date, exclude_bse=exclude_bse,
                           include_delisted=include_delisted, C=C)


def get_trade_days(start_date=None, end_date=None, count=None, C=None):
    """机制②同名遮蔽（本地签名 ptrade_api.py:1801）。

    本地 count=None（区间语义）→ QMT get_trading_dates count=-1（07:3350）。
    """
    n = -1 if count is None else int(count)
    return _qs_get_trade_days(start_date=start_date, end_date=end_date,
                              count=n, C=C)


def get_stock_info(stocks, field=None, C=None):
    """机制②同名遮蔽（本地签名 ptrade_api.py:2472：结果按调用方原码键控）。"""
    lst = [stocks] if isinstance(stocks, str) else list(stocks or [])
    out = {}
    _t0 = _qs_progress_start()  # D-24 进度审计（批 <500 自动静默）
    for _i, s in enumerate(lst):
        out[s] = _qs_get_stock_info(s, C=C)
        _qs_progress('get_stock_info', _i + 1, len(lst), _t0)
    if field:
        keys = [field] if isinstance(field, str) else list(field or [])
        out = dict((c, dict((k, d.get(k)) for k in keys)) for c, d in out.items())
    return out


def _qs_should_run_daily(C):
    """handlebar 前段门控：日线周期=每根日 bar 恒 True（返回 bool）。

    本地 before_trading_start 的「开盘前时点」在 QMT 日线 bar 回调内无对应挂点 →
    每根日 bar 执行一次；时间门控精细化属 M5 实盘域（块2 不发明语义）。
    """
    return True


def _qs_should_run_after(C):
    """handlebar 尾段门控：日线=每根 bar 尾恒 True（返回 bool；M5 实盘域）。"""
    return True
'''

# ---- 别名视图区（机制①；位于 EXT 定义之后保证模块导入期可执行）------------------
_QS_QMT_ALIAS_ZONE = '''
# ---- QS-QMT 别名视图区（机制①：模块级名字）-----------------------------------
# QMT 无模块级 ContextInfo：g/context/data 的真实绑定在 init(C)/handlebar(C) 壳内
# 经 global 刷新（见策略主体生命周期壳 prologue）；此处占位 None 保证模块导入期可执行、
# 名字先行存在（hasattr(g,'x') 守卫天然可用）。log 无 C 依赖，模块级即成品。
g = None
context = None
data = None
log = _qs_log_view()
# run_daily 注册表（规则 i）：QMT 无盘中定时回调面——日线周期下坍缩为
# 「每根日 bar 各回调一次」；注册入表后由 handlebar 壳尾段统一驱动。
_QS_QMT_RUN_DAILY = []
'''

# ---- 模块头（注入序第一段：gbk 头由组装层prepend/替换 + import）------------------
_QS_QMT_MODULE_HEADER = '''\
# ==== QS-QMT auto-generated header（source_import_qmt.py · M2b 架构 D · 块1骨架）====
# 产物落盘物理编码必须为 GBK（与首行 #coding:gbk 声明一致），由写出方负责。
import pandas as pd  # _QS_QMT_FUNDAMENTALS_EXT 消费
import json          # D-30 快照层：快照 JSON 解析（UTF-8）
import hashlib       # D-30 快照层：快照指纹 sha256 前 16 位

# ---- 时区解析垫片（QD-2026-0022，2026-11-05）------------------------------------
# 背景：QMT 内置 Python 缺时区数据时，pandas 解析 'Asia/Shanghai' 抛
#   pytz.UnknownTimeZoneError（KeyError 子类，str() == "'Asia/Shanghai'"）。
#   策略 _compute_eps_factors 内 .dt.tz_convert('Asia/Shanghai') 因此抛错，被
#   外层宽 try 吞掉 => EPS 因子整段空表 => 选股偏离且几乎无告警（真机每次调仓必现）。
# 方案：分级垫片，探测优先（P0），能解析则零副作用直接返回。
#   等价性：中国 1991 年后无夏令时，固定 +08:00 与 Asia/Shanghai 在本回测窗口逐位等价。
# 纪律：三层全失败必须 fail-loud（QS_QMT_TZ_SHIM failed），严禁静默降级。
_QS_QMT_TZ_ALIASES = ('Asia/Shanghai', 'PRC', 'Asia/Chongqing', 'Asia/Harbin', 'CTT')
_QS_QMT_TZ_DONE = None


def _qs_tz_shim(force=False):
    """时区解析垫片：分级注册，探测优先，全失败 fail-loud。force=True 跳过探测（仅单测用）。"""
    global _QS_QMT_TZ_DONE
    if _QS_QMT_TZ_DONE is not None and not force:
        return _QS_QMT_TZ_DONE
    has_pytz = False
    has_zoneinfo = False
    resolve = 'SKIP'
    if not force:
        try:
            import pytz as _p
            has_pytz = True
        except Exception:
            pass
        try:
            import zoneinfo as _z
            has_zoneinfo = True
        except Exception:
            pass
        try:
            pd.Timestamp('2000-01-01', tz='Asia/Shanghai')
            resolve = 'Y'
        except Exception as _e:
            resolve = 'N(%s)' % type(_e).__name__
    _qs_initial = resolve
    n_cache = 0
    level = 'none'
    # P1: 注册 pytz 缓存（pytz 存在但缺命名数据时生效）
    if resolve != 'Y':
        try:
            import pytz as _pytz
            _cst = _pytz.FixedOffset(480)
            for _name in _QS_QMT_TZ_ALIASES:
                _pytz._tzinfo_cache[_name] = _cst
                n_cache += 1
            level = 'P1'
        except Exception:
            pass
    # P2: patch pandas 的 tz 解析入口（原函数存模块属性，避免局部别名调用被判未知 API）
    if resolve != 'Y' and level == 'P1':
        try:
            pd.Timestamp('2000-01-01', tz='Asia/Shanghai')
            resolve = 'P1-Y'
        except Exception:
            try:
                import datetime as _qs_qtdt
                from pandas._libs.tslibs import timezones as _pdtz
                _qs_fixed = _qs_qtdt.timezone(_qs_qtdt.timedelta(hours=8))
                _pdtz._qs_orig_get_tz = _pdtz.maybe_get_tz

                def _qs_patched_get_tz(tz):
                    try:
                        return _pdtz._qs_orig_get_tz(tz)
                    except Exception:
                        if isinstance(tz, str) and tz in _QS_QMT_TZ_ALIASES:
                            return _qs_fixed
                        raise

                _pdtz.maybe_get_tz = _qs_patched_get_tz
                level = 'P2'
            except Exception:
                pass
    # P3: patch zoneinfo 构造器（同上，原构造器存模块属性）
    if resolve not in ('Y', 'P1-Y') and level == 'P2':
        try:
            pd.Timestamp('2000-01-01', tz='Asia/Shanghai')
            resolve = 'P2-Y'
        except Exception:
            try:
                import datetime as _qs_qtdt2
                import zoneinfo as _zi
                _qs_fixed2 = _qs_qtdt2.timezone(_qs_qtdt2.timedelta(hours=8))
                _zi._qs_orig_zoneinfo = _zi.ZoneInfo

                def _qs_patched_zoneinfo(key, *a, **kw):
                    if key in _QS_QMT_TZ_ALIASES:
                        return _qs_fixed2
                    return _zi._qs_orig_zoneinfo(key, *a, **kw)

                _zi.ZoneInfo = _qs_patched_zoneinfo
                level = 'P3'
            except Exception:
                pass
    # 终判 + 探测行（幂等；仅当需要垫片时才输出 => 正常环境保持既有零输出契约）
    if _qs_initial != 'Y':
        if 'Y' in str(resolve):
            print('QS_QMT_TZ_PROBE pytz=%s zoneinfo=%s resolve=%s tzcache=%d level=%s'
                  % ('Y' if has_pytz else 'N', 'Y' if has_zoneinfo else 'N', resolve, n_cache, level))
        else:
            print('QS_QMT_TZ_SHIM failed pytz=%s zoneinfo=%s resolve=%s tzcache=%d level=%s'
                  % ('Y' if has_pytz else 'N', 'Y' if has_zoneinfo else 'N', resolve, n_cache, level))
    _QS_QMT_TZ_DONE = resolve
    return resolve


_qs_tz_shim()

# ---- D-30 PIT 冻结合约快照层（instrument snapshot，2026-10-13）------------------
# 设计：docs/qmt-instrument-snapshot-design.md v0.3（§三=合同）。
# 动机：四消费点（_qs_get_stock_info/_qs_status_flags/_qs_get_ashares/
# _QmtDataBar）读活的本地合约信息表，供应商推送更新该表 -> 跨推送窗口两次
# 回测漂移（含执行层涨跌停判断链）-> 逐位门禁不可判；本层以冻结快照替换数据
# 来源，根治可复现性（非历史 PIT 真相，PIT 三层另案见设计 §七）。
# e5456-D1：内嵌字节常量（仅在 MODULE_HEADER 定义），默认 None=无载荷（沿用
# absent 零输出）；终止发现和自动读取旧本机绝对路径快照。
# 约定优于配置（v1 不参数化）：启用=载荷非空且 enabled:true；禁用=载荷 enabled
# 改 false；刷新=重新生成内嵌载荷 + 重跑回测（三态缓存下运行中变更载荷不生效）。
# 【实盘风险】wrapper 无语境判别能力——载荷存在即任何语境消费（含同机 QMT 实盘
# 运行）：实盘产物须保持默认 None 无载荷。

_QS_QMT_INSTR_SNAP_PATH = ''  # 空字符串路径哨兵（兼容旧断言；永不消费为文件名）
_QS_QMT_INSTR_SNAP_NAME = 'instrument_snapshot.json'  # 逻辑文件名（首次披露用）
_QS_QMT_INSTR_SNAP_PAYLOAD = None  # 内嵌字节常量：None=无载荷(absent)；非空 bytes

# 三态缓存载体：None=未加载；否则 dict(state/records/sha16/n)——四态
# （loaded/disabled/broken/absent）均缓存，运行中变更载荷不生效（须重跑回测）。
# 模块级理由同 _QS_QMT_ONCE（局部变量跨调用丢失；每产物文件独立模块命名空间，
# 多策略同进程加载不串味）。
_QS_QMT_SNAP_STATE = None


def _qs_snapshot_load():
    """D-30 快照惰性单次加载 + 四态缓存（loaded/disabled/broken/absent）。

    判序：载荷为 None -> absent（零输出=默认零漂移）；非法类型 -> broken；
    字节 UTF-8/JSON 解析失败 / records 非 dict -> broken（n=-1）；enabled 非 true
    -> disabled；否则 loaded（records dict 可用）。加载期任何异常一律坍缩为
    broken/absent，不抛出（消费点回落 live）。非 absent 态首印审计行恰一次
    （_QS_QMT_ONCE['snap_print']，定义于 _QS_QMT_FUNDAMENTALS_EXT，调用期
    解析可用）：
      QS_QMT_SNAPSHOT mode=on|off|off(broken) file=<逻辑文件名> sha=<sha256 前16位> n=<len(records) 或 -1>
    """
    global _QS_QMT_SNAP_STATE
    if _QS_QMT_SNAP_STATE is not None:
        return _QS_QMT_SNAP_STATE
    st = {'state': 'absent', 'records': None, 'sha16': None, 'n': -1}
    payload = _QS_QMT_INSTR_SNAP_PAYLOAD
    if payload is not None:
        if not isinstance(payload, bytes):
            # 非法类型（含 bytearray/str/路径等）-> broken（sha 无从而来，占位 '-'）。
            st['state'] = 'broken'
            st['sha16'] = '-'
        else:
            st['sha16'] = hashlib.sha256(payload).hexdigest()[:16]
            try:
                doc = json.loads(payload.decode('utf-8'))
            except Exception:
                doc = None
            if not isinstance(doc, dict) or not isinstance(doc.get('records'), dict):
                # schema 不符（顶层非 dict / records 非 dict）-> broken（n=-1）。
                st['state'] = 'broken'
            elif doc.get('enabled') is not True:
                # enabled 非 true（载荷在=已部署但显式关闭）-> disabled。
                st['state'] = 'disabled'
                st['n'] = len(doc.get('records'))
            else:
                st['state'] = 'loaded'
                st['records'] = doc.get('records')
                st['n'] = len(st['records'])
    _QS_QMT_SNAP_STATE = st
    if st['state'] != 'absent' and 'snap_print' not in _QS_QMT_ONCE:
        _QS_QMT_ONCE['snap_print'] = True
        print('QS_QMT_SNAPSHOT mode=%s file=%s sha=%s n=%d' % (
            'on' if st['state'] == 'loaded'
            else ('off(broken)' if st['state'] == 'broken' else 'off'),
            _QS_QMT_INSTR_SNAP_NAME,
            st['sha16'], st['n']))
    return st


def _qs_instr_detail(code, C=None):
    """快照命中替换访问器（只负责命中替换：不吞任何异常、不调 live）。

    loaded 且码在 records -> 返回 raw dict（冻结值，调用方跳过 live）；
    loaded 但缺码 -> 打印 QS_QMT_SNAPSHOT first_miss=<code>（_QS_QMT_ONCE
    ['snap_first_miss'] 恰一次）后返回 None（调用方回落原 live 路径）；
    其余态（absent/disabled/broken）-> 恒 None。C 仅保持消费点统一传参
    形态（本访问器不消费 C）。
    """
    st = _qs_snapshot_load()
    if st is None or st.get('state') != 'loaded':
        return None
    d = (st.get('records') or {}).get(code)
    if d is None:
        if 'snap_first_miss' not in _QS_QMT_ONCE:
            _QS_QMT_ONCE['snap_first_miss'] = True
            print('QS_QMT_SNAPSHOT first_miss=%s' % (code,))
        return None
    return d


def _qs_instr_list():
    """快照名单访问器（_qs_get_ashares 用；loaded -> sorted 稳定序冻结名单）。

    严禁向 get_stock_list_in_sector 传 realtime（D-31 定谳：回测模式静默
    返回空列表）；本访问器不触 live。其余态（absent/disabled/broken）
    恒 None（调用方回落原 live 路径）。
    """
    st = _qs_snapshot_load()
    if st is None or st.get('state') != 'loaded':
        return None
    return sorted((st.get('records') or {}).keys())
'''

# ---- run_daily 驱动段（规则 i；0 缩进块，由 _shell_body 统一施加缩进）--------------
def _qs_run_daily_drive(func_names: list[str]) -> str:
    """run_daily 驱动段（规则 i；0 缩进块）——逐**函数名字面量**调用。

    不采用「注册表 + 循环变量调用」形态：portability 白名单只认产物内 def /
    白名单 API / builtin，对循环变量发起的调用会被 QMT-API-WHITELIST BLOCK；
    该门禁**不得为通过而放宽**，故驱动以函数名字面量逐个生成
    （与本地 run_daily 每交易日调用一次语义等价）。
    """
    return "\n".join("%s(context)" % n for n in func_names)


# ============================================================================
# QmtSourceConverter —— 改写链（块1 核心）
# 规则编号沿用 M2b 方案：(e) 编码头 / (d) .SS→.SH 归一 / (f) DENY 剥除 /
# (h) 生命周期映射 / (i) run_daily 时间坍缩登记。
# 改写经 _apply_replacements 多趟实施（趟内替换区间互不重叠、自后向前应用），
# 保留原始行序语义。
# ============================================================================

# ---- 注释区不可 gbk 字符的等价 ASCII 转写表（规则 e 扩展；**仅作用于注释**）------
# 动因：策略源码零改动铁律下，源注释含非 gbk 符号（如 ⇒）时只能由转换器转写；
# 源本身合法（非 M2a BOM 式数据损坏），故不触及 fail-closed 门——字符串字面量/
# 标识符内的不可编码字符仍由写盘点抛错（不静默）。
_QS_GBK_ASCII_MAP = {
    "\u21d2": "=>", "\u21d0": "<=", "\u2192": "->", "\u2190": "<-",
    "\u2265": ">=", "\u2264": "<=", "\u2260": "!=", "\u2248": "~=",
    "\u00d7": "x", "\u00f7": "/", "\u00b1": "+/-", "\u221a": "sqrt",
    "\u221e": "inf", "\u2211": "sum", "\u2206": "delta",
    "\u03b1": "alpha", "\u03b2": "beta", "\u03b3": "gamma", "\u03b8": "theta",
    "\u03bb": "lambda", "\u03bc": "mu", "\u03c3": "sigma", "\u03c1": "rho",
    "\u03c9": "omega", "\u0394": "Delta", "\u03a3": "Sigma",
    "\u3000": " ", "\u200b": "",
}

_DENY_APIS = ("set_benchmark", "set_commission")

# ---- 分钟域显式 deny（M3 前置项；与 M2a render_qmt.py:33-61 同构）-----------------
# 判定口径双源：① engine_profile == 'minute-bar-v1'；② 源内 get_history /
# get_history_batch / get_price 的 unit/frequency 关键字字面量 ∈ 分钟集合。
# 口径复制自 source_import.py:3105-3106 `_MINUTE_FREQ_SET` 与 :3109-3130
# `_source_uses_minute_history`——本模块自持，不 import 共享文件（架构 D 零触碰）。
# 依据：M1 §2.2 基准声明「分钟策略（minute-bar-v1）M2 不支持、portability 显式 deny」
#      + render_qmt.py:57-61（spec 路径同款 deny，qmt_minute 模板有意缺席）。
_QMT_MINUTE_FREQ_SET = ("1m", "5m", "15m", "30m", "60m")
_QMT_MINUTE_PROFILE = "minute-bar-v1"
_LIFECYCLE_INIT = "initialize"
_LIFECYCLE_HANDLE = "handle_data"
_LIFECYCLE_BEFORE = "before_trading_start"
_LIFECYCLE_AFTER = "after_trading_end"

# 机制②接线状态（块2 落地后）：
# 已接线 = 产物内存在同名遮蔽 def（_QS_QMT_WRAPPER_ZONE / EXT 区），调用点零改动直达；
# 未接线 = 产物内无定义 → 调用点运行期 NameError，warnings 必须如实登记（不静默）。
_WIRED_WRAPPER_NAMES: frozenset = frozenset({
    "get_history", "get_history_batch", "order", "order_target_value",
    "get_positions", "get_position", "get_fundamentals", "get_fundamentals_batch",
    "filter_stock_by_status", "get_stock_status", "get_Ashares",
    "get_trade_days", "get_stock_info", "current_price",
})
_PENDING_WRAPPER_NAMES: dict[str, str] = {
    # 块2 明确未实现：日期区间语义（本地签名 ptrade_api.py:1669）超出 19 件清单；
    # 调用面命中时 warning「运行期不可用」——不静默（块3 编排层可做调用点改写）。
    "get_price": "_qs_get_price",
}

# PEP263 编码声明探测（仅前两行有效，PEP 263）
_PEP263_RE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-_.a-zA-Z0-9]+)")

# 证券代码字面量（形如 '600000.SS'；大小写后缀兼容）
_SEC_CODE_TOKEN_RE = re.compile(r"\d{6}\.(?:SS|SZ|SH|BJ|XSHG|XSHE|XBJ|XBSE|ss|sz|sh|bj)\b")


def _normalize_code_text(value: str) -> tuple[str, int]:
    """字符串常量内的证券代码 token 经 normalize_to_qmt 归一（.SS→.SH 等）。"""

    def _sub(m):
        new = normalize_to_qmt(m.group(0))
        if new != m.group(0):
            _sub.changed += 1
            return new
        return m.group(0)

    _sub.changed = 0
    return _SEC_CODE_TOKEN_RE.sub(_sub, value), _sub.changed


def _requote_literal(new_value: str, seg: str) -> str:
    """以原字面量的引号风格重建字符串字面量（保守转义）。"""
    if "\n" in new_value or "'''" in seg[:4] or '"""' in seg[:4]:
        return repr(new_value)
    quote = "'" if seg[0] == "'" else '"'
    escaped = (
        new_value.replace("\\", "\\\\")
        .replace(quote, "\\" + quote)
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return quote + escaped + quote


class QmtSourceConverter:
    """QMT source 转换器：持有原源码，产出 QMT 源码（M2b 块1 改写链）。

    三机制：
    ① 别名注入式视图 shim —— 模块级 g/context/data/log 名字 + 视图 EXT，
       天然覆盖 hasattr(g,'name') 守卫；
    ② wrapper 同名遮蔽 + C 捕获 —— 形态参照 source_import.py:448-456
       （get_history 同名重绑定；C 捕获源为 _qs_pick_ctx → 模块级 g）；
    ③ 参数兼容 keyword/位置双形态 —— 块2 随 wrapper 逐件落地。
    """

    def __init__(self, source: str, *, strategy_path: str | None = None):
        self.source = source
        self.strategy_path = strategy_path
        self._errors: list[str] = []
        self._warnings: list[str] = []
        self._actions: list[QmtAction] = []
        # 规则 i：run_daily 注册回调名（pass2 收集 → pass3 生成 handlebar 驱动段）
        self._run_daily_funcs: list[str] = []

    # ------------------------------------------------------------------ utils

    @staticmethod
    def _toplevel_func(tree: ast.Module, name: str) -> ast.FunctionDef | None:
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == name:
                return node
        return None

    def _action(self, action_type: str, rule_id: str, api_name: str,
                line: int, severity: str, message: str) -> None:
        self._actions.append(QmtAction(action_type, rule_id, api_name, line, severity, message))

    # ------------------------------------------------------------------ pass1

    def _pass0_gbk_translit(self, src: str) -> str:
        """(e 扩展) 非 gbk 字符等价 ASCII 转写——范围**严格限定文档载体**：
        ① tokenize COMMENT token；② docstring 节点（模块/类/函数首语句的裸字符串）。

        运行期消费的字符串字面量内的不可编码字符**保持 fail-closed**（写盘点抛错，
        不静默改语义）；仅替换字符、不重建引号。动因：策略源码零改动铁律下，源
        注释/docstring 含非 gbk 符号（如 ⇒）时只能由转换器转写；源本身合法
        （非 M2a BOM 式数据损坏），故不触及 fail-closed 门。
        """
        lines = src.splitlines(keepends=True)
        offsets: list[int] = []
        pos = 0
        for ln in lines:
            offsets.append(pos)
            pos += len(ln)

        spans: list[tuple[int, int]] = []

        def _abs(line: int, col: int) -> int:
            if line - 1 < len(offsets):
                return offsets[line - 1] + col
            return len(src)

        try:
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type == tokenize.COMMENT:
                    spans.append((_abs(tok.start[0], tok.start[1]),
                                  _abs(tok.end[0], tok.end[1])))
        except Exception as exc:
            self._warnings.append("注释 gbk 转写：tokenize 失败 %r——注释面跳过" % (exc,))

        try:
            tree = ast.parse(src)
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                body = getattr(node, "body", None)
                if not isinstance(body, list) or not body:
                    continue
                first = body[0]
                if (isinstance(first, ast.Expr)
                        and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)):
                    doc = first.value
                    spans.append((_abs(doc.lineno, doc.col_offset),
                                  _abs(doc.end_lineno, doc.end_col_offset)))

        replaced: dict[str, int] = {}
        out = src
        for s, e in sorted(set(spans), key=lambda t: -t[0]):
            seg = out[s:e]
            new = seg
            for ch, rep in _QS_GBK_ASCII_MAP.items():
                if ch in new:
                    replaced[ch] = replaced.get(ch, 0) + new.count(ch)
                    new = new.replace(ch, rep)
            if new != seg:
                out = out[:s] + new + out[e:]
        if replaced:
            self._action("gbk_translit", "e", "gbk", 0, "warn",
                         "非 gbk 字符等价 ASCII 转写（注释/docstring）：%s"
                         % ", ".join("%s×%d" % (c, n) for c, n in sorted(replaced.items())))
        return out

    def _pass1_header_codes(self, tree: ast.Module) -> tuple[str, bool]:
        """(e) 编码头替换 + (d) 证券代码字面量归一。返回 (改写后文本, PEP263 是否已替换)。"""
        reps: list[tuple[int, int, int, int, str]] = []
        pep263_replaced = False
        lines = self.source.splitlines(keepends=True)
        for idx in (0, 1):
            if idx >= len(lines):
                break
            m = _PEP263_RE.match(lines[idx].rstrip("\r\n"))
            if m:
                reps.append((idx + 1, 0, idx + 1, len(lines[idx].rstrip("\r\n")),
                             "# (原 PEP263 声明已上移至产物首行 #coding:gbk)"))
                pep263_replaced = True
                self._action("coding_header", "e", m.group(1), idx + 1, "info",
                             "PEP263 编码声明替换为 #coding:gbk（替换非追加）")
                break
        # (d) 字符串常量内证券代码归一（AST 精确到常量 span）
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            new_value, changed = _normalize_code_text(node.value)
            if not changed:
                continue
            seg = ast.get_source_segment(self.source, node)
            if seg is None:
                self._warnings.append(
                    "证券代码常量 span 提取失败，跳过归一（line %d）" % _line_of(node))
                continue
            reps.append((node.lineno, node.col_offset, node.end_lineno, node.end_col_offset,
                         _requote_literal(new_value, seg)))
            self._action("code_normalized", "d", "normalize_to_qmt", _line_of(node), "info",
                         "证券代码字面量归一（%d 处，如 .SS→.SH）" % changed)
        return _apply_replacements(self.source, reps), pep263_replaced

    # ------------------------------------------------------------------ pass2

    def _pass2_deny_rundaily(self, src: str) -> str:
        """(f) DENY 剥除 + (i) run_daily 时间坍缩登记（裸语句整句替换为审计行）。"""
        tree = ast.parse(src)
        aliases = _analyze_aliases(tree)
        reps: list[tuple[int, int, int, int, str]] = []
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            raw = aliases.get(node.func.id, node.func.id)
            if raw in _DENY_APIS:
                if _is_bare_expr_stmt(node, tree):
                    reps.append((node.lineno, node.col_offset, node.end_lineno, node.end_col_offset,
                                 "print('QS_QMT_DENY_REMOVED: %s')" % raw))
                    self._action("deny_removed", "f", raw, _line_of(node), "info",
                                 "DENY API 调用整句剥除并留审计行（QMT 无对应配置面）")
                else:
                    self._warnings.append(
                        "非裸语句形态的 %s(...) 未剥除（line %d）——人工复核" % (raw, _line_of(node)))
            elif raw == "run_daily":
                if _is_bare_expr_stmt(node, tree):
                    ind = " " * node.col_offset
                    func_src = self._run_daily_func_src(node, src)
                    audit = ("print('QS_QMT_SEMANTIC_DIFF: run_daily time collapsed"
                             " to per-daily-bar')")
                    if func_src is None:
                        # 回调实参无法解析：保留审计行并如实登记（不静默丢注册）
                        reps.append((node.lineno, node.col_offset,
                                     node.end_lineno, node.end_col_offset, audit))
                        self._warnings.append(
                            "run_daily 回调实参无法解析（line %d）——回调未注册，"
                            "策略主体在 QMT 侧不会被驱动" % _line_of(node))
                    else:
                        # 规则 i（不丢注册）：记录回调名，由 handlebar 壳尾段逐名驱动
                        # （每根日 bar 一次）；时间坍缩语义差异仍以审计行登记。
                        if func_src.isidentifier():
                            if func_src not in self._run_daily_funcs:
                                self._run_daily_funcs.append(func_src)
                            reps.append((node.lineno, node.col_offset,
                                         node.end_lineno, node.end_col_offset, audit))
                        else:
                            reps.append((node.lineno, node.col_offset,
                                         node.end_lineno, node.end_col_offset, audit))
                            self._warnings.append(
                                "run_daily 回调为非简单标识符表达式 %r（line %d）——"
                                "未驱动，人工复核" % (func_src, _line_of(node)))
                    self._action("semantic_diff", "i", "run_daily", _line_of(node), "warn",
                                 "run_daily 时间坍缩为日频 bar（回调保留注册 + 审计行；"
                                 "QMT 无盘中定时回调面）")
                else:
                    self._warnings.append(
                        "非裸语句形态的 run_daily(...) 未登记坍缩（line %d）——人工复核" % _line_of(node))
        return _apply_replacements(src, reps)

    # ------------------------------------------------------------------ pass3

    @staticmethod
    def _run_daily_func_src(node: ast.Call, src: str) -> str | None:
        """提取 run_daily 的回调实参源码。

        PTrade 形态：run_daily(context, func, time='15:00')——回调为**第 2 个位置实参**；
        亦兼容 func=/func_name=/function= 关键字形态与单实参形态。取不到即返回 None
        （调用方按「未注册」如实登记，不静默丢）。
        """
        cand: ast.AST | None = None
        if len(node.args) >= 2:
            cand = node.args[1]
        else:
            for kw in node.keywords:
                if kw.arg in ("func", "func_name", "function", "callback"):
                    cand = kw.value
                    break
            if cand is None and len(node.args) == 1:
                cand = node.args[0]
        if cand is None:
            return None
        return ast.get_source_segment(src, cand)

    @staticmethod
    def _name_rep(fn: ast.FunctionDef, new_name: str) -> tuple[int, int, int, int, str]:
        prefix_len = 4 if isinstance(fn, ast.FunctionDef) else 10  # 'def ' / 'async def '
        return (fn.lineno, fn.col_offset + prefix_len,
                fn.lineno, fn.col_offset + prefix_len + len(fn.name), new_name)

    @staticmethod
    def _simple_args(fn: ast.FunctionDef) -> list[ast.arg] | None:
        """仅处理纯位置形参（无默认值/可变参/keyword-only）；否则返回 None 不误杀。"""
        a = fn.args
        pos = list(getattr(a, "posonlyargs", [])) + list(a.args)
        if a.defaults or a.vararg or a.kwarg or a.kwonlyargs:
            return None
        if any(kwd is not None for kwd in a.kw_defaults):
            return None
        return pos or None

    def _args_rep(self, fn: ast.FunctionDef) -> tuple[tuple[int, int, int, int, str],
                                                      list[str]] | tuple[None, list[str]]:
        """形参列表整体替换为 C；返回 (替换元组, 原形参名列表)。"""
        pos = self._simple_args(fn)
        if pos is None:
            self._warnings.append("%s 形参形态非纯位置参数，保留原签名（line %d）——人工复核"
                                  % (fn.name, _line_of(fn)))
            return None, [a.arg for a in fn.args.args]
        first, last = pos[0], pos[-1]
        return ((first.lineno, first.col_offset, last.end_lineno, last.end_col_offset, "C"),
                [a.arg for a in pos])

    @staticmethod
    def _prologue(ctx_alias: str | None, data_alias: str | None) -> str:
        """别名视图绑定块（**0 缩进**；由 _shell_body 按函数体缩进统一施加）。"""
        lines = [
            "global g, context, data",
            "g = C",
            "context = _qs_context_view(C)",
            "data = _qs_data_view(C)",
        ]
        if ctx_alias and ctx_alias != "context":
            lines.append(ctx_alias + " = context")
        if data_alias and data_alias != "data":
            lines.append(data_alias + " = data")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _extract_func_body(src: str, fn: ast.FunctionDef) -> str:
        """提取函数体源码并 dedent 到 0 缩进。

        2026-10-08 阻断修复：切片自 body[0] **行首**（含原缩进），dedent 方可正确
        归零；并 strip 首尾空行，供调用方统一 indent。
        """
        lines = src.splitlines()
        seg = "\n".join(lines[fn.body[0].lineno - 1: fn.body[-1].end_lineno])
        return textwrap.dedent(seg).strip("\n")

    @staticmethod
    def _body_rep(src: str, fn: ast.FunctionDef,
                  new_body: str) -> tuple[int, int, int, int, str]:
        """生成「整段函数体替换」元组：锚点起于 body[0] 行首 col 0、止于 body[-1] 行末。

        2026-10-08 阻断修复：原实现以 (body[0].lineno, body[0].col_offset) 为锚点，
        会保留行首缩进并与注入块自身缩进叠加（→8 空格）；且 get_source_segment 返回段
        不含首行缩进，拼接后语句脱体（0 缩进）→ 产物 IndentationError。
        """
        lines = src.splitlines()
        return (fn.body[0].lineno, 0,
                fn.body[-1].end_lineno, len(lines[fn.body[-1].end_lineno - 1]),
                new_body.rstrip("\n"))

    def _gate(self, src: str, fn: ast.FunctionDef, guard: str,
              ctx_alias: str | None, data_alias: str | None) -> str:
        """构造门控块（**0 缩进**）：if <guard>(C): + 别名绑定 + 重缩进的函数体。"""
        alias_lines = []
        if ctx_alias and ctx_alias != "context":
            alias_lines.append(ctx_alias + " = context")
        if data_alias and data_alias != "data":
            alias_lines.append(data_alias + " = data")
        body = self._extract_func_body(src, fn)
        inner = (("\n".join(alias_lines) + "\n") if alias_lines else "") + body
        return "if %s(C):\n" % guard + textwrap.indent(inner, "    ") + "\n"

    def _shell_body(self, src: str, fn: ast.FunctionDef, *,
                    prologue: str = "", gate_before: str = "",
                    gate_after: str = "", drive: str = "") -> str:
        """构造生命周期壳函数体：prologue → 前段门控 → 原函数体 → 尾段门控 → run_daily 驱动。

        各段以 **0 缩进**输入，整体按 fn.body[0].col_offset 统一缩进后返回；
        调用方以 _body_rep 做整段替换（规避局部锚点缩进叠加）。
        """
        pad = " " * fn.body[0].col_offset
        parts: list[str] = []
        if prologue:
            parts.append(prologue.strip("\n"))
        if gate_before:
            parts.append(gate_before.strip("\n"))
        parts.append(self._extract_func_body(src, fn))
        if gate_after:
            parts.append(gate_after.strip("\n"))
        if drive:
            parts.append(drive.strip("\n"))
        return textwrap.indent("\n".join(parts), pad) + "\n"

    def _pass3_lifecycle(self, src: str) -> str:
        """(h) 生命周期映射：initialize→init(C)、handle_data→handlebar(C)、
        before_trading_start→handlebar 前段（_qs_should_run_daily 门控）、
        after_trading_end→handlebar 尾段（_qs_should_run_after 门控）。
        按实有回调映射，缺件不报错不误杀。"""
        tree = ast.parse(src)
        reps: list[tuple[int, int, int, int, str]] = []
        fn_init = self._toplevel_func(tree, _LIFECYCLE_INIT)
        fn_handle = self._toplevel_func(tree, _LIFECYCLE_HANDLE)
        fn_before = self._toplevel_func(tree, _LIFECYCLE_BEFORE)
        fn_after = self._toplevel_func(tree, _LIFECYCLE_AFTER)

        if fn_init is None and fn_handle is None:
            self._warnings.append(
                "未发现生命周期回调（initialize/handle_data 均缺）——策略主体保持原样（S3 缺件不误杀）")

        # --- initialize → def init(C): ---
        if fn_init is not None:
            if fn_init.decorator_list:
                self._warnings.append("initialize 带装饰器，跳过映射（line %d）——人工复核"
                                      % _line_of(fn_init))
            else:
                reps.append(self._name_rep(fn_init, "init"))
                arg_rep, pnames = self._args_rep(fn_init)
                if arg_rep is not None:
                    reps.append(arg_rep)
                prologue = self._prologue(pnames[0] if pnames else None, None)
                reps.append(self._body_rep(
                    src, fn_init,
                    self._shell_body(src, fn_init, prologue=prologue)))
                self._action("lifecycle_rename", "h", "initialize", _line_of(fn_init), "info",
                             "initialize → init(C)，注入别名视图 prologue（g/context/data）")

        # --- before/after 迁移（仅当 handlebar 存在；缺 handle_data 则原地保留 + warning）---
        gate_before = ""
        gate_after = ""
        if fn_handle is not None and (fn_before is not None or fn_after is not None):
            if fn_before is not None and not fn_before.decorator_list:
                _, bp = self._args_rep(fn_before)
                gate_before = self._gate(src, fn_before, "_qs_should_run_daily",
                                         bp[0] if bp else None,
                                         bp[1] if len(bp) > 1 else None)
                reps.append((fn_before.lineno, fn_before.col_offset,
                             fn_before.end_lineno, fn_before.end_col_offset,
                             "# QS_QMT_LIFECYCLE_MOVED: before_trading_start -> handlebar 前段"
                             "（_qs_should_run_daily 门控）"))
                self._action("lifecycle_move", "h", "before_trading_start",
                             _line_of(fn_before), "info",
                             "迁移至 handlebar 前段（_qs_should_run_daily 门控）")
            if fn_after is not None and not fn_after.decorator_list:
                _, ap = self._args_rep(fn_after)
                gate_after = self._gate(src, fn_after, "_qs_should_run_after",
                                        ap[0] if ap else None,
                                        ap[1] if len(ap) > 1 else None)
                reps.append((fn_after.lineno, fn_after.col_offset,
                             fn_after.end_lineno, fn_after.end_col_offset,
                             "# QS_QMT_LIFECYCLE_MOVED: after_trading_end -> handlebar 尾段"
                             "（_qs_should_run_after 门控）"))
                self._action("lifecycle_move", "h", "after_trading_end",
                             _line_of(fn_after), "info",
                             "迁移至 handlebar 尾段（_qs_should_run_after 门控）")
        elif fn_before is not None or fn_after is not None:
            self._warnings.append(
                "存在 before_trading_start/after_trading_end 但缺 handle_data——二者原地保留不迁移"
                "（S3 缺件不误杀）")

        # --- handle_data → def handlebar(C): + prologue + 前段门控 + 尾段门控 ---
        if fn_handle is not None:
            if fn_handle.decorator_list:
                self._warnings.append("handle_data 带装饰器，跳过映射（line %d）——人工复核"
                                      % _line_of(fn_handle))
            else:
                reps.append(self._name_rep(fn_handle, "handlebar"))
                arg_rep, pnames = self._args_rep(fn_handle)
                if arg_rep is not None:
                    reps.append(arg_rep)
                prologue = self._prologue(pnames[0] if pnames else None,
                                          pnames[1] if len(pnames) > 1 else None)
                reps.append(self._body_rep(
                    src, fn_handle,
                    self._shell_body(src, fn_handle, prologue=prologue,
                                     gate_before=gate_before,
                                     gate_after=gate_after,
                                     drive=_qs_run_daily_drive(self._run_daily_funcs))))
                self._action("lifecycle_rename", "h", "handle_data", _line_of(fn_handle), "info",
                             "handle_data → handlebar(C)，注入别名视图 prologue 与前后段门控")
        else:
            # 规则 h（S3 等缺件形态）：源无 handle_data——QMT 侧必须有 handlebar 入口，
            # 否则 run_daily 注册的回调永不驱动、且 portability QMT-LIFECYCLE-SHAPE BLOCK。
            # 合成 handlebar 壳（prologue + run_daily 驱动段），**不改写源内任何函数**。
            if not src.splitlines():
                self._warnings.append("源为空，跳过 handlebar 合成")
            else:
                shell = self._prologue(None, None).strip("\n")
                _drive = _qs_run_daily_drive(self._run_daily_funcs)
                if _drive:
                    shell += "\n" + _drive
                synth = ("\n\ndef handlebar(C):\n"
                         + textwrap.indent(shell, "    ") + "\n")
                last_ln = len(src.splitlines())
                end_col = len(src.splitlines()[last_ln - 1])
                reps.append((last_ln, end_col, last_ln, end_col, synth))
                self._action("lifecycle_synth", "h", "handlebar", last_ln, "warn",
                             "源无 handle_data：合成 handlebar 壳驱动 run_daily 注册回调"
                             "（M5 实测项：真实 bar 节拍与运行期可用性）")
                if fn_init is None:
                    self._warnings.append(
                        "源内 initialize 与 handle_data 均缺——产物仅有合成 handlebar，"
                        "init 需人工补（不误杀）")

        self._check_no_overlap(reps)
        return _apply_replacements(src, reps)

    @staticmethod
    def _check_no_overlap(reps: list[tuple[int, int, int, int, str]]) -> None:
        spans = sorted((sl, sc, el, ec) for sl, sc, el, ec, _ in reps)
        for prev, cur in zip(spans, spans[1:]):
            if (cur[0], cur[1]) < (prev[2], prev[3]):
                raise RuntimeError("改写区间重叠：%r 与 %r" % (prev, cur))

    # ------------------------------------------------------------- assembly

    def _inject_qfq_embed(self, qfq_embed: str) -> str:
        """QFQ 嵌入式快照常量注入（R331 文件版 -> 嵌入式，2026-11-08）。

        读 emit-py 文件**文本原样**（newline='' 防平台 CRLF 翻译；encoding=
        'ascii' 严格——emit 契约纯 ASCII，混入非 ASCII 即 fail-closed）替换
        HISTORY_EXT 内 _QS_QMT_QFQ_EMBED_MARK 标记行。读取失败 / 标记缺失
        （模板漂移）-> RuntimeError（经 convert 改写链失败通道入 errors，不
        静默产出无嵌入产物——标记被无声吞掉时产物将以 absent 态运行，恰是
        本防线的靶点）。
        """
        try:
            with open(qfq_embed, "r", encoding="ascii", newline="") as f:
                embed_src = f.read()
        except (OSError, UnicodeDecodeError) as exc:
            raise RuntimeError("qfq_embed 读取失败 %r: %s" % (qfq_embed, exc))
        if _QS_QMT_QFQ_EMBED_MARK not in _QS_QMT_HISTORY_EXT:
            raise RuntimeError("QFQ 嵌入标记缺失（HISTORY_EXT 模板漂移）：%r"
                               % (_QS_QMT_QFQ_EMBED_MARK,))
        return _QS_QMT_HISTORY_EXT.replace(_QS_QMT_QFQ_EMBED_MARK, embed_src)

    def _inject_eps_embed(self, eps_embed: str, base_src: str) -> str:
        """EPS 嵌入式快照常量注入（QD-2026-0023-E1 段二，2026-11-10）。

        与 _inject_qfq_embed 同范式：读 emit-py **文本原样**（newline='' 防平台
        CRLF 翻译；encoding='ascii' 严格——emit 契约纯 ASCII，混入非 ASCII 即
        fail-closed），替换 HISTORY_EXT 内 EPS 层标记行。base_src 为**已注入 QFQ
        的 history_ext**（EPS 层与 QFQ 层同在 HISTORY_EXT，故在 QFQ 注入结果上
        继续替换）。读取失败 / 标记缺失（模板漂移）-> RuntimeError（经 convert
        改写链失败通道入 errors，不静默产出无嵌入产物——标记被吞则产物恒
        absent 态运行，恰是本防线靶点）。
        """
        try:
            with open(eps_embed, "r", encoding="ascii", newline="") as f:
                embed_src = f.read()
        except (OSError, UnicodeDecodeError) as exc:
            raise RuntimeError("eps_embed 读取失败 %r: %s" % (eps_embed, exc))
        if _QS_QMT_EPS_EMBED_MARK not in base_src:
            raise RuntimeError("EPS 嵌入标记缺失（HISTORY_EXT 模板漂移）：%r"
                               % (_QS_QMT_EPS_EMBED_MARK,))
        return base_src.replace(_QS_QMT_EPS_EMBED_MARK, embed_src)

    def _assemble(self, body_src: str, *, pep263_replaced: bool, diag: bool = False,
                  qfq_embed: str | None = None,
                  eps_embed: str | None = None) -> str:
        """注入序组装：模块头（gbk 头 + import）→ 视图 EXT（先于别名区，保证导入期可执行）
        → 别名视图区 → wrapper 遮蔽区 → 生命周期壳（改写后策略主体）。
        diag=True 时在 wrapper 遮蔽区之后追加因子层诊断块（factor_diag.DIAG_BLOCK，
        2026-11-06 · D 类主因定位，六步①c6699fc ②审通过）——diag=False（默认）
        不向 parts 追加任何内容，产物与既版 byte-identical。
        qfq_embed=<emit-py 路径> 时 HISTORY_EXT 以注入后的文本参与组装（QFQ
        嵌入式快照层，2026-11-08）；默认 None 用原模板，产物与不传参调用
        byte-identical。"""
        parts: list[str] = []
        # (e) 产物首行**恒为** #coding:gbk：PEP 263 声明必须位于首行。原实现对源内
        # 已含声明者不追加（指望被替换的声明就是首行），但策略主体拼接在模块头之后，
        # 致首行被模块头注释占据、声明沉到中部 → portability QMT-GBK-HEADER BLOCK。
        parts.append("#coding:gbk")
        parts.append(_QS_QMT_MODULE_HEADER.strip("\n"))
        history_ext = _QS_QMT_HISTORY_EXT
        if qfq_embed is not None:
            history_ext = self._inject_qfq_embed(qfq_embed)
        if eps_embed is not None:
            history_ext = self._inject_eps_embed(eps_embed, history_ext)
        for ext in (_QS_QMT_LOG_EXT, _QS_QMT_CONTEXT_VIEW_EXT, _QS_QMT_DATA_VIEW_EXT,
                    history_ext, _QS_QMT_POSITION_EXT, _QS_QMT_ORDER_EXT,
                    _QS_QMT_ASHARES_EXT, _QS_QMT_TRADE_DAYS_EXT,
                    _QS_QMT_STOCK_INFO_EXT, _QS_QMT_FUNDAMENTALS_EXT):
            parts.append(ext.strip("\n"))
        parts.append(_QS_QMT_ALIAS_ZONE.strip("\n"))
        parts.append(_QS_QMT_WRAPPER_ZONE.strip("\n"))
        if diag:
            # 因子层诊断（D 类主因定位）：仅 diag=True 注入。注入点必须在
            # _QS_QMT_WRAPPER_ZONE 之后——get_history / get_history_batch 定义于
            # wrapper 遮蔽区，在其之前注入同名包装会被后定义遮蔽致死；DIAG_BLOCK
            # 经 lazy 相对导入取自单一源文件（diag=False 时本 import 不执行）。
            from .factor_diag import DIAG_BLOCK
            parts.append(DIAG_BLOCK.strip("\n"))
        parts.append("# " + "=" * 74)
        parts.append("# ==== 策略主体（QmtSourceConverter 改写；规则 e/d/f/h/i 见 actions 审计） ====")
        parts.append(body_src.strip("\n"))
        return "\n".join(parts) + "\n"

    # ------------------------------------------------------------- aux scans

    def _scan_wrapper_wiring(self, src: str) -> None:
        """机制②接线面扫描（块2 落地后）：
        命中已接线名（_WIRED_WRAPPER_NAMES）→ info action（接线生效审计，逐名一条）；
        命中未接线名（_PENDING_WRAPPER_NAMES）→ warning「运行期不可用」（不静默）。"""
        try:
            tree = ast.parse(src)
        except SyntaxError:
            return
        aliases = _analyze_aliases(tree)
        wired_hit: set[str] = set()
        pending_hit: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                raw = aliases.get(node.func.id, node.func.id)
                if raw in _PENDING_WRAPPER_NAMES:
                    pending_hit.add(raw)
                elif raw in _WIRED_WRAPPER_NAMES:
                    wired_hit.add(raw)
        for name in sorted(wired_hit):
            self._action("wrapper_wired", "m2", name, 0, "info",
                         "机制②同名遮蔽已接线（产物内定义，调用点零改动）")
        for name in sorted(pending_hit):
            self._warnings.append(
                "API %s(...) 未接线机制②同名遮蔽（%s 未实现）——运行期不可用"
                % (name, _PENDING_WRAPPER_NAMES[name]))

    def _resolve_design(self) -> dict | None:
        if not self.strategy_path:
            return None
        try:
            res = find_design_for_strategy(self.strategy_path)
        except Exception as exc:  # 设计档案缺失不阻断转换
            self._warnings.append("design_metadata 解析失败：%r" % (exc,))
            return None
        try:
            return asdict(res)
        except TypeError:
            return getattr(res, "__dict__", {"repr": repr(res)})

    # ------------------------------------------------------------------ entry

    def convert(self, diag: bool = False, qfq_embed: str | None = None,
                eps_embed: str | None = None) -> QmtSourceResult:
        """执行改写链：pass1(e+d) → pass2(f+i) → pass3(h) → 组装 → 自检。

        diag=True 时产物追加因子层诊断块（_assemble）；默认 False = 常规产物
        byte-identical（六产物冻结基线不受影响）。
        qfq_embed=<emit-py 文件路径> 时，把导出脚本（export_qfq_factor_snapshot.py
        --emit-py）产出的 QFQ 快照常量源文本经 _assemble 原样注入 HISTORY_EXT
        快照层（嵌入式三态层，2026-11-08）；默认 None = 不注入，产物与不传参
        调用 byte-identical（快照层保持 absent 态标记注释）。"""
        # pass0：注释/docstring 区不可 gbk 字符 → 等价 ASCII 转写（须先于其余各趟——
        # 后续 pass 均以 self.source 为替换基底，故此处原地更新）
        self.source = self._pass0_gbk_translit(self.source)
        try:
            tree0 = ast.parse(self.source)
        except SyntaxError as exc:
            self._errors.append("源码 AST 解析失败：%s（line %s）" % (exc.msg, exc.lineno))
            return QmtSourceResult(converted_code="", errors=self._errors,
                                   warnings=self._warnings, actions=self._actions,
                                   design_metadata_resolution=None)
        try:
            src1, pep263_replaced = self._pass1_header_codes(tree0)
            src2 = self._pass2_deny_rundaily(src1)
            src3 = self._pass3_lifecycle(src2)
            code = self._assemble(src3, pep263_replaced=pep263_replaced, diag=diag,
                                  qfq_embed=qfq_embed,
                                  eps_embed=eps_embed)
        except RuntimeError as exc:
            self._errors.append("改写链失败：%s" % (exc,))
            return QmtSourceResult(converted_code="", errors=self._errors,
                                   warnings=self._warnings, actions=self._actions,
                                   design_metadata_resolution=None)
        try:
            ast.parse(code)
        except SyntaxError as exc:
            self._errors.append("产物 AST 自检失败：%s（line %s）" % (exc.msg, exc.lineno))
        self._scan_wrapper_wiring(src3)
        design = self._resolve_design()
        return QmtSourceResult(converted_code=code, errors=self._errors,
                               warnings=self._warnings, actions=self._actions,
                               design_metadata_resolution=design)


# ============================================================================
# 模块级编排入口（块2/3）—— source 路径主径的 QMT 分支
# ============================================================================

def _qmt_minute_deny_reason(source: str, engine_profile: str | None) -> str | None:
    """QMT 分钟域 deny 判定——返回命中原因；None = 非分钟域（放行）。

    口径（与 M1 §2.2 基准声明、M2a render_qmt.py:57-61 spec 路径同构）：
    ① profile 面：``engine_profile == 'minute-bar-v1'``；
    ② 源面：``get_history`` / ``get_history_batch`` / ``get_price`` 的 ``unit`` /
       ``frequency`` 关键字字面量 ∈ ``_QMT_MINUTE_FREQ_SET``（AST 精确；AST 解析失败
       时退化为文本字面量探测——与 source_import.py:3120 同款退化策略）。

    deny 语义 = fail-closed 硬门：命中即**不产出** QMT 产物（qmt_minute 模板有意缺席，
    分钟域待后续立项），而非静默按日线转换。
    """
    if engine_profile == _QMT_MINUTE_PROFILE:
        return "engine_profile=%r" % (engine_profile,)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        hits = [f for f in _QMT_MINUTE_FREQ_SET
                if ("'%s'" % f) in source or ('"%s"' % f) in source]
        return ("文本探测命中分钟频率字面量 %s（AST 解析失败退化）" % (hits,)) if hits else None
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
            continue
        if node.func.id not in ("get_history", "get_history_batch", "get_price"):
            continue
        for kw in node.keywords:
            if kw.arg in ("unit", "frequency") \
                    and isinstance(kw.value, ast.Constant) \
                    and isinstance(kw.value.value, str) \
                    and kw.value.value in _QMT_MINUTE_FREQ_SET:
                return ("line %d: %s(..., %s=%r) 命中分钟频率"
                        % (node.lineno, node.func.id, kw.arg, kw.value.value))
    return None


def convert_source_qmt(source_path: str | Path, *, strategy_id: str | None = None,
                       verbose: bool = True,
                       etf_pool_start_date: str | None = None,
                       db_path: str | Path | None = None,
                       exclude_bse: bool = False,
                       engine_profile: str | None = None) -> QmtSourceResult:
    """本地 QuantStudio 策略 → QMT（迅投 XtQuant 内置 Python）source 转换入口。

    编排面与 PTrade 侧 convert_source（source_import.py:5191）同构：
    - 读源：utf-8-sig → gbk 回退（BOM 兼容，PTrade 侧 N1 同款，source_import.py:5210-5216）；
    - strategy_id 缺省 = path.stem.replace('_quantstudio', '')；
    - **不写盘**（写盘由编排层负责，GBK 物理转码在写盘点，见
      QS_QMT_PRODUCT_PHYSICAL_ENCODING）；
    - design_metadata 经 find_design_for_strategy 解析并填入
      design_metadata_resolution（缺失不阻断，warning 登记——见 _resolve_design）；
    - 产出 converted_code（unicode）+ errors / warnings / actions。

    块2 未消费参数（warning 如实登记，不静默）：
    - etf_pool_start_date / db_path：ETF 静态池固化为 PTrade 转换面特性，
      QMT 侧沿用 get_Ashares / sector 动态池（见 _QS_QMT_ASHARES_EXT）；
    - exclude_bse：'沪深A股' sector 自身即沪深口径（07:3297）；
    - engine_profile：**已消费**——分钟域 deny 判定（minute-bar-v1 → fail-closed BLOCK）。
    """
    path = Path(source_path)
    try:
        source_code = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        try:
            source_code = path.read_text(encoding="gbk")
        except UnicodeDecodeError as exc:
            return QmtSourceResult(converted_code="",
                                   errors=["文件编码无法识别: %s" % (exc,)],
                                   warnings=[], actions=[])
    if strategy_id is None:
        strategy_id = path.stem.replace("_quantstudio", "")

    # 分钟域显式 deny（fail-closed 硬门；M3 前置项）——命中即不产出产物，不静默降级为日线
    deny = _qmt_minute_deny_reason(source_code, engine_profile)
    if deny is not None:
        if verbose:
            print("[convert_source_qmt] strategy_id=%s BLOCKED: QMT-MINUTE-DENY (%s)"
                  % (strategy_id, deny))
        return QmtSourceResult(
            converted_code="",
            errors=["QMT-MINUTE-DENY: 分钟域为显式 deny 域（M1 §2.2 基准声明；qmt_minute 模板"
                    "有意缺席，分钟域待立项）——%s。已 fail-closed 阻断，未按日线静默转换。"
                    % deny],
            warnings=[], actions=[])

    converter = QmtSourceConverter(source_code, strategy_path=str(path))
    result = converter.convert()
    notes = []
    if etf_pool_start_date is not None:
        notes.append("etf_pool_start_date=%r 未消费（QMT 侧 ETF 池沿用 sector 动态池，"
                     "静态池固化为 PTrade 转换面特性）" % (etf_pool_start_date,))
    if db_path is not None:
        notes.append("db_path=%r 未消费（QMT 侧无 etf_basic 固化查询面）" % (str(db_path),))
    if exclude_bse:
        notes.append("exclude_bse=True 未消费（'沪深A股' sector 自身即沪深口径，07:3297）")
    if engine_profile is not None:
        notes.append("engine_profile=%r 已消费于分钟域 deny 判定（M3 前置；非 minute-bar-v1 "
                     "profile 在 QMT 侧无其他差异面）" % (engine_profile,))
    for note in notes:
        result.warnings.append("convert_source_qmt: " + note)
    if verbose:
        print("[convert_source_qmt] strategy_id=%s errors=%d warnings=%d actions=%d "
              "code=%d chars" % (strategy_id, len(result.errors), len(result.warnings),
                                 len(result.actions), len(result.converted_code)))
    return result
