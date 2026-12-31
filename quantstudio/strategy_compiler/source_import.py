# -*- coding: utf-8 -*-
"""source_import：本地策略源码 → PTrade 代码转换器（source entry 支线 A）。

规格：私募工作文件/QuantStudio本地策略转ptrade模块开发/02-source_import模块规格.md（v1.1）
规则来源：portability_rules.py（单一来源，与 validate_ptrade_portability 共用）

设计要点（审核意见 H2/H3/G1 落实）：
- AST 定位 + 行级文本改写（禁止纯正则全文替换，防误伤字符串/注释）
- 别名表归一化后再匹配（H3）
- REMOVE 分档：档 1 裸语句删行 / 档 2 内嵌改等价字面量 / 档 3 BLOCK（H2）
- FQ 归一化只按 NORMALIZE_RULES 的 grade 执行（G1：dypre→NORMALIZE 有证据、dypost→WARN_KEEP）
- MyTT/A股规则：用到才注入 + 前缀重命名 + 非 1:1 标记（D1）
- 幂等性：INJECTED_MARKER 标记，二次转换零动作
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .portability_rules import (
    DENY_BLOCK,
    DENY_REMOVE,
    DENY_SHIM,
    GET_PRICE_DROP_PARAMS,
    INJECTED_MARKER,
    LOCAL_ONLY_PASSTHROUGH_BLOCK,
    MYTT_FUNCTIONS,
    ASHARE_RULES_FUNCTIONS,
    NORMALIZE_RULES,
    PTRADE_PROFILE_MARKER,
    PTRADE_REGISTERED_WARN,
)
# ============================================================================
# 数据结构（02 规格 §1）
# ============================================================================


@dataclass
class ConversionAction:
    """一次转换动作的留痕记录。"""

    action_type: str  # REMOVE | DEGRADE | REWRITE | SHIM | NORMALIZE | INJECT | KEEP_COMMENT
    rule_id: str
    api_name: str
    line: int
    severity: str  # BLOCK | WARN | INFO
    old_text: str = ""
    new_text: str = ""
    message: str = ""


@dataclass
class SourceImportResult:
    converted_code: str
    actions: list[ConversionAction] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    coverage: dict = field(default_factory=dict)
    reverse_spec: Optional[dict] = None
    spec_inference_notes: list[str] = field(default_factory=list)
    # 2026-09-09 design_metadata 可信解析结果（docs/design-metadata-auto-profile-design.md v4）
    design_metadata_resolution: Optional[dict] = None


# ============================================================================
# 注入源码常量（helper 提取自 templates/ptrade_daily.py.j2）
# ============================================================================

_PTRADE_HELPERS = '''
{marker}
def _lookup_history_item(history, code):
    if history is None:
        return None
    try:
        return history[code]
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    target = _bare_code(code)
    try:
        keys = history.keys()
    except AttributeError:
        return None
    for key in keys:
        if _bare_code(key) == target:
            try:
                return history[key]
            except Exception:
                return None
    return None


def _extract_history_field(history_item, field):
    if history_item is None:
        return np.asarray([], dtype=object)
    try:
        values = history_item[field]
    except (KeyError, IndexError, TypeError, ValueError):
        return np.asarray([], dtype=object)
    if hasattr(values, 'values'):
        values = values.values
    return np.asarray(values, dtype=object)


def _bare_code(code):
    return str(code).strip().upper().split('.')[0]


def _finite_float(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if np.isfinite(result) else None


def _finite_series(values):
    converted = []
    for value in np.asarray(values, dtype=object).reshape(-1):
        number = _finite_float(value)
        converted.append(number if number is not None else np.nan)
    return np.asarray(converted, dtype=float)


def _get_ma(close_array, num):
    if len(close_array) < num:
        return None
    value = close_array[-num:].mean()
    return round(value, 2) if np.isfinite(value) else None


def _portfolio_total_value(context):
    portfolio = context.portfolio
    for name in ('total_value', 'portfolio_value', 'total_asset'):
        value = getattr(portfolio, name, None)
        if value is not None:
            try:
                value = float(value)
                if np.isfinite(value) and value > 0:
                    return value
            except (TypeError, ValueError):
                pass
    market_value = sum(
        float(getattr(position, 'market_value', 0) or 0)
        for position in portfolio.positions.values()
    )
    return float(portfolio.cash) + market_value


def _qs_shape_check(api_name, expected, actual):
    """P-D10 运行时首调形状自检（三道防线③）：返回形态不符 → QS_SHIM_SHAPE_VIOLATION
    显性警报（log 不抛错不阻断），封"平台日后行为漂移"场景。所有注入 wrapper/shim
    首调用点挂接；expected: dataframe / dict / list / df_or_dict。"""
    _ok = False
    try:
        if expected == 'dataframe':
            _ok = hasattr(actual, 'columns') and hasattr(actual, 'index')
        elif expected == 'dict':
            _ok = isinstance(actual, dict)
        elif expected == 'list':
            _ok = isinstance(actual, (list, tuple))
        elif expected == 'df_or_dict':
            _ok = ((hasattr(actual, 'columns') and hasattr(actual, 'index'))
                   or isinstance(actual, dict))
        else:
            _ok = True
    except Exception:
        _ok = False
    if not _ok:
        try:
            log.warning('QS_SHIM_SHAPE_VIOLATION %s expected=%s actual=%s'
                        % (api_name, expected, type(actual).__name__))
        except Exception:
            pass
    return _ok
'''



# 公共 helper（无条件注入，2026-09-01）：行业段（_qs_finance_pool/get_industry）依赖
# _qs_g_obj，但定义原在 fundamentals 段——策略不用 get_fundamentals 时注入缺失
# → 产物调用悬空（PyQt 转 PTrade LOCAL-API-WHITELIST BLOCK）。移为无条件注入。
_QS_COMMON_EXT = '''
{marker_common}
def _qs_g_obj():
    """平台全局 g 安全引用（策略平台 g 为全局 API；本地/测试无 g → None 不炸）。"""
    try:
        return g
    except NameError:
        return None
'''
_QS_HISTORY_WRAPPER = '''
{marker}
# 方向 B（2026-08-13 平台实证）：PTrade get_history 返回 numpy structured array，
# 统一转为 DataFrame（PTrade pandas 1.5.3 可用）。策略代码可用全部 pandas API。
# 字段名中枢（2026-08-13 平台实证 etf_theme_rotation：invalid field ['amount'],
# valid fields 含 'money' 无 'amount'（成交额）；preClose → preclose 前收大小写）：
# 请求时 本地 → PTrade，返回时 PTrade → 本地，双向映射策略代码零改动。
import pandas as _qs_pd
import numpy as _qs_np

# 本地字段名 → PTrade 字段名（请求时映射）
_QS_FIELD_TO_PTRADE = {{
    'amount': 'money',
    'preClose': 'preclose',
}}
# PTrade 列名 → 本地列名（返回时映射，含 datetime→time）
_QS_COL_TO_LOCAL = {{
    'datetime': 'time',
    'money': 'amount',
    'preclose': 'preClose',
}}
# pctChg 可移植（2026-09-01 平台实证回归）：PTrade 合法字段无 pctChg → 请求侧剔除、
# 返回侧由 close/preClose 合成（与本地引擎 aligner 同口径 (close/preClose−1)×100）。
# 标志记录本次请求是否含 pctChg（每次请求先复位，_qs_to_dataframe 消费）。
_QS_REQ_PCT = False

def _qs_to_dataframe(item):
    """structured array / DataFrame → 本地列名（money→amount、preclose→preClose 等）。
    D4-S7（2026-08-27 平台实证）：get_history 可能直接返回带日期 index 的 DataFrame，
    DataFrame 分支同样必须做列名映射，否则策略 _extract_history_field 取列得到空数组。
    """
    _df = None
    if isinstance(item, _qs_np.ndarray) and hasattr(item, 'dtype') and hasattr(item.dtype, 'names'):
        _df = _qs_pd.DataFrame(item)
    elif isinstance(item, _qs_pd.DataFrame):
        _df = item
    if _df is not None:
        # 列名统一映射：PTrade → 本地（datetime→time / money→amount / preclose→preClose）
        _rename = {{k: v for k, v in _QS_COL_TO_LOCAL.items()
                    if k in _df.columns and v not in _df.columns}}
        if _rename:
            _df = _df.rename(columns=_rename)
        # pctChg 合成（2026-09-01 平台实证回归）：请求含 pctChg 且返回无此列时，
        # 由 close/preClose 基列合成 (close/preClose−1)×100；fail-soft（异常/缺基列→不合成）。
        if _QS_REQ_PCT and 'pctChg' not in _df.columns \
                and 'close' in _df.columns and 'preClose' in _df.columns:
            try:
                _prec = _df['preClose'].astype(float)
                _ok = _prec > 0
                _pct = _qs_pd.Series(_qs_np.nan, index=_df.index)
                _pct[_ok] = (_df.loc[_ok, 'close'].astype(float) / _prec[_ok] - 1.0) * 100.0
                _df['pctChg'] = _pct
            except Exception:
                pass
        return _df
    return item

# v3（2026-09-01 平台实证第三轮）：分钟频率平台不支持 preclose 字段（INFO 刷屏实证）
# → 返回侧由日线昨收合成 preClose 列（include=False 日线末行 close = 上一交易日收盘，
# 与本地分钟 preClose 语义一致）；本地/平台返回若已含 preClose → guard 短路零影响。
# QS_MINUTE_DIAG：分钟路径首次调用打一条形状诊断（平台分钟数据可观测性）。
# 版本自标识（2026-09-02：三次平台验证版本错位根治——diag 行内嵌版本号，平台日志直接可读）
_QS_WRAPPER_VERSION = "20260903-v10.4"
_QS_REQ_PREC_MIN = False
_QS_MINUTE_DIAG_DONE = False
_QS_MINUTE_SYNTH_LOGGED = False
_QS_PREC_CACHE = {{}}
_QS_LAST_SYNTH_INFO = {{}}

# v10（2026-09-03 立项方案 data[code] 分钟 bar 捕获与合成）：
# 平台回测分钟 include 双模式均不可安全表达"上一已完成 bar"（False=昨日 bar /
# True=含未来 bar，known-limitation 实证定谳）→ handle_data 回调参数 data[code]
# 是唯一正确的"当前已完成 bar"来源（触发时点=当前 bar 刚完成，天然无未来函数，
# 本地 DataDict 与平台 BarData 语义同构）→ 捕获 data 引用，wrapper 分钟路径
# 返回侧合成"当前 bar"追加至返回体，策略 closes[-1]=今日盘中价，源码零改动。
_QSRuntimeDataState = type("_QSRuntimeDataState", (), {{"data": None}})


def _qs_capture_data(*rt_args):
    """handle_data 入口捕获 data（及可选 context）引用（O(1)，每回调刷新）。

    v10.3：签名 (context, data) / (data) 双兼容——注入行传 (context, data)；
    context 同时落 _QS_RUNTIME_CTX（订单扩展未注入捕获行时兜底，供合成日期守卫）。
    """
    try:
        if len(rt_args) >= 2:
            _ctx, _dt = rt_args[0], rt_args[1]
        elif rt_args and rt_args[0] is not None and hasattr(rt_args[0], "keys"):
            _ctx, _dt = None, rt_args[0]
        else:
            _ctx, _dt = (rt_args[0], None) if rt_args else (None, None)
        if _dt is not None:
            _QSRuntimeDataState.data = _dt
        if _ctx is not None:
            global _QS_RUNTIME_CTX
            _QS_RUNTIME_CTX = _ctx
    except Exception:
        pass


def _qs_synth_minute_bar_from_data(code, df):
    """v10：分钟返回体合成"当前已完成 bar"（来源=捕获的 data[code]，本地 DataDict /
    平台 BarData 双端同构；逐属性 fail-soft 探测，缺失置 NA）。

    去重：返回体末 bar 时间 == data bar 时间 → 已含今日 bar，跳过（本地引擎
    include 语义正确时自然短路，零行为变化）。
    根因叙事（第二十一轮三元组定谳，权威口径）：第二十轮假阳性的真根因是
    平台 BarData.preclose 返回 0.0 伪值（穿透策略 g.prev_close 回退 → lp=0.0 →
    恒真触发）；data[code] 本身提供**今日** bar（t=2026-07-01 09:31 三元组实证，
    close=今日盘中价）——早期"昨日 stale bar"假说已被本轮证据推翻。
    v10.3 日期守卫定位=防御性（防数据面未来任何滞后/漂移形态回归，当前平台
    实证不触发）；已实证修复=合成行 omit preClose（见 v10.4 注释）。
    守卫：bar 日期 == 当前交易日（_QS_RUNTIME_CTX.current_dt）才合成；stale bar
    拒绝（fail-open 返回体保持原样）。返回 (df, flag)，
    flag ∈ True / False / 'stale-bar'。
    """
    if df is None or not isinstance(df, _qs_pd.DataFrame):
        return df, False
    _rt = _QSRuntimeDataState.data
    if _rt is None:
        return df, False
    try:
        _bar = None
        try:
            _bar = _rt[code]
        except Exception:
            _bare = str(code).split(".")[0]
            for _k in _rt.keys():
                if str(_k).split(".")[0] == _bare:
                    _bar = _rt[_k]
                    break
        if _bar is None:
            return df, False
        # 逐属性 fail-soft 探测（本地 BarData 属性 / 平台 BarData 属性 / dict 键）
        def _attr(obj, names):
            for n in names:
                try:
                    v = getattr(obj, n, None)
                    if v is None and hasattr(obj, "get"):
                        v = obj.get(n, None)
                    if v is not None:
                        return v
                except Exception:
                    pass
            return None
        _c = _attr(_bar, ("close", "price"))
        if _c is None:
            return df, False
        try:
            _c = float(_c)
        except Exception:
            return df, False
        if _c != _c or _c <= 0:
            return df, False
        _t = _attr(_bar, ("dt", "time", "day_str"))
        # v10.3 日期守卫：bar 日期 ≠ 当前交易日 → stale bar 拒绝合成（fail-open）
        _cur_d = None
        try:
            _cdt = getattr(_QS_RUNTIME_CTX, "current_dt", None)
            if _cdt is not None:
                _cur_d = _qs_bar_date(_cdt)
        except Exception:
            pass
        _bar_d = _qs_bar_date(_t) if _t is not None else None
        if _cur_d and _bar_d and _bar_d != _cur_d:
            return df, "stale-bar"
        # 去重：返回体末 bar 时间与 data bar 时间一致 → 已含今日 bar，短路
        if "time" in df.columns and len(df) > 0:
            try:
                _lt = df["time"].iloc[-1]
                _lt_s = str(int(_lt)) if not isinstance(_lt, str) else _lt.replace("-", "").replace(" ", "").replace(":", "")
                _t_s = str(_t)
                _t_s = _t_s.replace("-", "").replace(" ", "").replace(":", "")
                if _t_s[:8] == _lt_s[:8]:
                    return df, False  # 末 bar 已是当日（引擎 include 语义正确）→ 短路
            except Exception:
                pass
        _row = {{"close": _c}}
        for _nm, _al in (("open", ("open",)), ("high", ("high",)),
                         ("low", ("low",)), ("volume", ("volume",))):
            _v = _attr(_bar, _al)
            if _v is not None:
                try:
                    _row[_nm] = float(_v)
                except Exception:
                    pass
        # v10.4（第二十一轮三元组定谳）：**omit preClose**——平台 BarData.preclose 返回
        # 0.0 伪值（preclose=0.0 实证），写入合成行 → prev_close=0.0 穿透 g.prev_close
        # 回退 → lp=0.0 → last_close>=0 恒真 → 无条件假阳性触发。omit 后由 v3 日线
        # 昨收合成统一填充（6.12 → lp=6.73 → 全部候选 last_close < lp → 负向正确；
        # v3 日线窗口双态均安全：06-30 close=6.12 或含今日 07-01 close=6.08 都 ≥ 涨停
        # 基准所需，不会触发）。
        if _t is not None:
            _row["time"] = _t
        # 三元组审计（v10.3，审核定位要求 1）：合成成功时记录 close/preclose/time
        try:
            _pv = _row.get("preClose")
            _QS_LAST_SYNTH_INFO[code] = (str(_t), _c, _pv)
        except Exception:
            pass
        df = pd_concat_one(df, _row)
        return df, True
    except Exception:
        return df, False


def pd_concat_one(df, row):
    """向 DataFrame 追加一行（dict），保持列并集；ignore_index。"""
    try:
        return _qs_pd.concat([df, _qs_pd.DataFrame([row])], ignore_index=True)
    except Exception:
        return df


def _qs_bar_date(v):
    """bar 时间 → 'YYYYMMDD'（int/str/datetime 兼容，fail-soft None）。"""
    try:
        if hasattr(v, "strftime"):
            return v.strftime("%Y%m%d")
        _s = v if isinstance(v, str) else str(int(v))
        _s = _s.replace("-", "").replace(" ", "").replace(":", "")
        return _s[:8] or None
    except Exception:
        return None


def _qs_synth_minute_preclose(df, code, fq):
    """分钟 df 无 preClose 列时由日线昨收合成（fail-soft：任一步失败保持原 df）。"""
    if df is None or not isinstance(df, _qs_pd.DataFrame) or "preClose" in df.columns \
            or "close" not in df.columns or len(df) == 0:
        return df
    try:
        _tvals = df["time"].values if "time" in df.columns else df.index.values
        _ds = _qs_bar_date(_tvals[-1])
        if not _ds:
            return df
        _key = (code, _ds)
        if _key not in _QS_PREC_CACHE:
            # 裸字符串形态（平台已实证唯一有效形态；security 关键字形态违反平台契约）
            _dd = _QSHistoryState.orig(2, frequency="1d", field=["close"],
                                       security_list=code, fq=fq, include=False)
            _dd = _qs_to_dataframe(_dd)
            if isinstance(_dd, dict):
                _dd = _dd.get(code)
            if _dd is None or not isinstance(_dd, _qs_pd.DataFrame) \
                    or len(_dd) == 0 or "close" not in _dd.columns:
                return df
            _QS_PREC_CACHE[_key] = float(_dd["close"].iloc[-1])
        df["preClose"] = float(_QS_PREC_CACHE[_key])
    except Exception:
        pass
    return df

# 保存原始 get_history 引用：类属性承载（属性调用不被静态 API 白名单拦截，
# 模块级别名函数 _qs_original_get_history(...) 会被 validate_local_strategy 判 BLOCK）
class _QSHistoryState:
    orig = None

_QSHistoryState.orig = get_history

# 重新绑定 get_history：请求前字段名映射（本地 → PTrade）+ 返回转 DataFrame
def get_history(*args, **kwargs):
    global _QS_REQ_PCT, _QS_REQ_PREC_MIN, _QS_MINUTE_DIAG_DONE, _QS_MINUTE_SYNTH_LOGGED
    _field = kwargs.get('field') or kwargs.get('fields')
    _QS_REQ_PCT = False
    _QS_REQ_PREC_MIN = False
    _freq = str(kwargs.get('frequency') or kwargs.get('unit') or '1d')
    _is_minute = _freq in ('1m', '5m', '15m', '30m', '60m',
                           '1min', '5min', '15min', '30min', '60min')
    if _field:
        _is_list = isinstance(_field, list)
        _items = _field if _is_list else [_field]
        _QS_REQ_PCT = 'pctChg' in _items
        # 请求侧剔除平台合成字段 pctChg（PTrade 合法字段无 pctChg，返回侧再合成）；
        # 剔除后为空 → 兜底 ['close']（与 trade_date 门控版同规则）
        _mapped = [_QS_FIELD_TO_PTRADE.get(f, f) for f in _items if f != 'pctChg']
        if not _mapped:
            _mapped = ['close']
        # 平台返回列 = 请求列（2026-09-01 平台实证）：pctChg 剔除后，须注入 preclose 基列
        # 供返回侧由 close/preClose 合成 pctChg（本地引擎返回全列故本地不受影响）
        if _QS_REQ_PCT and 'preclose' not in _mapped:
            _mapped.append('preclose')
        # 分钟频率请求 preclose：v7（2026-09-02 平台实证第七轮 omap_keys=[] 定谳）——
        # 平台分钟含不支持字段 preclose → 静默返回空 OrderedDict（日线含不支持字段则抛错
        # skip）→ 分钟请求侧必须剥离 preclose（仅发 close），preClose 由 v3 日线昨收合成补回
        _QS_REQ_PREC_MIN = _is_minute and 'preclose' in _mapped
        if _QS_REQ_PREC_MIN and 'preclose' in _mapped:
            _mapped.remove('preclose')
        # v9（2026-09-03 用户评审）：v8 曾将分钟 include 改写 True——存未来函数风险
        # （平台 include=True 语义未实证：若返回当日含当前时点后 bar → 未来函数），
        # **回退改写**（主请求保持 include=False，行为保守无风险）；
        # 平台 include 语义改由 QSPROBE 探针实证（仅首调观测，双形态各一次）。
        if 'field' in kwargs:
            kwargs['field'] = _mapped if _is_list else _mapped[0]
        if 'fields' in kwargs:
            kwargs['fields'] = _mapped if _is_list else _mapped[0]
    # v4（2026-09-01 平台实证第四轮）：平台分钟 get_history 对「security_list 列表 + is_dict=True」
    # 返回空 dict（QS_MINUTE_DIAG keys=0 实证），而「裸字符串 security_list + is_dict=True」
    # 日线已实证有效（第一轮 hist 键正确）→ 与门控版 D4-S7 R1 同构：is_dict 走逐码路径
    # （裸字符串形态），拼 code→DataFrame dict，策略代码零改动。
    _is_dict = bool(kwargs.pop('is_dict', False))
    _secs = kwargs.pop('security_list', None)
    if _secs is None:
        _secs = kwargs.pop('security', None)
    if _secs is None and args and isinstance(args[0], (str, list, tuple)):
        # 本地风格位置 security（策略零改动：get_history(codes, count=3, ...)）
        _secs = args[0]
        args = ()
    if isinstance(_secs, str):
        _secs = [_secs]
    if _is_dict and _secs:
        _out = {{}}
        for _s in _secs:
            _kw = dict(kwargs)
            # 裸字符串形态（平台已实证唯一有效形态；security 关键字形态违反平台契约）
            _kw['security_list'] = _s
            try:
                _item = _QSHistoryState.orig(*args, **_kw)
            except Exception:
                _item = None
            _out[_s] = _qs_to_dataframe(_item)
    elif _secs:
        _kw = dict(kwargs)
        _kw['security_list'] = _secs
        _result = _QSHistoryState.orig(*args, **_kw)
        if isinstance(_result, dict):
            _out = {{k: _qs_to_dataframe(v) for k, v in _result.items()}}
        else:
            _out = _qs_to_dataframe(_result)
    else:
        _result = _QSHistoryState.orig(*args, **kwargs)
        if isinstance(_result, dict):
            _out = {{k: _qs_to_dataframe(v) for k, v in _result.items()}}
        else:
            _out = _qs_to_dataframe(_result)
    if _QS_REQ_PREC_MIN:
        if not _QS_MINUTE_DIAG_DONE:
            _QS_MINUTE_DIAG_DONE = True
            try:
                if isinstance(_out, dict):
                    _k0 = next(iter(_out), None)
                    _df0 = _out.get(_k0)
                    # v5（2026-09-01 平台实证第五轮）：平台分钟逐码返回体可能是 OrderedDict
                    # 形态（非 DataFrame/ndarray）→ 打印其键（字段名）供结构判定
                    if _df0 is not None and hasattr(_df0, 'columns'):
                        # v7.2/v7.3：末 bar 时间戳 + close 全数组（判定平台分钟 include 语义：
                        # closes 序列=今日盘中价 → 语义正常；=昨日尾盘价 → include 错位实锤，
                        # 由本地 stock_minutes 真实行情对照定谳）
                        _last_t = None
                        _last_c = None
                        _closes = None
                        try:
                            if 'time' in _df0.columns:
                                _last_t = _df0['time'].iloc[-1]
                            if 'close' in _df0.columns:
                                _last_c = _df0['close'].iloc[-1]
                                _closes = [round(float(x), 3)
                                           for x in _df0['close'].tolist()]
                        except Exception:
                            pass
                        _desc = "cols=%s rows=%d last_t=%s last_close=%s closes=%s" % (
                            list(_df0.columns), len(_df0), _last_t, _last_c, _closes)
                    elif _df0 is not None and hasattr(_df0, 'keys'):
                        try:
                            _desc = "omap_keys=%s" % (list(_df0.keys())[:8],)
                        except Exception:
                            _desc = "type=%s" % type(_df0).__name__
                    else:
                        _desc = "type=%s" % type(_df0).__name__
                    log.info("QS_MINUTE_DIAG v=%s code=%s keys=%d %s" % (
                        _QS_WRAPPER_VERSION, _k0, len(_out), _desc))
                    # v9 QSPROBE：分钟 include 语义双形态探针（仅首调一次、纯观测、不参与
                    # 策略逻辑）——include=False 与 include=True 各发一次同参调用，打印返回
                    # bars 的时间戳范围与列名，实证平台分钟 include 语义（含未来?/含今日?）。
                    try:
                        _kf = _freq if 'frequency' in kwargs or 'unit' in kwargs else '1m'
                        _ksecs = _k0
                        _probe_log = []
                        for _inc in (False, True):
                            try:
                                _pr = _QSHistoryState.orig(
                                    kwargs.get('count', 3), frequency=_kf,
                                    field=['close'], security_list=_ksecs,
                                    fq=kwargs.get('fq', 'pre'), include=_inc)
                                _pr = _qs_to_dataframe(_pr)
                                if isinstance(_pr, dict):
                                    _pr = _pr.get(_ksecs)
                                if _pr is not None and hasattr(_pr, 'columns'):
                                    if 'time' in _pr.columns:
                                        _ts = [str(x) for x in _pr['time'].tolist()]
                                        _probe_log.append("%s:%s" % (_inc, _ts))
                                    else:
                                        # v9.1：补 close 值（无 time 列时靠值对照本地行情
                                        # 判定 bar 归属——今日盘中价 vs 昨日封板价）
                                        _cl = None
                                        try:
                                            if 'close' in _pr.columns:
                                                _cl = [round(float(x), 3)
                                                       for x in _pr['close'].tolist()]
                                        except Exception:
                                            pass
                                        _probe_log.append(
                                            "%s:notime rows=%d closes=%s" % (
                                                _inc, len(_pr), _cl))
                                elif _pr is not None and hasattr(_pr, 'keys'):
                                    _probe_log.append("%s:omap_keys=%s" % (
                                        _inc, list(_pr.keys())[:8]))
                                else:
                                    _probe_log.append("%s:type=%s" % (
                                        _inc, type(_pr).__name__))
                            except Exception as _e:
                                _probe_log.append("%s:exc=%s" % (_inc, str(_e)[:60]))
                        log.info("QSPROBE %s %s" % (_ksecs, " | ".join(_probe_log)))
                    except Exception:
                        pass
                else:
                    log.info("QS_MINUTE_DIAG single cols=%s" % (
                        list(_out.columns) if hasattr(_out, 'columns')
                        else type(_out).__name__))
            except Exception:
                pass
        # v10：分钟返回体合成"当前已完成 bar"（来源=捕获的 data[code]，双端同构；
        # 平台回测 include=False 只返回昨日 bar / True 含未来 bar——known-limitation）
        _synth_flags = {{}}
        if isinstance(_out, dict):
            for _k in list(_out.keys()):
                _out[_k], _synth_flags[_k] = _qs_synth_minute_bar_from_data(
                    _k, _out[_k])
        elif isinstance(_out, _qs_pd.DataFrame):
            _code0 = kwargs.get('security_list')
            if _code0 is None:
                _code0 = kwargs.get('security')
            if _code0 is None and args:
                _code0 = args[0]
            if isinstance(_code0, (list, tuple)):
                _code0 = _code0[0] if len(_code0) else ''
            _out, _synth_flags[''] = _qs_synth_minute_bar_from_data(
                _code0, _out)
        # v10.4.1：SYNTH 打点按日一次（审核前置 1——逐日 watchlist 观测）
        _today_d = None
        try:
            _cdt = getattr(_QS_RUNTIME_CTX, "current_dt", None)
            if _cdt is not None:
                _today_d = _qs_bar_date(_cdt)
        except Exception:
            pass
        if not _QS_MINUTE_SYNTH_LOGGED or _QS_MINUTE_SYNTH_LOGGED != _today_d:
            _QS_MINUTE_SYNTH_LOGGED = _today_d
            try:
                # 三元组审计（v10.3 审核定位要求 1）：每码合成行 time/close/preclose——
                # 定谳"合成 close 错 / 涨停基准错 / 平台 stale bar"三假说
                _trip = []
                for _ck, _cf in _synth_flags.items():
                    _ti = _QS_LAST_SYNTH_INFO.get(_ck)
                    if _ti:
                        _trip.append("%s=%s[close=%s preclose=%s t=%s]" % (
                            _ck, _cf, _ti[1], _ti[2], str(_ti[0])[:19]))
                    else:
                        _trip.append("%s=%s" % (_ck, _cf))
                log.info("QS_MINUTE_SYNTH v=%s %s" % (
                    _QS_WRAPPER_VERSION, " ".join(_trip) or "no-codes"))
            except Exception:
                pass
        _fq = kwargs.get('fq', 'pre')
        if isinstance(_out, dict):
            for _k in list(_out.keys()):
                _out[_k] = _qs_synth_minute_preclose(_out[_k], _k, _fq)
        elif isinstance(_out, _qs_pd.DataFrame):
            _code0 = kwargs.get('security_list')
            if _code0 is None:
                _code0 = kwargs.get('security')
            if _code0 is None and args:
                _code0 = args[0]
            if isinstance(_code0, (list, tuple)):
                _code0 = _code0[0] if len(_code0) else ''
            _out = _qs_synth_minute_preclose(_out, _code0, _fq)
    _qs_shape_check('get_history', 'df_or_dict', _out)
    return _out
'''

# source_import trade_date 门控扩展（2026-08-19，框架层方案 source_import-ptrade-history-translation-design.md）
# 仅当源策略显式使用 trade_date（本地 provider 合成伪列）时注入本扩展；不使用 trade_date 的
# 策略转换输出与改造前逐字节一致（纯增益）。扩展重定义 _qs_to_dataframe（改名后再合成 trade_date，
# R3 格式以本地实测为准：object、'YYYY-MM-DD'、Asia/Shanghai strftime）与 get_history
# （请求侧剔除合成字段 trade_date、is_dict=True 走逐码路径——契约无关，R1）。
_QS_HISTORY_TRADE_DATE_EXT = '''
{marker}
# [qs-import-generated] trade_date / pctChg 合成 + is_dict 逐码（source_import 门控扩展，2026-08-19/27）
# trade_date 是本地 provider 合成伪列（object 类型 'YYYY-MM-DD' 字符串）；PTrade 无此字段，
# 由返回体的 datetime/time 派生。请求侧剔除合成字段（只传真实字段），返回侧补齐。
# pctChg（涨跌幅百分比）D4-S7 增补（2026-08-27 平台实证：PTrade get_history 合法字段无 pctChg，
# 由 close/preClose 合成 (close/preClose−1)×100）。
_QS_SYNTHETIC_FIELDS = {{'trade_date', 'pctChg'}}
# 合成意图状态（get_history 设置，_qs_to_dataframe 消费；None=全合成，集合=仅请求字段）
_QS_REQUESTED_SYNTH = None


def _qs_synthesize_trade_date(df, requested=True):
    """trade_date 合成（透传优先/合成兜底，D4-S7 M3 裁定）：
    requested 仅作延伸语义标记：默认 True（调用方需要则合成）；
    返回体已有 trade_date（本地形态透传）则原样保留（任何 requested 下均优先生成）。"""
    if 'trade_date' in df.columns:
        return df
    if not requested:
        return df
    src = None
    for _col in ('time', 'datetime'):
        if _col in df.columns:
            src = df[_col]
            break
    # PTrade 返回 DataFrame 时日期常在 index（无 time/datetime 列）
    if src is None:
        idx = df.index
        if hasattr(idx, 'dtype') and _qs_np.issubdtype(idx.dtype, _qs_np.datetime64):
            src = _qs_pd.Series(idx, index=idx)
        elif len(idx) > 0:
            try:
                _ = _qs_pd.to_datetime(idx)
                src = _qs_pd.Series(idx, index=idx)
            except Exception:
                pass
    if src is None:
        return df
    try:
        if hasattr(src, 'dtype') and _qs_np.issubdtype(src.dtype, _qs_np.integer):
            _ts = _qs_pd.to_datetime(src, unit='ms', utc=True).dt.tz_convert('Asia/Shanghai')
        else:
            _ts = _qs_pd.to_datetime(src)
            if getattr(_ts.dt, 'tz', None) is not None:
                _ts = _ts.dt.tz_convert('Asia/Shanghai')
        df['trade_date'] = _ts.dt.strftime('%Y-%m-%d')
    except Exception:
        pass
    return df


def _qs_synthesize_pct_chg(df, requested=True):
    """pctChg 合成（D4-S7，2026-08-27 平台实证：PTrade get_history 合法字段无 pctChg）：
    默认合成（调用方需要 pctChg 时）；仅当 close/preClose 两基列可用时合成 (close/preClose−1)×100。
    fail-soft：异常/缺基列 → 保留空（策略侧按数据不足跳过）。即返回已有 pctChg 则透传保留。"""
    if 'pctChg' in df.columns:
        return df
    if not requested:
        return df
    if 'close' in df.columns and 'preClose' in df.columns:
        try:
            _prec = df['preClose'].astype(float)
            _ok = _prec > 0
            _pct = _qs_pd.Series(_qs_np.nan, index=df.index)
            _pct[_ok] = (df.loc[_ok, 'close'].astype(float) / _prec[_ok] - 1.0) * 100.0
            df['pctChg'] = _pct
        except Exception:
            pass
    return df


def _qs_to_dataframe(item):
    """ndarray / DataFrame 双形态统一：列名映射 + trade_date/pctChg 合成（D4-S7 #1/#3/#4）。
    合成意图由模块状态 _QS_REQUESTED_SYNTH（get_history 设置）决定；单参签名保持模板契约。"""
    _df = None
    if isinstance(item, _qs_np.ndarray) and hasattr(item, 'dtype') and hasattr(item.dtype, 'names'):
        _df = _qs_pd.DataFrame(item)
    elif isinstance(item, _qs_pd.DataFrame):
        _df = item
    if _df is not None:
        # 列名统一映射：PTrade → 本地（datetime→time / money→amount / preclose→preClose）
        _rename = {{k: v for k, v in _QS_COL_TO_LOCAL.items()
                    if k in _df.columns and v not in _df.columns}}
        if _rename:
            _df = _df.rename(columns=_rename)
        # 合成（透传优先：返回已有列则保留；requested 空集=全不合成、None=全合成、集合=仅请求字段）
        _req = _QS_REQUESTED_SYNTH
        _want_td = _req is None or ('trade_date' in _req)
        _want_pct = _req is None or ('pctChg' in _req)
        _df = _qs_synthesize_trade_date(_df, requested=_want_td)
        return _qs_synthesize_pct_chg(_df, requested=_want_pct)
    return item


def get_history(*args, **kwargs):
    global _QS_REQUESTED_SYNTH
    _field = kwargs.get('field') or kwargs.get('fields')
    _requested = []
    if _field:
        _is_list = isinstance(_field, list)
        _items = _field if _is_list else [_field]
        _requested = list(_items)                       # 原始请求字段（含合成字段，供返回侧合成判断）
        _mapped = [_QS_FIELD_TO_PTRADE.get(f, f) for f in _items
                   if f not in _QS_SYNTHETIC_FIELDS]
        if not _mapped:
            _mapped = ['close']
        # 平台返回列 = 请求列（2026-09-01 平台实证）：pctChg 剔除后注入 preclose 基列供返回侧合成
        if 'pctChg' in _requested and 'preclose' not in _mapped:
            _mapped.append('preclose')
        if 'field' in kwargs:
            kwargs['field'] = _mapped if _is_list else _mapped[0]
        if 'fields' in kwargs:
            kwargs['fields'] = _mapped if _is_list else _mapped[0]
    # 合成意图：trade_date 恒合成（本地引擎返回体常含 trade_date，策略可能取未请求的该列——
    # 原生语义依赖；平台无该列则从索引合成）；pctChg 仅当请求含它时合成（需 close/preClose 基列）。
    _want_td = True
    _want_pct = 'pctChg' in _requested
    _QS_REQUESTED_SYNTH = set()
    if _want_td:
        _QS_REQUESTED_SYNTH.add('trade_date')
    if _want_pct:
        _QS_REQUESTED_SYNTH.add('pctChg')
    if not _QS_REQUESTED_SYNTH:
        _QS_REQUESTED_SYNTH = None
    _is_dict = bool(kwargs.pop('is_dict', False))
    _secs = kwargs.pop('security_list', None)
    if _secs is None:
        _secs = kwargs.pop('security', None)
    # D4-S7 #6（2026-08-27 本地引擎实证）：security_list 可能是裸字符串（如 '000852.SS'）
    # 而非 list——逐码路径按可迭代拆分会把字符串逐字符拆（'0','8','5','2','.','S'）。
    # 统一归一为单元素 list（本地/平台契约均按证券列表处理）。
    if isinstance(_secs, str):
        _secs = [_secs]
    if _is_dict and _secs:
        # R1：契约无关——不依赖多标的返回形态，逐码调用（单证券返回风险最小）拼成 dict（code -> df）
        result = {{}}
        for _s in _secs:
            _kw = dict(kwargs)
            _kw['security_list'] = [_s]
            try:
                _item = _QSHistoryState.orig(*args, **_kw)
            except (TypeError, ValueError):
                _kw2 = dict(kwargs)
                _kw2['security'] = _s
                _item = _QSHistoryState.orig(*args, **_kw2)
            result[_s] = _qs_to_dataframe(_item)
        _qs_shape_check('get_history', 'df_or_dict', result)
        return result
    if _secs:
        # 非 dict 模式仍需把 security_list/security 传回原始 API（如单市场 σ 计算）
        _kw = dict(kwargs)
        _kw['security_list'] = _secs
        try:
            _result = _QSHistoryState.orig(*args, **_kw)
        except (TypeError, ValueError):
            _kw2 = dict(kwargs)
            _kw2['security'] = _secs
            _result = _QSHistoryState.orig(*args, **_kw2)
    else:
        _result = _QSHistoryState.orig(*args, **kwargs)
    if isinstance(_result, dict):
        _out = {{k: _qs_to_dataframe(v) for k, v in _result.items()}}
    else:
        _out = _qs_to_dataframe(_result)
    _qs_shape_check('get_history', 'df_or_dict', _out)
    return _out
'''


# source_import 市价单拆单注入（2026-08-22，框架方案 PTrade 平台对齐治理 v4 §3.1 A1）
# 平台实测（测试456/908）：创业板/科创板市价单单笔上限 50,000 股（51,000 拒），沪深主板 ≥86,900 通过；
# 超限 = 整单取消（无订单号、仓位缺口）。拆单注入把 >49,000 股的目标拆成多笔 ≤49,000 股，
# 全板规避上限；本地注入同构 helper → 双端订单序列逐笔一致。
# 设计约束（R3）：
#  ① px 基准写死 = 统一链 ① 层前收（_qs_last_close，A2 提供）；px<=0 时回退下单不拆（与现行为一致）；
#  ② 段级独立现金检查：段额预分配 min(可用现金,目标)/N（vol_regime per_new 预算模型通用化），
#     合计勾稽 Σ(段股数×px) + 预留 ≤ 可用现金（_PX_BUFFER 同类缓冲语义）；
#  ③ 费用前置门已实证：平台最低佣金 ≈5 元/笔（probe_commission 2026-08-22），与本地同构 → 拆单双端对称。
_QS_ORDER_SPLIT_EXT = '''
{marker}
# [qs-import-generated] 市价单拆单注入（source_import 门控扩展，2026-08-22）
# 平台分板市价单上限（创业板/科创板 50,000 股）→ >49,000 股目标自动拆多笔。
# 与本地 ptrade_api._qs_split_order 同构（同常量同算法）→ 双端订单序列逐笔一致。
_QS_MAX_ORDER_SHARES = 49000      # 单笔安全上限（低于创业板/科创板 50,000；主板远高）
_QS_SPLIT_LOT = 100               # A股整手
_QS_SPLIT_PX_BUFFER = 1.0        # 整手可负担预筛缓冲（D4-S6 换算价=当日撮合价后价差归零，
                                 #  审计 R1 裁定 0.95→1.0：消除多笔拆单 5% 系统性低配；仅兜竞对边角）


class _QSOrderRefState:
    """捕获平台原始订单 API（class 属性承载——平台静态白名单识别 class 语句，
    变量持函数引用后调用会被 LOCAL-API-WHITELIST BLOCK，2026-08-22 平台实证）。"""
    target_orig = None
    order_orig = None
    value_orig = None
    target_percent_orig = None
    percent_orig = None


_QSOrderRefState.target_orig = order_target_value
_QSOrderRefState.order_orig = order
_QSOrderRefState.value_orig = order_value

# PD-2026-0020 §12 期1 R-20261112-07（裁甲）：隔离侧「额度读数 / 台账记账」的挂载点。
# 与 _QSOrderRefState 同法——**class 属性承载**：平台静态白名单识别 class 语句，
# 而「变量持函数引用后调用」会被 LOCAL-API-WHITELIST BLOCK（2026-08-22 平台实证；
# 2026-11-12 我方 a-2/B3 实现用 globals().get(...)() 又踩了一次 ⇒ 补转产物
# [BLOCK] calls unknown API '_get_avail' / '_iso_fill'）。
# 非隔离产物：两属性恒为 None ⇒ 调用方走「无隔离」分支；隔离 TAIL 负责赋值。
class _QSClampHooks:
    iso_avail = None   # 隔离：() -> 虚拟可用额度
    iso_fill = None    # 隔离：(security, amount, px) -> 记账
# D4-S7（2026-08-27 平台冒烟取证）：percent API 按策略使用裁剪注入——未注入时
# 赋值引用不存在的名字（NameError，产物加载即崩）。防御式绑定（存在才绑，否则 None）。
try:
    _QSOrderRefState.target_percent_orig = order_target_percent
except NameError:
    _QSOrderRefState.target_percent_orig = None
try:
    _QSOrderRefState.percent_orig = order_percent
except NameError:
    _QSOrderRefState.percent_orig = None

# PD-0018 F2：拆单深度计数——>0 = 处于内部拆单循环（order() 包装据此跳过幂等判定：
# 逻辑下单入口已判定登记一次，逐笔再判会自我拦截，2026-11-06 平台实证）。
_QS_SPLIT_DEPTH = 0
# PD-0018 F3(a)：现金累计代际——本进程首次取预算时作废 pickle 恢复的跨日残留
# qs_cash_reserved（其生命周期 = 本策略本次运行，设计文档 §二落点 3；E′ 的
# orders_done 清空落在 PERSIST 块内，本标记补齐同语义而不动 PERSIST）。
_QS_CASH_EPOCH_RESET = False


def _qs_split_order(security, value, px, cash_avail=None):
    """把目标金额拆成 ≤_QS_MAX_ORDER_SHARES 股的多笔 order(amount=...)。

    - value: 目标金额（order_target_value 语义）；px: 现价（统一链 ① 层前收；<=0 回退）；
    - cash_avail: 可用现金；None 时以 value 为预算上界（不放大，段额不超目标）。
    - 返回 (order_list, total_shares)；order_list = [(code, amount), ...]；
      无法拆（px<=0 / amount<=0 / 预算不足以买 1 手）返回 ([], 0)，调用方走原路径。
    """
    if px is None or px <= 0 or value is None or value <= 0:
        return [], 0
    n = value / px
    if n <= _QS_MAX_ORDER_SHARES:
        # D4-S7 #9（2026-08-28，与本地 ptrade_api._qs_split_order 同构修复）：
        # 单笔分支同样应用 cash_avail 钳制（此前只在拆单分支生效）。budget=min(cash,value) 无折扣。
        _budget = min(cash_avail, value) if cash_avail is not None else value
        if _budget < value:
            n = _budget / px
        amount = int(n / _QS_SPLIT_LOT) * _QS_SPLIT_LOT
        return ([(security, amount)], amount) if amount > 0 else ([], 0)
    k = int((n + _QS_MAX_ORDER_SHARES - 1) // _QS_MAX_ORDER_SHARES)  # ceil
    # 段额预分配（R3 ②）：目标金额均分 k 段；cash_avail 提供时改按 min(现金,目标)/k
    # 分配（现金不足则收缩段额），并启用合计勾稽 Σ(amount×px) ≤ min(cash,value)×缓冲。
    budget = min(cash_avail, value) if cash_avail is not None else value
    use_buffer = cash_avail is not None
    per = budget / k
    orders = []
    total_cost = 0.0
    for _i in range(k):
        seg_amount = int(per / px / _QS_SPLIT_LOT) * _QS_SPLIT_LOT
        if seg_amount <= 0:
            seg_amount = _QS_SPLIT_LOT
        seg_amount = min(seg_amount, _QS_MAX_ORDER_SHARES)
        cost = seg_amount * px
        if use_buffer and total_cost + cost > budget * _QS_SPLIT_PX_BUFFER:
            # 合计勾稽：超出可用现金缓冲 → 舍去本段（与平台"资金不足降量"同语义）
            break
        orders.append((security, seg_amount))
        total_cost += cost
    return (orders, sum(a for _, a in orders)) if orders else ([], 0)


# 订单 API 拆单包装：order_target_value 系列按统一链 ① 层 px 拆分；
# 策略代码零改动（调用语句不变，由 wrapper 收口）。
#
# P-D12（2026-08-26）：order_target_value 恢复目标市值语义——delta 修复（B1，
# 与本地 ptrade_api._qs_wire_order_target_value 同构）。分支序：清仓保底 →
# px 缺失回退 → 现值/delta → 微调跳过（0.5%，与引擎 min_rebalance_pct 一致）
# → 减仓走原生命令 → 加仓对 delta 拆单 → delta<1 手告警 no-op。
# 现值入口（D1/D6）：get_position(_qs_norm_code(security)).amount × T-1 px
# ——_qs_norm_code 由 P-D11 持仓视图块提供（策略不调 position API 时该块不注入，
# 此处内嵌兜底归一：_qs_norm_code 名字存在性惰性检查）。

_QS_MIN_REBALANCE_PCT = 0.005   # P-D12 D7：与引擎 min_rebalance_pct 默认一致（T10 钉死）


def _qs_pos_amount(security):
    """P-D12 D6：平台侧现值查询——get_position(.SS/.SZ 内联归一).amount（异常视为空仓=D5）。

    自包含归一（不依赖 P-D11 _qs_norm_code——该块可能未注入，跨模板引用会
    被 LOCAL-API-WHITELIST 拦截）；订单场景最小集：5/6/9→.SS 其余→.SZ。"""
    try:
        _s = str(security).strip().upper()
        _bare = _s.split('.', 1)[0]
        _code = _bare + ('.SS' if _bare[:1] in ('5', '6', '9') else '.SZ')
        _pos = get_position(_code)
        return float(getattr(_pos, 'amount', 0) or 0)
    except Exception:
        return 0.0


def _qs_noop_target(security, delta, reason):
    """P-D12：no-op 返回（None 语义=未成交；平台无 Order 对象，log 显式告知）。"""
    try:
        log.warning('QS_NOOP_ORDER api=order_target_value code=%s delta=%.1f'
                    ' reason=%s' % (security, float(delta or 0), reason))
    except Exception:
        pass
    return None


def _qs_idempotent_admit(security, side):
    """PD-0018 F2：逻辑下单入口幂等判定 + 登记（一次）。

    键 = [str(security), str(side)]（逻辑单级，与护栏幂等段只读判定同键同构）；
    已存在 ⇒ QS_NOOP_ORDER 告警 + False；不存在 ⇒ 登记 + True。登记只发生在
    逻辑入口（拆单循环内不再逐笔判定/登记 ⇒ 拆单 k 笔不自撞；order() 直调
    路径由本函数补上幂等——2026-11-06 前该路径完全无幂等保护的既有盲区闭合）。
    fail-open：状态不可得/异常 ⇒ 放行不吞单；异常告警带文本（Q042：禁空吞）。"""
    try:
        _key = [str(security), str(side)]
        _st = getattr(g, 'state', None)
        if not isinstance(_st, dict):
            return True
        _done = _st.get('orders_done', [])
        if not isinstance(_done, list):
            _done = []
        if _key in _done:
            try:
                log.warning('QS_NOOP_ORDER code=%s side=%s reason=duplicate_idempotent'
                            % (security, side))
            except Exception:
                pass
            return False
        _done.append(_key)
        _st['orders_done'] = _done
        return True
    except Exception as _e:
        try:
            log.warning('QS_IDEMPOTENT_ADMIT_ERROR code=%s side=%s err=%s'
                        % (security, side, _e))
        except Exception:
            pass
        return True


# cash_avail 一次性告警状态（D4-S7 M2 fail-open：取数不可得只告警一次，钳制不生效）
# 注：本模板字符串经 .format 渲染，字面量花括号须双写转义。
_QS_CASH_WARNED_STATE = {{'v': False}}
# PD-2026-0020 §12 期1 a-2（②审）：零/不可得预算显式拒单计数（买入路径；列表
# 承载以便产物内就地累加，供 RECONCILE 汇总读取）。
_QS_CASH_REJECT_COUNT = [0]
# PD-2026-0020 §12 期1 B2（②审）：px 缺失致折算「未武装」的累计计数（RECONCILE 汇总）。
_QS_CLAMP_UNARMED_COUNT = [0]
# PD-2026-0020 §12 期1 b-2/B4（②审）：账本非负不变量——负值事件计数（供
# RECONCILE 汇总）+ QS_LEDGER_NEGATIVE 日志按 (field, code) 去重状态表；
# 卖出释放无价告警（QS_LEDGER_RELEASE_NO_PX）按代码去重表。
_QS_LEDGER_NEG_COUNT = [0]
_QS_LEDGER_NEG_WARNED = {{}}
_QS_LEDGER_NO_PX_WARNED = {{}}
# D4-S7 #5 接线（ZCode 方案 A，2026-08-27）：handle_data 入口经 _qs_capture_ctx 捕获 context，
# 平台探针实证 context.portfolio.cash=100000 可用（与本地 engine.account.cash 同源）。None=未捕获
# （不注入/注入失败）→ fail-open 兜底路径，行为与 B 方案等同。
_QS_RUNTIME_CTX = None


def _qs_capture_ctx(context):
    """D4-S7 #5：handle_data 入口捕获 context（转换管线注入一行）。"""
    global _QS_RUNTIME_CTX
    _QS_RUNTIME_CTX = context


def _qs_register_split_order(security, order_id):
    """PD-0017 C：把拆单产生的**每一笔**委托号登记进策略审计台账 + 框架自持注册表。

    背景（2026-11-02 模拟盘实测）：`order_target_value` 拆成 k 笔后只把末笔
    `_ids[-1]` 交回策略，策略 `submit_target_value_order` 也只登记末笔 ⇒
    `g.pending_order_audit` 漏记 k-1 笔，`audit_pending_orders` **永不核验**它们
    （当时 15 笔挂单中 14 笔未进审计）。

    登记对象：
      1. 策略台账 `g.pending_order_audit`（字段与策略自登记同构；该审计函数对委托字段
         访问全部用 `.get()`，故补最小 dict 安全，策略随后登记末笔会覆盖为更完整字段）；
      2. 框架自持 `g.state['qs_cur_orders']`（供 PD-0017 D 的陈旧挂单巡检消费：
         `after_trading_end` 落盘时滚动进 `qs_prev_orders`）。

    全程受保护：无 `g` / 台账非 dict / 状态不可写时静默跳过，**绝不抛异常影响下单**。
    不改订单序列、不改返回值 ⇒ 与本地引擎订单序列逐笔一致的同构约束不被破坏。
    """
    _oid = None
    try:
        if order_id is not None:
            _oid = str(order_id)
    except Exception:
        _oid = None
    if not _oid:
        return
    try:
        _book = getattr(g, 'pending_order_audit', None)
        if isinstance(_book, dict) and _oid not in _book:
            _book[_oid] = {{'security': str(security), 'asset_name': '',
                           'stage': 'split', 'action': 'auto', 'audit_count': 0}}
    except Exception:
        pass
    try:
        _st = getattr(g, 'state', None)
        if isinstance(_st, dict):
            _cur = _st.get('qs_cur_orders', [])
            if not isinstance(_cur, list):
                _cur = []
            if _oid not in _cur:
                _cur.append(_oid)
            _st['qs_cur_orders'] = _cur
    except Exception:
        pass


def _qs_px_exec(security):
    """D4-S7 #8（2026-08-27 ZCode 裁定；Item172 e7158 v1.0.4 修正）：订单换算价 = 原始不复权撮合价优先（与本地 D4-S6 ②层镜像）。

    当日取法双端差异（2026-08-27 实证）：
    - 本地引擎 get_history(count=1, include=False) = T-1 前收；include=True = 当日收盘（6.57 实证）；
    - 平台 get_history(count=1) 在 before_trading_start 已返回 T 日 close（P-D9 L872-875 实证，include 语义不同）。
    故优先 include=True（当日），平台不支持时回退 include=False（平台下仍=当日），再退 ① 层前收，
    ≤0 返回 0（调用方 fail-open 原生）。current_price 函数本体零改动。
    """
    for _inc in (True, False):
        try:
            _df = get_history(count=1, frequency="1d", field=["close"],
                              security_list=security, fq=None, include=_inc)
            if _df is not None and hasattr(_df, "iloc") and len(_df) > 0:
                _c = float(_df.iloc[-1].get("close", 0) or 0)
                if _c > 0:
                    return _c
        except Exception:
            pass
    _v = _qs_last_close_lookup(security)
    if _v and _v > 0:
        return _v
    return 0.0


def _qs_cash_avail():
    """D4-S7 #5：平台可用资金取数（fail-open）。
    优先：_QS_RUNTIME_CTX.portfolio.cash（平台探针实证可用，2026-08-27）；
    次选：平台 API get_positions()/get_position() 四字段探测（available_cash/available/cash/avail_cash）；
    全不可得 → 返回 None（钳制不生效，保持平台现状全额下单）+ 一次性告警 QS_CASH_AVAIL_UNAVAILABLE。
    禁止：取不到禁下单 / 静默逐笔告警 / 引用未登记平台 API（portability BLOCK）。"""
    # 路径 1：注入的 context.portfolio.cash（平台实证）
    try:
        _ctx = _QS_RUNTIME_CTX
        if _ctx is not None:
            _cash = float(getattr(getattr(_ctx, 'portfolio', None), 'cash', 0) or 0)
            if _cash > 0:
                return _cash
    except Exception:
        pass
    # 路径 2：平台 API 探测（兜底）
    _obj = None
    try:
        _obj = get_positions()
    except Exception:
        pass
    if _obj is None:
        try:
            _obj = get_position()          # 部分平台实现 get_position() 无参返回全部持仓
        except Exception:
            pass
    if _obj is not None:
        for _field in ('available_cash', 'available', 'cash', 'avail_cash'):
            try:
                _cash = float(getattr(_obj, _field, 0) or 0)
                if _cash > 0:
                    return _cash
            except Exception:
                continue
        try:
            # 兜底：list/iterable 形态（逐仓位对象找现金字段）
            for _it in _obj:
                for _field in ('available_cash', 'available', 'cash', 'avail_cash'):
                    try:
                        _cash = float(getattr(_it, _field, 0) or 0)
                        if _cash > 0:
                            return _cash
                    except Exception:
                        continue
        except Exception:
            pass
    if not _QS_CASH_WARNED_STATE['v']:
        _QS_CASH_WARNED_STATE['v'] = True
        try:
            log.warning('QS_CASH_AVAIL_UNAVAILABLE api=order cash_avail=unavailable'
                        '（钳制不生效，维持平台全额下单语义——仅告警一次）')
        except Exception:
            pass
    return None


def _qs_cash_budget(security):
    """PD-0018 F3(a)：拆单可用预算（跨标的累计扣减，替代裸 _qs_cash_avail）。

    平台无按股东账号取可用资金的接口（§9.2 实证：沪A A222087012 / 深A 0028389333
    分账、资金不可互用），context.portfolio.cash 为全账户合并口径 ⇒ 退化为保守
    预算：budget = _qs_cash_avail()（合并口径实时可用，已不含 T+1 卖出所得）
    − g.state['qs_cash_reserved']（本次运行已承诺额，跨标的累计）。绝不静默
    使用全账户口径——每次取数打 QS_CASH_BUDGET basis 日志明示口径与市场位。"""
    global _QS_CASH_EPOCH_RESET
    _mkt = 'SZ'
    try:
        _b = str(security).strip().upper().split('.', 1)[0]
        _mkt = 'SH' if _b[:1] in ('5', '6', '9') else 'SZ'
    except Exception:
        pass
    if not _QS_CASH_EPOCH_RESET:
        _QS_CASH_EPOCH_RESET = True
        try:
            _st0 = getattr(g, 'state', None)
            if isinstance(_st0, dict):
                _st0['qs_cash_reserved'] = 0.0
                try:
                    log.info('QS_CASH_BUDGET basis=epoch_reset market=%s'
                             '（本进程首次取预算：作废跨日残留 qs_cash_reserved）' % _mkt)
                except Exception:
                    pass
        except Exception:
            pass
    _cash = _qs_cash_avail()
    _res = 0.0
    try:
        _st = getattr(g, 'state', None)
        if isinstance(_st, dict):
            _res = float(_st.get('qs_cash_reserved', 0.0) or 0.0)
    except Exception as _e:
        _res = 0.0
        try:
            log.warning('QS_CASH_BUDGET market=%s reserved_read_error=%s' % (_mkt, _e))
        except Exception:
            pass
    if _cash is None:
        try:
            log.info('QS_CASH_BUDGET basis=unavailable market=%s reserved=%.1f'
                     '（现金取数不可得，钳制不生效）' % (_mkt, _res))
        except Exception:
            pass
        return None
    try:
        log.info('QS_CASH_BUDGET basis=market_pool_conservative market=%s cash_avail=%.1f'
                 ' reserved=%.1f budget=%.1f（合并口径现金−跨标的已承诺；无按股东账号接口）'
                 % (_mkt, _cash, _res, _cash - _res))
    except Exception:
        pass
    return _cash - _res


def _qs_check_order_state(order_id):
    """PD-0018 F3(b)：单笔受理核验（三态）。返回 (state, px)，绝不抛异常。
    平台依据（Context7 /kay-ou/ptradeapi）：get_order(order_id) → Order（order_id/filled/status）；get_all_orders 不能查待报/未报 ⇒「已报」不可由平台直接证明 ⇒ 三态保守判定：
    本地 Order 对象按 status 直判（filled→final_ok；rejected/cancelled→final_reject；
    其余→pending）；字符串/平台订单号仍走 get_order 三态（5/6/9→final_ok、8→final_reject、
    其余→pending，None/异常→missing）。"""
    try:
        if (order_id is not None and not isinstance(order_id, (str, bytes, int))
                and (hasattr(order_id, 'status') or hasattr(order_id, 'filled'))):
            _ost = str(getattr(order_id, 'status', '') or '').strip().lower()
            _opx = None
            try:
                _raw = getattr(order_id, 'price', None)
                _opx = float(_raw) if _raw is not None and float(_raw) > 0 else None
            except Exception:
                _opx = None
            if _ost == 'filled':
                return ('final_ok', _opx)
            if _ost in ('rejected', 'cancelled', 'canceled'):
                return ('final_reject', _opx)
            return ('pending', _opx)
        _od = get_order(order_id)
        _ob = _od[0] if isinstance(_od, (list, tuple)) and len(_od) > 0 else _od
        if _ob is None:
            return ('missing', None)
        if isinstance(_ob, dict):
            _stt = str(_ob.get('status', ''))
        else:
            _stt = str(getattr(_ob, 'status', ''))
        _px = None
        try:
            _raw = _ob.get('price') if isinstance(_ob, dict) else getattr(_ob, 'price', None)
            _px = float(_raw) if _raw is not None and float(_raw) > 0 else None
        except Exception:
            _px = None
        if _stt in ('5', '6', '8', '9'):
            return ('final_reject' if _stt == '8' else 'final_ok', _px)
        return ('pending', _px)
    except Exception as _e:
        try:
            log.warning('QS_ACCEPT_CHECK_ERROR order=%s err=%s' % (order_id, _e))
        except Exception:
            pass
        return ('missing', None)


def _qs_reserve_cash(security, shares, px):
    """PD-0018 F3(a)：子委托提交后按承诺额累加 qs_cash_reserved（价×数量）。

    px = 受理核验读到的委托/成交价，读不到时由调用方传拆单换算价 _px_exec 兜底。
    只记账不改下单序列；异常告警带文本（Q042），绝不影响下单主流程。"""
    try:
        _amt = float(shares or 0) * float(px or 0)
        if _amt <= 0:
            return
        _st = getattr(g, 'state', None)
        if isinstance(_st, dict):
            # PD-2026-0020 §12 期1 b-2/B4（②审）：账本更新走非负不变量守卫——
            # 正常累加（既有值≥0 且 _amt>0）返回值逐位不变；仅当台账已被负值
            # 污染时钳 0 + QS_LEDGER_NEGATIVE 可见（不静默）。
            _st['qs_cash_reserved'] = _qs_ledger_nn(
                'qs_cash_reserved',
                float(_st.get('qs_cash_reserved', 0.0) or 0.0) + _amt, security)
    except Exception as _e:
        try:
            log.warning('QS_CASH_RESERVE_ERROR code=%s err=%s' % (security, _e))
        except Exception:
            pass


def _qs_ledger_nn(field, value, security):
    """PD-2026-0020 §12 期1 b-2/B4（②审）：账本字段非负不变量守卫。

    账本字段（reserved / cash_base / pos 三类）任何更新算出 < 0 时不静默钳零：
    ①保留 0 作为计算值（防负值进一步传染预算/隔夜市值等下游计算）；
    ②QS_LEDGER_NEGATIVE log.error 按 (field, code) 一次（防刷屏；计数仍逐次累加）；
    ③计入 _QS_LEDGER_NEG_COUNT 供 RECONCILE 汇总。
    本文件账本字段 = g.state['qs_cash_reserved']；cash_base/pos 属隔离台账
    （isolation_template，本批不改），由隔离批按同名守卫同类接入。
    返回守卫后的值；value 非数值时原样返回（不放大异常面）。"""
    try:
        _v = float(value)
    except (TypeError, ValueError):
        return value
    if _v >= 0:
        return _v
    _QS_LEDGER_NEG_COUNT[0] += 1
    try:
        _key = (str(field), str(security))
        if not _QS_LEDGER_NEG_WARNED.get(_key):
            _QS_LEDGER_NEG_WARNED[_key] = True
            log.error('QS_LEDGER_NEGATIVE field=%s value=%s code=%s'
                      % (field, _v, security))
    except Exception:
        pass
    return 0.0


def _qs_ledger_release(security, amount, px=None, record_iso=True):
    """PD-2026-0020 §12 期1 b-1/B3（②审·P1 关键缺口）：卖出成交后账本回写钩子。

    缺口：qs_cash_reserved 只在买入受理时累加（_qs_reserve_cash），卖出从不
    回补 ⇒ 调仓「卖旧买新」日 reserved 只增不减，预算被永久性挤占。
    语义：卖出（amount < 0）⇒ reserved = max(0, reserved − |amount| × px)
    （经 _qs_ledger_nn 守卫：算出 <0 不静默钳零，QS_LEDGER_NEGATIVE 可见），
    使后续 _qs_cash_budget()（= 现金 − qs_cash_reserved）与隔离版
    _qs_iso_cash_avail()（= cash_base − reserved）均能反映额度回升。
    px 取不到（≤0，含 _qs_px_exec 昨收链兜底后仍 ≤0）⇒ 不改 reserved
    （保守 fail-closed：不虚增额度）+ QS_LEDGER_RELEASE_NO_PX 告警一次/代码。

    双层结构：
    ① record_iso=True 时 try 调 _qs_iso_record_fill（仅隔离产物在位；globals()
       探测——非隔离产物无此名自然跳过，不触发 NameError/白名单拦截）：
       隔离台账 pos/reserved 由它记账。order() 包装路径必须传 record_iso=False
       ——隔离 TAIL 正式批已把 order_orig 包成 _qs_iso_order_orig（受理即记账），
       再记即双重。order_value 卖出路径（value_orig 未被隔离包装）保留 True。
    ② 通用账本 g.state['qs_cash_reserved'] 按公式释放——隔离模式下预算已被
       _qs_cash_budget 接管（不读此字段），此处为影子记账，与 _qs_reserve_cash
       在隔离模式仍写此字段同口径。
    隔离版覆盖生效方式：若后续隔离 TAIL 定义同名 _qs_ledger_release（模块尾
    后注入者胜，Python 模块级名字后者定义覆盖），本通用版整体被覆盖，各调用
    点在调用期解析全局名 ⇒ 自动走隔离版。绝不抛异常影响下单主流程。"""
    # ① 隔离台账记账（在位才调）
    if record_iso:
        try:
            # R-20261112-07 裁甲：属性承载（不用 globals().get 持引用——会被白名单 BLOCK）
            if _QSClampHooks.iso_fill is not None:
                _QSClampHooks.iso_fill(security, amount, px)
        except Exception:
            pass
    # ② 通用账本释放——仅卖出（amount < 0）
    try:
        if amount is None or float(amount) >= 0:
            return
    except (TypeError, ValueError):
        return
    _px = None
    try:
        _px = None if px is None else float(px)
    except (TypeError, ValueError):
        _px = None
    if _px is None or _px <= 0:
        _px = _qs_px_exec(security)     # 当日撮合价优先，内含 ① 层昨收链回退
    if _px is None or _px <= 0:
        try:
            _ck = str(security)
            if not _QS_LEDGER_NO_PX_WARNED.get(_ck):
                _QS_LEDGER_NO_PX_WARNED[_ck] = True
                log.warning('QS_LEDGER_RELEASE_NO_PX code=%s'
                            '（取不到估值价 ⇒ 保守不释放额度）' % security)
        except Exception:
            pass
        return
    try:
        _st = getattr(g, 'state', None)
        if isinstance(_st, dict):
            _res = float(_st.get('qs_cash_reserved', 0.0) or 0.0)
            _st['qs_cash_reserved'] = _qs_ledger_nn(
                'qs_cash_reserved', _res - abs(float(amount)) * _px, security)
    except Exception as _e:
        try:
            log.warning('QS_LEDGER_RELEASE_ERROR code=%s err=%s' % (security, _e))
        except Exception:
            pass


def _qs_report_acceptance(api, security, order_ids):
    """PD-0018 F3(b)：一次逻辑下单的受理核验收尾（部分失败必须可见——新增检测型）。

    三态分列：已受理 n / 拒单 m / 待核验 k（含平台未出现）；存在拒单或待核验 ⇒
    log.warning 分列，全终态非废单 ⇒ log.info；平台未出现逐笔 warning。存在
    非终态或未出现时绝不打印「提交状态=成功」（2026-11-06 静默少建 ≈649 万、
    框架却报成功——Q051「静默兜底谎报」教训：查不到禁兜底成成功）。只读核验。"""
    if not order_ids:
        return
    _ok = []
    _rej = []
    _pend = []
    _miss = []
    for _oid in order_ids:
        _st, _ = _qs_check_order_state(_oid)
        if _st == 'final_ok':
            _ok.append(_oid)
        elif _st == 'final_reject':
            _rej.append(_oid)
        else:
            _pend.append(_oid)
            if _st == 'missing':
                _miss.append(_oid)
    for _oid in _miss:
        try:
            log.warning('QS_ORDER_MISSING api=%s code=%s order=%s'
                        '（平台未出现：未受理或未暴露待报态——保守计失败，禁止兜底成成功）'
                        % (api, security, _oid))
        except Exception:
            pass
    try:
        if _rej or _pend:
            log.warning('QS_ORDER_ACCEPT api=%s code=%s total=%d accepted=%d rejected=%d'
                        ' pending=%d（部分失败：拒单=%s 待核验=%s）'
                        % (api, security, len(order_ids), len(_ok), len(_rej), len(_pend),
                           ','.join(str(_o) for _o in _rej),
                           ','.join(str(_o) for _o in _pend)))
        else:
            log.info('QS_ORDER_ACCEPT api=%s code=%s total=%d accepted=%d rejected=0'
                     ' pending=0（全部已受理终态）' % (api, security, len(order_ids), len(_ok)))
    except Exception:
        pass


def order_target_value(security, value, *args, **kwargs):
    if value is None:
        return _QSOrderRefState.target_orig(security, value, *args, **kwargs)
    try:
        value = float(value)
    except (TypeError, ValueError):
        return _QSOrderRefState.target_orig(security, value, *args, **kwargs)
    if value == 0:
        return _QSOrderRefState.target_orig(security, 0, *args, **kwargs)
    # P-D13 C4c：下单前退市状态校验（只告警不拦截——平台数据矛盾检测器：
    # 平台曾出现退市日仍可买入的自相矛盾，fall_reversal L66+L70 实证）。
    try:
        _dl = get_stock_status([str(security)], query_type='DELISTING')
        if _dl and _dl.get(str(security), False):
            log.warning('QS_DELIST_ORDER code=%s status=delisted'
                        '（继续下单——平台数据矛盾检测，不吞单）' % security)
    except Exception:
        pass
    # D4-S6（2026-08-27）+ D4-S7 #8（2026-08-27）：换算价 = 当日撮合价语义。
    # 平台无 current_price（NameError 实证，见本模板 current_price 注释）→ 订单换算点
    # 用 _qs_px_exec（当日 close 优先——平台 get_history(count=1) 已返 T 日 close，P-D9 实证；
    #  ① 前收回退；≤0 fail-open 原生），与本地 D4-S6 ② 层（_api.current_price 原语义）镜像。
    _px = _qs_last_close_lookup(security)  # ① 层：仅用于现值/delta（P-D12 目标市值语义；先读防 include=True 覆盖 T-1）
    _px_exec = _qs_px_exec(security)     # 当日撮合价（D4-S7 #8：不再①优先）
    if _px_exec <= 0:
        return _QSOrderRefState.target_orig(security, value, *args, **kwargs)
    if _px <= 0:
        return _QSOrderRefState.target_orig(security, value, *args, **kwargs)
    _amt = _qs_pos_amount(security)
    _current = _amt * _px
    _delta = value - _current
    if _current > 0 and abs(_delta) / _current < _QS_MIN_REBALANCE_PCT:
        return _qs_noop_target(security, _delta, 'below_rebalance_threshold')
    if _delta <= 0:
        if _current > 0:
            # PD-2026-0020 §12 期1 b-1/B3（②审）：卖出受理 ⇒ 账本回写释放额度。
            # 值口径换算：amount = _delta/_px_exec（负股数）⇒ |amount|×px = |Δ|；
            # 平台拒单/返回 None 不释放（与「受理成功才记账」的乐观记账口径一致）。
            _tid = _QSOrderRefState.target_orig(security, value, *args, **kwargs)
            if _tid is not None:
                _qs_ledger_release(security, _delta / _px_exec, _px_exec)
            return _tid
        return _qs_noop_target(security, 0.0, 'already_flat')
    # D4-S7 #5（2026-08-27 ZCode 定谳）：平台可透支 vs 本地现金硬约束 → 模板侧可负担钳制。
    # 系数 1.0（M1：与本地 D4-S6 buffer=1.0 同构，budget=min(cash_avail, value) 无折扣）；
    # fail-open（M2）：cash_avail 取数不可得 → None → 钳制不生效（平台现状全额下单）+ 一次性告警。
    # PD-0018 F3(a)：预算改取 _qs_cash_budget（跨标的累计扣减 + basis 日志明示口径）。
    # PD-0018 F2：幂等判定上移逻辑入口一次（护栏幂等段已只读化；拆单逐笔不再判定）。
    if not _qs_idempotent_admit(security, 'auto'):
        return _qs_noop_target(security, _delta, 'duplicate_idempotent')
    _cash = _qs_cash_budget(security)
    # PD-2026-0020 §12 期1 a-2（②审·P0）：零/不可得预算 ⇒ 显式拒单，不回落
    # 原生命令（原 fail-open 按目标全额放行 = 超买根因）。仅买入路径生效：上方
    # `_delta <= 0` 分支已 return，此处天然为加仓买入；卖出不受本判影响。
    if _cash is None or _cash <= 0:
        try:
            log.error('QS_CASH_BUDGET_ZERO api=%s code=%s budget=%s reason=%s'
                      % ('order_target_value', security, _cash,
                         'unavailable' if _cash is None else 'zero_budget'))
        except Exception:
            pass
        _QS_CASH_REJECT_COUNT[0] += 1
        return None    # 显式拒单，绝不 return *_orig(...)
    orders, _tot = _qs_split_order(security, _delta, _px_exec, cash_avail=_cash)
    if not orders:
        try:
            log.warning('QS_ZERO_ORDER api=order_target_value code=%s delta=%.1f'
                        ' px=%.4f one_lot_value=%.1f reason=delta_below_one_lot'
                        % (security, _delta, _px_exec, _px_exec * 100))
        except Exception:
            pass
        return _qs_noop_target(security, _delta, 'delta_below_one_lot')
    # PD-0018 F1：子委托统一「独立变量赋值 + 判空收集」——被拦/失败分支不再引用
    # 未赋值变量（11-06 加仓 8/8 UnboundLocalError 全灭修复），失败只记录不 append。
    # PD-0018 F2：逐笔走 order_wrapped（class 属性承载：两层属性调用不被部署护栏
    # 包裹 ⇒ 拆单逐笔不过守卫不自撞；平台白名单识别 class 模式，2026-08-22 实证）；
    # 深度计数标记内部拆单（order() 包装据此跳过幂等）。
    _ids = []
    global _QS_SPLIT_DEPTH
    _QS_SPLIT_DEPTH += 1
    try:
        for _code, _amt2 in orders:
            _id2 = _QSOrderRefState.order_wrapped(_code, _amt2)
            if _id2 is None:
                try:
                    log.warning('QS_SPLIT_MISS api=order_target_value code=%s shares=%s'
                                ' reason=order_returned_none' % (_code, _amt2))
                except Exception:
                    pass
                continue
            _ids.append(_id2)
            _qs_register_split_order(_code, _id2)
    finally:
        _QS_SPLIT_DEPTH -= 1
    # PD-0018 F3(b)：受理核验收尾（三态分列，部分失败可见）
    _qs_report_acceptance('order_target_value', security, _ids)
    return _ids[-1] if _ids else None





def _qs_budget_clamp(security, amount):
    """PD-2026-0020 §12 期1 甲-order（②审·P0）：买入按虚拟额度折算可买股数。

    注意：本函数所在模板会被 .format() 渲染 ⇒ **禁止使用花括号字面量**（dict/set），
    一律用 tuple 返回。

    背景（11-10 实机取证）：策略走 order(security, amount) 数量版，自己用真实持仓算
    delta ⇒ 隔离层原持仓侧介入点（_qs_pos_amount 覆盖 / target_orig 阻断）从未被触达
    （PD-2026-0021）。唯一可行介入点就是 order() 包装本身。

    语义（§12.2）：仅买入(amount>0)且隔离启用时折算；可买=floor(额度/px/100)*100，
    amount=min(amount,可买)；卖出一律不钳（G1/D1 教训）；px 缺失则不钳(fail-open)
    并计入未武装计数（B2）。
    返回 (数量, applied, orig, clamp, avail, px)。
    """
    _no = (amount, False, amount, None, None, None)
    try:
        if amount is None or amount <= 0:
            return _no
        # R-20261112-07 裁甲：属性承载（globals().get 持引用会被白名单 BLOCK）。
        # 注：不在此读 _QS_ISO_ENABLED——iso_avail 为 None 已等价表达「非隔离」，
        # 且非隔离通用代码不应出现 _QS_ISO_ 字样（PD-2026-0020 D4）。

        if _QSClampHooks.iso_avail is None:
            return _no
        avail = float(_QSClampHooks.iso_avail())
        px = _qs_px_exec(security)
        if px is None or px <= 0:
            try:
                _QS_CLAMP_UNARMED_COUNT[0] += 1
                log.warning('QS_CLAMP_UNARMED code=%s amount=%s reason=px_unavailable'
                            % (security, amount))
            except Exception:
                pass
            return (amount, False, amount, None, avail, px)
        if avail <= 0:
            return (0, True, amount, 0, avail, px)
        lot = int(_QS_SPLIT_LOT) if _QS_SPLIT_LOT else 100
        can_buy = int(avail / px / lot) * lot
        if amount <= can_buy:
            return (amount, False, amount, can_buy, avail, px)
        return (can_buy, True, amount, can_buy, avail, px)
    except Exception:
        return _no

def order(security, amount, *args, **kwargs):
    # PD-0018 F2：order() 路径补幂等（既有盲区闭合——此前该路径完全不调守卫，
    # 同日同标的重复下单不被拦）。内部拆单调用（_QS_SPLIT_DEPTH>0）时逻辑层
    # 已判定登记 ⇒ 跳过，避免拆单自撞。
    global _QS_SPLIT_DEPTH
    if _QS_SPLIT_DEPTH <= 0:
        if not _qs_idempotent_admit(security, 'auto'):
            try:
                log.warning('QS_NOOP_ORDER api=order code=%s reason=duplicate_idempotent'
                            % security)
            except Exception:
                pass
            return None

    # PD-2026-0020 §12 期1 甲-order：买入按虚拟额度折算（卖出/非隔离不介入）
    amount, _cl_applied, _cl_orig, _cl_can, _cl_avail, _cl_px = _qs_budget_clamp(security, amount)
    if _cl_applied:
        try:
            log.info('QS_CLAMP_ORDER api=order code=%s orig=%s can_buy=%s avail=%s px=%s'
                     % (security, _cl_orig, _cl_can, _cl_avail, _cl_px))
        except Exception:
            pass
        if amount is None or amount <= 0:
            try:
                log.error('QS_CLAMP_ORDER_REJECT api=order code=%s orig=%s avail=%s'
                          % (security, _cl_orig, _cl_avail))
            except Exception:
                pass
            return None

    _ids_o = []
    if amount is None or amount <= 0 or amount <= _QS_MAX_ORDER_SHARES:
        _id0 = _QSOrderRefState.order_orig(security, amount, *args, **kwargs)
        _qs_register_split_order(security, _id0)
        if _id0 is not None:
            _ids_o.append(_id0)
            _ost0, _opx0 = _qs_check_order_state(_id0)
            _qs_reserve_cash(security, amount,
                             _opx0 if _opx0 is not None else _qs_px_exec(security))
            # PD-2026-0020 §12 期1 b-1/B3（②审）：卖出（amount<0）受理 ⇒ 释放额度；
            # record_iso=False——隔离版在位时 order_orig 已被 _qs_iso_order_orig
            # 包装记账（TAIL 正式批），此处只补通用账本 g.state 侧释放，防双重记账。
            if amount is not None and amount < 0:
                _qs_ledger_release(security, amount,
                                   _opx0 if _opx0 is not None else _qs_px_exec(security),
                                   record_iso=False)
        if _QS_SPLIT_DEPTH <= 0:
            _qs_report_acceptance('order', security, _ids_o)
        return _id0
    # 直接 order() 超限：同样拆（amount 已是股数，无需 px）；末段整手对齐。
    k = int((amount + _QS_MAX_ORDER_SHARES - 1) // _QS_MAX_ORDER_SHARES)
    per = int((amount // k) / _QS_SPLIT_LOT) * _QS_SPLIT_LOT
    if per <= 0:
        _id1 = _QSOrderRefState.order_orig(security, amount, *args, **kwargs)
        _qs_register_split_order(security, _id1)
        if _id1 is not None:
            _ids_o.append(_id1)
            _ost1, _opx1 = _qs_check_order_state(_id1)
            _qs_reserve_cash(security, amount,
                             _opx1 if _opx1 is not None else _qs_px_exec(security))
        if _QS_SPLIT_DEPTH <= 0:
            _qs_report_acceptance('order', security, _ids_o)
        return _id1
    _id = None
    _placed = 0
    for _i in range(k):
        _seg = per if _i < k - 1 else amount - _placed
        _seg = int(_seg / _QS_SPLIT_LOT) * _QS_SPLIT_LOT
        if _seg <= 0:
            break
        _id = _QSOrderRefState.order_orig(security, _seg, *args, **kwargs)
        _qs_register_split_order(security, _id)
        if _id is not None:
            _ids_o.append(_id)
            _ost2, _opx2 = _qs_check_order_state(_id)
            _qs_reserve_cash(security, _seg,
                             _opx2 if _opx2 is not None else _qs_px_exec(security))
        _placed += _seg
    if _QS_SPLIT_DEPTH <= 0:
        _qs_report_acceptance('order', security, _ids_o)
    return _id if _id is not None else _QSOrderRefState.order_orig(security, amount, *args, **kwargs)


# PD-0018 F2：拆单循环内部下单入口（class 属性承载——两层属性调用不被部署护栏
# 包裹：拆单逐笔不再过守卫【停牌/涨跌停/参考价由策略调用点的护栏在拆单入口前
# 判一次，不削弱，PD-0016 四段不动】；平台 LOCAL-API-WHITELIST 识别 class 模式，
# 2026-08-22 平台实证，与上方 order_orig 绑定同先例）。
_QSOrderRefState.order_wrapped = order


def order_value(security, value, *args, **kwargs):
    """order_value 拆单包装：金额语义 → ② 层换算价（D4-S6/D4-S7 #8 修复，与 order_target_value 同链路）。

    PD-0018 F2：幂等判定上移逻辑入口一次（判定失败不进入拆单）；
    PD-0018 F3：预算改 _qs_cash_budget（跨标的累计）＋受理核验收尾（部分失败可见）。"""
    if not _qs_idempotent_admit(security, 'auto'):
        try:
            log.warning('QS_NOOP_ORDER api=order_value code=%s reason=duplicate_idempotent'
                        % security)
        except Exception:
            pass
        return None
    _px_exec = _qs_px_exec(security)     # 当日撮合价（D4-S7 #8：不再①优先）
    if _px_exec <= 0:
        return _QSOrderRefState.value_orig(security, value, *args, **kwargs)
    # D4-S7 #5：现金钳制（与 order_target_value 同链，M1 系数 1.0 / M2 fail-open）
    _cash = _qs_cash_budget(security)
    # PD-2026-0020 §12 期1 a-2（②审·P0）：零/不可得预算 ⇒ 显式拒单——仅买入路径
    # （value > 0）生效；value <= 0（卖出）必须原样走既有逻辑（_qs_split_order 对
    # value<=0 返回 []，随后 return value_orig），绝不因预算为零阻断卖出。
    try:
        _qs_ov_buy = (value is not None and float(value) > 0)
    except (TypeError, ValueError):
        _qs_ov_buy = False
    if _qs_ov_buy and (_cash is None or _cash <= 0):
        try:
            log.error('QS_CASH_BUDGET_ZERO api=%s code=%s budget=%s reason=%s'
                      % ('order_value', security, _cash,
                         'unavailable' if _cash is None else 'zero_budget'))
        except Exception:
            pass
        _QS_CASH_REJECT_COUNT[0] += 1
        return None    # 显式拒单，绝不 return *_orig(...)
    orders, _tot = _qs_split_order(security, value, _px_exec, cash_avail=_cash)
    if not orders:
        # PD-2026-0020 §12 期1 b-1/B3（②审）：卖出（value<0）受理 ⇒ 释放额度；
        # 值口径换算：amount = value/_px_exec（负股数）⇒ |amount|×px = |value|；
        # 平台拒单/返回 None 不释放。买入侧拆不出（不足一手）仍原样回退原生。
        if value is not None and value < 0:
            _vid = _QSOrderRefState.value_orig(security, value, *args, **kwargs)
            if _vid is not None:
                _qs_ledger_release(security, value / _px_exec, _px_exec)
            return _vid
        return _QSOrderRefState.value_orig(security, value, *args, **kwargs)
    # PD-0018 F1/F2/F3：判空收集 + order_wrapped（不过护栏不自撞）+ 深度计数 +
    # 现金累计（与 order_target_value 拆单循环同构）。
    _ids = []
    global _QS_SPLIT_DEPTH
    _QS_SPLIT_DEPTH += 1
    try:
        for _code, _amt in orders:
            _idv = _QSOrderRefState.order_wrapped(_code, _amt)
            if _idv is None:
                try:
                    log.warning('QS_SPLIT_MISS api=order_value code=%s shares=%s'
                                ' reason=order_returned_none' % (_code, _amt))
                except Exception:
                    pass
                continue
            _ids.append(_idv)
    finally:
        _QS_SPLIT_DEPTH -= 1
    _qs_report_acceptance('order_value', security, _ids)
    return _ids[-1] if _ids else None


def order_target_percent(security, percent, *args, **kwargs):
    """order_target_percent 包装：比例语义的目标仓——无法在模板内可靠取组合总值
    （依赖运行时 context），保守回退原 API（平台 percent 单按当前市值折算，超限风险低，
    与 px=0 回退同语义）；保留入口覆盖保证双端 API 集合一致。"""
    return _QSOrderRefState.target_percent_orig(security, percent, *args, **kwargs)


def order_percent(security, percent, *args, **kwargs):
    """order_percent 包装：同 order_target_percent，回退原 API（见上）。"""
    return _QSOrderRefState.percent_orig(security, percent, *args, **kwargs)


def _qs_last_close_lookup(code):
    """统一链 ① 层（前收）：优先 _qs_last_close 框架缓存（A2 由 get_history 链记录）。

    缓存格式 {{bare_code: (day, close)}}：返回当日记录的最近日均线 close；
    跨日由记录 hook 的 stamp 校验自动失效（PIT 纪律）。
    """
    try:
        cache = _QSLastCloseState.cache or {{}}
        v = cache.get(_qs_bare(str(code)), 0.0)
        if isinstance(v, (tuple, list)) and len(v) == 2:
            return float(v[1])
        if v and v > 0:
            return float(v)
    except Exception:
        pass
    return 0.0


class _QSLastCloseState:
    cache = None  # {{code: (day, close)}}；stamp = 最近记录交易日（PIT：跨日失效）
    stamp = None


def _qs_record_trade_day(df):
    """从 get_history 返回体最后一行推断交易日（'YYYY-MM-DD'）。

    优先 trade_date 列（扩展合成列），其次 time/datetime，最后 index。
    """
    if df is None or not hasattr(df, 'iloc') or len(df) == 0:
        return ''
    try:
        r = df.iloc[-1]
        for col in ('trade_date', 'time', 'datetime'):
            if col in df.columns:
                v = r.get(col)
                if v is None:
                    continue
                s = str(v)
                if s and s != 'nan':
                    return s[:10]
        idx = df.index
        if len(idx) > 0:
            s = str(idx[-1])
            if s and s != 'nan':
                return s[:10]
    except Exception:
        pass
    return ''


def _qs_history_record_core(args, kwargs):
    """调用前一版 get_history（_QSHistoryChainState.prev），提取最近日线 close 写入缓存（PIT 纪律；显式 include=True 跳过）。"""
    result = _QSHistoryChainState.prev(*args, **kwargs)
    try:
        if kwargs.get('include') or (len(args) >= 6 and isinstance(args[0], int) and bool(args[5])):
            return result
        unit = kwargs.get('frequency') or kwargs.get('unit') or '1d'
        if str(unit) != '1d':
            return result
        fqv = kwargs.get('fq')
        if fqv is None or str(fqv) not in ('pre',):
            return result
        day = _qs_record_trade_day(result if not isinstance(result, dict) else next(iter(result.values()), None))
        if not day:
            return result
        if _QSLastCloseState.stamp != day:
            if _QSLastCloseState.cache is None:
                _QSLastCloseState.cache = {{}}
            else:
                _QSLastCloseState.cache.clear()
            _QSLastCloseState.stamp = day
        cache = _QSLastCloseState.cache
        if isinstance(result, dict):
            for code, df in result.items():
                if df is None or not hasattr(df, 'iloc') or len(df) == 0:
                    continue
                try:
                    v = float(df.iloc[-1].get('close', 0))
                except Exception:
                    v = 0.0
                if v and v > 0:
                    cache[_qs_bare(str(code))] = (day, v)
        else:
            df = result
            if df is not None and hasattr(df, 'iloc') and len(df) > 0:
                try:
                    codes = df['code'].values if 'code' in df.columns else None
                except Exception:
                    codes = None
                if codes is not None:
                    for i in range(len(df)):
                        try:
                            v = float(df.iloc[i].get('close', 0))
                        except Exception:
                            v = 0.0
                        if v and v > 0:
                            cache[_qs_bare(str(codes[i]))] = (day, v)
                else:
                    try:
                        v = float(df.iloc[-1].get('close', 0))
                    except Exception:
                        v = 0.0
                    if v and v > 0:
                        sec = (kwargs.get('security_list') or kwargs.get('security')
                               or (args[0] if args else None))
                        if sec is not None:
                            if isinstance(sec, (list, tuple)):
                                sec = sec[0]
                            cache[_qs_bare(str(sec))] = (day, v)
    except Exception:
        pass
    return result


def _qs_bare(code):
    return str(code).strip().upper().split('.')[0]


class _QSHistoryChainState:
    """前一版 get_history 引用（class 属性承载——平台白名单识别 class，2026-08-22）。"""
    prev = None


_QSHistoryChainState.prev = get_history


def get_history(*args, **kwargs):
    return _qs_history_record_core(args, kwargs)


def current_price(security):
    """统一链 current_price（PTrade 转换侧）。

    平台实证（2026-08-22 冒烟）：**current_price 不是真实 PTrade API**——模块加载期
    引用即 NameError（平台仅注入 order/get_history/get_trade_days 等标准 API；此前
    策略运行 current_price 返回 0 正是 NameError 被 try/except 吞掉）。故本侧统一链
    只含 ① 前收（框架缓存）→ ③ get_history 兜底；本地 QuantStudio 侧另有模块级
    注入的统一链（含 ② 原 API 语义，ptrade_api 内）。返回 0 = 不可得（与旧行为一致）。
    """
    v = _qs_last_close_lookup(security)
    if v and v > 0:
        return v
    try:
        df = get_history(count=1, frequency="1d", field=["close"],
                         security_list=security, fq="pre", include=False)
        if df is not None and hasattr(df, "iloc") and len(df) > 0:
            c = float(df.iloc[-1].get("close", 0) or 0)
            if c > 0:
                return c
    except Exception:
        pass
    return 0.0
'''


# ============================================================================
# P-D9 注入模板：filter_stock_by_status('ST') 转换语义一致化（2026-08-22，方案 v3） [SDD-SYNC: v1.0.5 SPEC-CONV-QMT-VIEW-001 SPEC-CONV-FILTER-BATCH-001 SPEC-CONV-FILTER-ONLY-001]
# 平台实证（probe_pd9_filter_ptrade.py，测试456 2026-08-22 05:15）：
#   - 平台 'ST' 仅官方 ST 标记（文档 L5556）→ 退市整理期仙股（无 ST 标记）留池；
#   - 平台 get_history(count=1) 在 before_trading_start 已返回 T 日 close（E 时点差不存在，
#     与本地 attach_day 同日快照同值）；
#   - circ_mv/total_mv 平台 get_fundamentals 不可得（KeyError）→ market_cap 分支降级
#     price-only（DB 实测本地 market_cap 触发零样本，差异面=零）；
#   - 批量 get_history 8 码 0.007s → 幸存者兜底可行。
# 语义：本地 filter_stock_by_status('ST') = is_st OR is_delisting_risk（ptrade_api.py:877-878 锚）。
# 对齐：转换侧补 is_delisting_risk = close<1（当日 T close）剔除，fail-open 与本地一致。
# ============================================================================
_QS_FILTER_STATUS_EXT = '''
{marker}
# [qs-import-generated] filter_stock_by_status('ST') 退市风险兜底注入（P-D9，2026-08-22）
# 平台 'ST' 仅官方 ST 标记 → 补本地同构 is_delisting_risk（close<1，当日 T close）。
# fail-open：取数失败 log.warning + 保持平台原生结果（与本地 except: return result 同语义）。
# 性能（A 条三级）：批量优先（500 码分批 get_history）→ 局部 miss 阻断单股回退。
_QSFilterStatusState = type("_QSFilterStatusState", (), {{"orig": None, "cache": None, "day": ""}})
_QSFilterStatusState.orig = filter_stock_by_status
_QS_FILTER_DELISTING_THRESHOLD = 1.0  # 面值退市线（元）
_QS_STATUS_BATCH = 500
_QS_STATUS_CODE_FIELDS = ("code", "security_code", "stock_code", "secu_code", "security")
_QS_STATUS_DATE_FIELDS = ("trade_date", "time", "datetime", "date")
import math as _qs_math
import re as _qs_re


def _qs_status_warn(batch_idx, batch_total, gap, reason, exc=None):
    try:
        detail = "none"
        if exc is not None:
            try:
                raw = type(exc).__name__ + ": " + str(exc)
            except Exception:
                raw = "exception"
            try:
                raw = _qs_re.sub(r"[A-Za-z][A-Za-z0-9+.-]*://[^\\s]+", "<url>", raw)
                raw = _qs_re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]+", "<email>", raw)
                raw = _qs_re.sub(r"(?i)(password|passwd|pwd|token|secret|api_key|apikey|authorization|cookie|session)\\s*[:=]\\s*[^\\s,;]+", "<cred>", raw)
                raw = _qs_re.sub(r"[0-9][0-9]*\\.[0-9][0-9]*\\.[0-9][0-9]*\\.[0-9][0-9]*", "<ip>", raw)
                raw = _qs_re.sub(r"[0-9][0-9][0-9][0-9][0-9]+", "<num>", raw)
            except Exception:
                raw = "exception"
            raw = raw.replace(chr(13), " ").replace(chr(10), " ").replace(chr(9), " ")
            if len(raw) > 120:
                raw = raw[:120]
            detail = raw
        msg = "QS_FILTER_PREFETCH_FAIL batch=%d/%d gap=%d reason=%s exc=%s" % (
            batch_idx, batch_total, gap, reason, detail)
        log.warning(msg)
    except Exception:
        pass


def _qs_status_day_valid(s):
    if len(s) != 10 or s[4] != "-" or s[7] != "-":
        return False
    if not (s[:4].isdigit() and s[5:7].isdigit() and s[8:10].isdigit()):
        return False
    try:
        m = int(s[5:7])
        d = int(s[8:10])
        if m < 1 or m > 12 or d < 1 or d > 31:
            return False
    except Exception:
        return False
    return True


def _qs_status_norm_day(value):
    if value is None:
        return ""
    try:
        if isinstance(value, float) and value != value:
            return ""
    except Exception:
        pass
    s = ""
    try:
        if hasattr(value, "strftime"):
            s = value.strftime("%Y-%m-%d")
        else:
            s = str(value).strip()
    except Exception:
        try:
            s = str(value).strip()
        except Exception:
            return ""
    if not s:
        return ""
    low = s.lower()
    if low in ("nan", "nat", "none", "null"):
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            f = float(value)
            if f == f and _qs_math.isfinite(f) and f > 100000000000.0:
                import datetime as _qs_dt
                s = _qs_dt.datetime.fromtimestamp(f / 1000.0).strftime("%Y-%m-%d")
        except Exception:
            pass
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        cand = s[:10]
        if _qs_status_day_valid(cand):
            return cand
    if len(s) >= 10 and s[4] == "/" and s[7] == "/":
        cand = s[:4] + "-" + s[5:7] + "-" + s[8:10]
        if _qs_status_day_valid(cand):
            return cand
    t = s.replace("-", "").replace("/", "")
    if len(t) >= 8 and t[:8].isdigit():
        cand = t[:4] + "-" + t[4:6] + "-" + t[6:8]
        if _qs_status_day_valid(cand):
            return cand
    return ""


def _qs_status_extract_day(obj):
    if obj is None:
        return ""
    try:
        if isinstance(obj, (str, int, float)) or hasattr(obj, "strftime"):
            return _qs_status_norm_day(obj)
        if isinstance(obj, (list, tuple)):
            if len(obj) == 0:
                return ""
            d = _qs_status_extract_day(obj[-1])
            if d:
                return d
            return _qs_status_extract_day(obj[0])
        if isinstance(obj, dict):
            low = dict()
            for k in obj.keys():
                low[str(k).strip().lower()] = k
            for f in _QS_STATUS_DATE_FIELDS:
                if f in low:
                    d = _qs_status_extract_day(obj[low[f]])
                    if d:
                        return d
            for k in obj.keys():
                v = obj[k]
                if v is None:
                    continue
                d = _qs_status_extract_day(v)
                if d:
                    return d
            return ""
        dt = getattr(obj, "dtype", None)
        names = getattr(dt, "names", None) if dt is not None else None
        if names:
            try:
                row = obj[-1]
            except Exception:
                return ""
            for nm in names:
                if str(nm).strip().lower() in _QS_STATUS_DATE_FIELDS:
                    try:
                        v = row[nm]
                    except Exception:
                        v = None
                    d = _qs_status_norm_day(v)
                    if d:
                        return d
            return ""
        if hasattr(obj, "iloc"):
            try:
                n = len(obj)
            except Exception:
                n = 0
            if n == 0:
                return ""
            cols = getattr(obj, "columns", None)
            if cols is not None:
                col_list = list(cols)
                target = None
                for c in col_list:
                    if isinstance(c, tuple):
                        for part in c:
                            if str(part).strip().lower() in _QS_STATUS_DATE_FIELDS:
                                target = c
                                break
                    else:
                        if str(c).strip().lower() in _QS_STATUS_DATE_FIELDS:
                            target = c
                    if target is not None:
                        break
                if target is not None:
                    try:
                        row = obj.iloc[-1]
                        v = row[target]
                        d = _qs_status_norm_day(v)
                        if d:
                            return d
                    except Exception:
                        pass
            idx = getattr(obj, "index", None)
            if idx is not None:
                try:
                    if len(idx) > 0:
                        d = _qs_status_norm_day(idx[-1])
                        if d:
                            return d
                except Exception:
                    pass
            try:
                d = _qs_status_norm_day(obj.iloc[-1])
                if d:
                    return d
            except Exception:
                pass
            return ""
        return _qs_status_norm_day(obj)
    except Exception:
        return ""


def _qs_status_probe_day():
    try:
        cls = globals().get("_QSLastCloseState")
        if cls is not None:
            stamp = getattr(cls, "stamp", None)
            if stamp:
                d = _qs_status_norm_day(stamp)
                if d:
                    return d
    except Exception:
        pass
    try:
        holder = globals().get("_QSContextHolder")
        if holder is not None:
            ctx = getattr(holder, "ctx", None)
            if ctx is not None:
                dt = getattr(ctx, "current_dt", None)
                if dt is not None:
                    d = _qs_status_norm_day(dt)
                    if d:
                        return d
    except Exception:
        pass
    return ""


def _qs_status_parse_close(value):
    if value is None:
        return None, "missing_price"
    try:
        if isinstance(value, str) and not value.strip():
            return None, "missing_price"
        if isinstance(value, float) and value != value:
            return None, "nan"
        f = float(value)
    except Exception:
        return None, "missing_price"
    if f != f:
        return None, "nan"
    if not _qs_math.isfinite(f):
        return None, "nan"
    if f <= 0:
        return None, "nonpositive"
    return f, ""


def _qs_status_col_lower(col):
    return str(col).strip().lower()


def _qs_status_close_col_index(cols):
    for idx in range(len(cols)):
        c = cols[idx]
        if isinstance(c, tuple):
            for part in c:
                if _qs_status_col_lower(part) == "close":
                    return idx
        else:
            if _qs_status_col_lower(c) == "close":
                return idx
    return -1


def _qs_status_code_col_index(cols):
    for idx in range(len(cols)):
        c = cols[idx]
        if isinstance(c, tuple):
            for part in c:
                if _qs_status_col_lower(part) in _QS_STATUS_CODE_FIELDS:
                    return idx
        else:
            if _qs_status_col_lower(c) in _QS_STATUS_CODE_FIELDS:
                return idx
    return -1


def _qs_status_time_col_index(cols):
    for idx in range(len(cols)):
        c = cols[idx]
        if isinstance(c, tuple):
            for part in c:
                if _qs_status_col_lower(part) in ("time", "datetime", "trade_date", "date"):
                    return idx
        else:
            if _qs_status_col_lower(c) in ("time", "datetime", "trade_date", "date"):
                return idx
    return -1


def _qs_status_sort_key(v):
    if v is None:
        return ""
    try:
        if hasattr(v, "strftime"):
            return v.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        pass
    try:
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            return "%.12f" % float(v)
    except Exception:
        pass
    try:
        return str(v)
    except Exception:
        return ""


def _qs_status_looks_like_code(label):
    try:
        s = str(label).strip().upper()
    except Exception:
        return False
    if "." in s:
        parts = s.split(".")
        if len(parts) == 2 and len(parts[0]) == 6 and parts[0].isdigit() and parts[1] in ("SH", "SZ", "SS", "BJ"):
            return True
    return len(s) == 6 and s.isdigit()


def _qs_status_cell(df, ri, ci):
    try:
        return df.iloc[ri, ci]
    except Exception:
        return df.iloc[ri].iloc[ci]


def _qs_status_structured_to_df(arr):
    _pd = globals().get("_qs_pd")
    if _pd is None:
        import pandas as _pd_imp
        _pd = _pd_imp
    return _pd.DataFrame(arr)


def _qs_status_fail_reasons(req_bares, reason):
    reasons = dict()
    for b in req_bares:
        reasons[b] = reason
    return reasons


def _qs_status_finalize_missing(prices, reasons, req_bares):
    for b in req_bares:
        if b not in prices and b not in reasons:
            reasons[b] = "missing_price"


def _qs_status_last_close(value):
    if value is None:
        return None, "missing_price"
    if isinstance(value, (int, float, str)) or hasattr(value, "strftime"):
        return _qs_status_parse_close(value)
    if isinstance(value, dict):
        low = dict()
        for k in value.keys():
            low[str(k).strip().lower()] = k
        if "close" in low:
            return _qs_status_last_close(value[low["close"]])
        cand_keys = []
        for k in value.keys():
            if str(k).strip().lower() not in _QS_STATUS_DATE_FIELDS:
                cand_keys.append(k)
        if len(cand_keys) == 1:
            return _qs_status_last_close(value[cand_keys[0]])
        return None, "missing_price"
    if isinstance(value, (list, tuple)):
        if len(value) == 0:
            return None, "missing_price"
        return _qs_status_last_close(value[-1])
    dt = getattr(value, "dtype", None)
    names = getattr(dt, "names", None) if dt is not None else None
    if names:
        try:
            if len(value) <= 0:
                return None, "missing_price"
            row = value[-1]
            for nm in names:
                if str(nm).strip().lower() == "close":
                    try:
                        cell = row[nm]
                    except Exception:
                        cell = None
                    return _qs_status_parse_close(cell)
        except Exception:
            return None, "parse_error"
        return None, "missing_price"
    if hasattr(value, "iloc"):
        cols = getattr(value, "columns", None)
        if cols is not None:
            cols_list = list(cols)
            ci = _qs_status_close_col_index(cols_list)
            try:
                if len(value) <= 0:
                    return None, "missing_price"
            except Exception:
                return None, "missing_price"
            if ci >= 0:
                return _qs_status_parse_close(_qs_status_cell(value, len(value) - 1, ci))
            return None, "missing_price"
        try:
            if len(value) <= 0:
                return None, "missing_price"
            idx = getattr(value, "index", None)
            if idx is not None:
                labels = list(idx)
                for i in range(len(labels)):
                    if _qs_status_col_lower(labels[i]) == "close":
                        return _qs_status_parse_close(value.iloc[i])
            return _qs_status_parse_close(value.iloc[-1])
        except Exception:
            return None, "parse_error"
    return None, "missing_price"


def _qs_status_parse_structured_raw(arr, req_bares):
    prices = dict()
    reasons = dict()
    names = list(getattr(getattr(arr, "dtype", None), "names", None) or [])
    code_name = None
    close_name = None
    for nm in names:
        nl = str(nm).strip().lower()
        if nl in _QS_STATUS_CODE_FIELDS and code_name is None:
            code_name = nm
        if nl == "close" and close_name is None:
            close_name = nm
    n_req = len(req_bares)
    if close_name is None:
        for b in req_bares:
            reasons[b] = "missing_price"
        return prices, reasons, True
    if code_name is not None:
        last = dict()
        for i in range(len(arr)):
            row = arr[i]
            try:
                kb = _bare_code(row[code_name])
            except Exception:
                kb = ""
            if kb in req_bares:
                v, r = _qs_status_parse_close(row[close_name])
                last[kb] = (v, r)
        for b in req_bares:
            if b in last and last[b][0] is not None:
                prices[b] = last[b][0]
            elif b in last:
                reasons[b] = last[b][1]
            else:
                reasons[b] = "missing_price"
        return prices, reasons, True
    if n_req == 1:
        v, r = _qs_status_parse_close(arr[-1][close_name])
        if v is not None:
            prices[req_bares[0]] = v
        else:
            reasons[req_bares[0]] = r
        return prices, reasons, True
    return prices, _qs_status_fail_reasons(req_bares, "unattributable_multi"), False


def _qs_status_parse_response(resp, chunk):
    req_bares = []
    for c in chunk:
        try:
            b = _bare_code(c)
        except Exception:
            b = str(c)
        if b not in req_bares:
            req_bares.append(b)
    n_req = len(req_bares)
    prices = dict()
    reasons = dict()
    if resp is None:
        return prices, _qs_status_fail_reasons(req_bares, "empty"), False
    try:
        if isinstance(resp, dict) and len(resp) == 0:
            return prices, _qs_status_fail_reasons(req_bares, "empty"), False
        if isinstance(resp, (list, tuple)) and len(resp) == 0:
            return prices, _qs_status_fail_reasons(req_bares, "empty"), False
        if hasattr(resp, "dtype") and getattr(getattr(resp, "dtype", None), "names", None) is not None:
            if len(resp) == 0:
                return prices, _qs_status_fail_reasons(req_bares, "empty"), False
        elif hasattr(resp, "iloc"):
            if len(resp) == 0:
                return prices, _qs_status_fail_reasons(req_bares, "empty"), False
    except Exception:
        pass
    dt = getattr(resp, "dtype", None)
    names = getattr(dt, "names", None) if dt is not None else None
    if names is not None:
        try:
            resp = _qs_status_structured_to_df(resp)
        except Exception:
            return _qs_status_parse_structured_raw(resp, req_bares)
    elif (hasattr(resp, "shape") and not hasattr(resp, "iloc")
          and not isinstance(resp, (str, bytes, dict, list, tuple, int, float, bool))):
        try:
            if len(resp) == 0:
                return prices, _qs_status_fail_reasons(req_bares, "empty"), False
        except Exception:
            pass
        if n_req > 1:
            return prices, _qs_status_fail_reasons(req_bares, "unattributable_multi"), False
        try:
            v, r = _qs_status_parse_close(resp[-1])
            if v is not None:
                prices[req_bares[0]] = v
            else:
                reasons[req_bares[0]] = r
            return prices, reasons, True
        except Exception:
            reasons[req_bares[0]] = "missing_price"
            return prices, reasons, True
    if isinstance(resp, dict):
        low = dict()
        for k in resp.keys():
            low[str(k).strip().lower()] = k
        matched = dict()
        for k in resp.keys():
            try:
                kb = _bare_code(k)
            except Exception:
                kb = ""
            if kb in req_bares:
                matched[kb] = k
        if matched:
            for b in req_bares:
                if b in matched:
                    v, r = _qs_status_last_close(resp[matched[b]])
                    if v is not None:
                        prices[b] = v
                    else:
                        reasons[b] = r
                else:
                    reasons[b] = "missing_price"
            return prices, reasons, True
        if "close" in low:
            if n_req == 1:
                v, r = _qs_status_last_close(resp[low["close"]])
                if v is not None:
                    prices[req_bares[0]] = v
                else:
                    reasons[req_bares[0]] = r
                return prices, reasons, True
            return prices, _qs_status_fail_reasons(req_bares, "unattributable_multi"), False
        for b in req_bares:
            reasons[b] = "missing_price"
        return prices, reasons, True
    if isinstance(resp, (list, tuple)):
        if n_req == 1:
            v, r = _qs_status_last_close(resp)
            if v is not None:
                prices[req_bares[0]] = v
            else:
                reasons[req_bares[0]] = r
            return prices, reasons, True
        rows_seen = False
        for item in resp:
            if not isinstance(item, dict):
                continue
            low = dict()
            for k in item.keys():
                low[str(k).strip().lower()] = k
            code_key = None
            for f in _QS_STATUS_CODE_FIELDS:
                if f in low:
                    code_key = low[f]
                    break
            if code_key is None:
                continue
            try:
                kb = _bare_code(item[code_key])
            except Exception:
                kb = ""
            rows_seen = True
            if kb not in req_bares:
                continue
            if "close" in low:
                v, r = _qs_status_last_close(item[low["close"]])
            else:
                v, r = None, "missing_price"
            if v is not None:
                prices[kb] = v
                if kb in reasons:
                    del reasons[kb]
            else:
                if kb in prices:
                    del prices[kb]
                reasons[kb] = r
        if rows_seen:
            _qs_status_finalize_missing(prices, reasons, req_bares)
            return prices, reasons, True
        return prices, _qs_status_fail_reasons(req_bares, "unattributable_multi"), False
    if hasattr(resp, "iloc") and getattr(resp, "columns", None) is None:
        labels = []
        try:
            labels = list(resp.index)
        except Exception:
            labels = []
        if n_req == 1:
            for i in range(len(labels)):
                if _qs_status_col_lower(labels[i]) == "close":
                    v, r = _qs_status_parse_close(resp.iloc[i])
                    if v is not None:
                        prices[req_bares[0]] = v
                    else:
                        reasons[req_bares[0]] = r
                    return prices, reasons, True
            try:
                v, r = _qs_status_parse_close(resp.iloc[-1])
                if v is not None:
                    prices[req_bares[0]] = v
                else:
                    reasons[req_bares[0]] = r
                return prices, reasons, True
            except Exception:
                return prices, _qs_status_fail_reasons(req_bares, "parse_error"), False
        matched_any = False
        for i in range(len(labels)):
            try:
                kb = _bare_code(labels[i])
            except Exception:
                kb = ""
            if kb in req_bares:
                matched_any = True
                v, r = _qs_status_parse_close(resp.iloc[i])
                if v is not None:
                    prices[kb] = v
                else:
                    reasons[kb] = r
        if matched_any:
            _qs_status_finalize_missing(prices, reasons, req_bares)
            return prices, reasons, True
        return prices, _qs_status_fail_reasons(req_bares, "unattributable_multi"), False
    if hasattr(resp, "iloc"):
        cols = list(resp.columns)
        n_rows = len(resp)
        if n_rows == 0 or len(cols) == 0:
            return prices, _qs_status_fail_reasons(req_bares, "empty"), False
        close_ci = _qs_status_close_col_index(cols)
        code_ci = _qs_status_code_col_index(cols)
        time_ci = _qs_status_time_col_index(cols)
        if time_ci == code_ci:
            time_ci = -1
        idx_labels = []
        try:
            idx_labels = list(resp.index)
        except Exception:
            idx_labels = []
        idx_name = ""
        try:
            idx_name = _qs_status_col_lower(getattr(resp.index, "name", "") or "")
        except Exception:
            idx_name = ""
        if code_ci >= 0:
            order = list(range(n_rows))
            try:
                if time_ci >= 0 and n_rows > 1:
                    order = sorted(range(n_rows), key=lambda ri: _qs_status_sort_key(_qs_status_cell(resp, ri, time_ci)))
                elif n_rows > 1 and _qs_status_norm_day(idx_labels[0]):
                    order = sorted(range(n_rows), key=lambda ri: _qs_status_sort_key(idx_labels[ri]))
            except Exception:
                order = list(range(n_rows))
            seen = dict()
            for ri in order:
                try:
                    cval = _qs_status_cell(resp, ri, code_ci)
                except Exception:
                    continue
                try:
                    kb = _bare_code(cval)
                except Exception:
                    kb = ""
                if kb not in req_bares:
                    continue
                if close_ci >= 0:
                    v, r = _qs_status_parse_close(_qs_status_cell(resp, ri, close_ci))
                else:
                    v = None
                    r = "missing_price"
                    for ci in range(len(cols) - 1, -1, -1):
                        if ci == code_ci or ci == time_ci:
                            continue
                        vv, rr = _qs_status_parse_close(_qs_status_cell(resp, ri, ci))
                        if vv is not None:
                            v = vv
                            r = ""
                            break
                        if rr and r == "missing_price":
                            r = rr
                seen[kb] = (v, r)
            for b in req_bares:
                if b in seen and seen[b][0] is not None:
                    prices[b] = seen[b][0]
                elif b in seen:
                    reasons[b] = seen[b][1]
                else:
                    reasons[b] = "missing_price"
            return prices, reasons, True
        idx_match = dict()
        for ri in range(n_rows):
            try:
                kb = _bare_code(idx_labels[ri])
            except Exception:
                kb = ""
            if kb in req_bares:
                idx_match[kb] = ri
        if idx_match or idx_name in _QS_STATUS_CODE_FIELDS:
            for b in req_bares:
                if b in idx_match:
                    ri = idx_match[b]
                    v = None
                    r = "missing_price"
                    if close_ci >= 0:
                        v, r = _qs_status_parse_close(_qs_status_cell(resp, ri, close_ci))
                    else:
                        for ci in range(len(cols) - 1, -1, -1):
                            vv, rr = _qs_status_parse_close(_qs_status_cell(resp, ri, ci))
                            if vv is not None:
                                v = vv
                                r = ""
                                break
                            if rr and r == "missing_price":
                                r = rr
                    if v is not None:
                        prices[b] = v
                    else:
                        reasons[b] = r
                else:
                    reasons[b] = "missing_price"
            return prices, reasons, True
        wide = dict()
        for ci in range(len(cols)):
            c = cols[ci]
            if isinstance(c, tuple):
                has_close = False
                code_part = None
                for part in c:
                    if _qs_status_col_lower(part) == "close":
                        has_close = True
                    try:
                        pb = _bare_code(part)
                    except Exception:
                        pb = ""
                    if pb in req_bares:
                        code_part = pb
                if has_close and code_part is not None:
                    wide[code_part] = ci
            else:
                try:
                    cb = _bare_code(c)
                except Exception:
                    cb = ""
                if cb in req_bares:
                    wide[cb] = ci
        if wide:
            order = list(range(n_rows))
            try:
                if n_rows > 1 and _qs_status_norm_day(idx_labels[0]):
                    order = sorted(range(n_rows), key=lambda ri: _qs_status_sort_key(idx_labels[ri]))
            except Exception:
                order = list(range(n_rows))
            last_ri = order[-1]
            for b in req_bares:
                if b in wide:
                    v, r = _qs_status_parse_close(_qs_status_cell(resp, last_ri, wide[b]))
                    if v is not None:
                        prices[b] = v
                    else:
                        reasons[b] = r
                else:
                    reasons[b] = "missing_price"
            return prices, reasons, True
        if n_req == 1:
            if close_ci >= 0:
                order = list(range(n_rows))
                try:
                    if n_rows > 1 and time_ci >= 0:
                        order = sorted(range(n_rows), key=lambda ri: _qs_status_sort_key(_qs_status_cell(resp, ri, time_ci)))
                except Exception:
                    order = list(range(n_rows))
                last_ri = order[-1]
                v, r = _qs_status_parse_close(_qs_status_cell(resp, last_ri, close_ci))
                if v is not None:
                    prices[req_bares[0]] = v
                else:
                    reasons[req_bares[0]] = r
                return prices, reasons, True
            if len(cols) == 1 and not _qs_status_looks_like_code(cols[0]):
                v, r = _qs_status_parse_close(_qs_status_cell(resp, n_rows - 1, 0))
                if v is not None:
                    prices[req_bares[0]] = v
                else:
                    reasons[req_bares[0]] = r
                return prices, reasons, True
            reasons[req_bares[0]] = "missing_price"
            return prices, reasons, True
        return prices, _qs_status_fail_reasons(req_bares, "unattributable_multi"), False
    if n_req == 1:
        v, r = _qs_status_parse_close(resp)
        if v is not None:
            prices[req_bares[0]] = v
        else:
            reasons[req_bares[0]] = r
        return prices, reasons, True
    return prices, _qs_status_fail_reasons(req_bares, "unattributable_multi"), False


def _qs_status_cache_get():
    cache = _QSFilterStatusState.cache
    if cache is None:
        cache = dict()
        _QSFilterStatusState.cache = cache
    return cache


def _qs_status_cache_clear():
    _QSFilterStatusState.cache = dict()


def _qs_status_chunks(items, size=500):
    out = []
    for i in range(0, len(items), size):
        out.append(items[i:i + size])
    return out


def _qs_status_fetch_chunk(chunk, batch_idx, batch_total, miss):
    resp = None
    exc = None
    try:
        resp = get_history(count=1, frequency="1d", field=["close"],
                           security_list=list(chunk), fq="pre", include=False)
    except Exception as e:
        exc = e
    if exc is not None:
        prices = dict()
        reasons = dict()
        for c in chunk:
            reasons[_bare_code(c)] = "exception"
        _qs_status_warn(batch_idx, batch_total, len(chunk), "exception", exc)
        for b in reasons.keys():
            miss.add(b)
        return prices, reasons, "", False
    resp_day = _qs_status_extract_day(resp)
    try:
        prices, reasons, batch_ok = _qs_status_parse_response(resp, chunk)
    except Exception as e:
        prices = dict()
        reasons = dict()
        for c in chunk:
            reasons[_bare_code(c)] = "parse_error"
        _qs_status_warn(batch_idx, batch_total, len(chunk), "parse_error", e)
        for b in reasons.keys():
            miss.add(b)
        return prices, reasons, "", False
    if resp_day:
        if _QSFilterStatusState.day != resp_day:
            _qs_status_cache_clear()
        _QSFilterStatusState.day = resp_day
    cache = _qs_status_cache_get()
    for b in prices.keys():
        cache[b] = prices[b]
    gap = 0
    reason_set = set()
    for c in chunk:
        b = _bare_code(c)
        if b in prices:
            continue
        gap += 1
        r = reasons.get(b, "missing_price")
        reasons[b] = r
        miss.add(b)
        reason_set.add(r)
    if gap > 0:
        overall = "mixed"
        if len(reason_set) == 1:
            overall = list(reason_set)[0]
        _qs_status_warn(batch_idx, batch_total, gap, overall, None)
    return prices, reasons, resp_day, batch_ok


def _qs_status_prefetch_closes(codes, miss):
    req_codes = []
    seen = set()
    for c in codes:
        try:
            b = _bare_code(c)
        except Exception:
            b = str(c)
        if b in seen:
            continue
        seen.add(b)
        req_codes.append(c)
    n_req = len(req_codes)
    if n_req == 0:
        return
    cache = _qs_status_cache_get()
    probe_day = _qs_status_probe_day()
    state_day = _QSFilterStatusState.day or ""
    req_bares = []
    for c in req_codes:
        try:
            req_bares.append(_bare_code(c))
        except Exception:
            req_bares.append(str(c))
    if probe_day and state_day and probe_day == state_day:
        missing = []
        for c in req_codes:
            b = _bare_code(c)
            if b not in cache:
                missing.append(c)
        if missing:
            chunks = _qs_status_chunks(missing, _QS_STATUS_BATCH)
            total = len(chunks)
            for i in range(len(chunks)):
                _qs_status_fetch_chunk(chunks[i], i + 1, total, miss)
    elif probe_day and probe_day != state_day:
        _qs_status_cache_clear()
        _QSFilterStatusState.day = ""
        chunks = _qs_status_chunks(req_codes, _QS_STATUS_BATCH)
        total = len(chunks)
        for i in range(len(chunks)):
            _qs_status_fetch_chunk(chunks[i], i + 1, total, miss)
    elif state_day:
        total = (n_req + _QS_STATUS_BATCH - 1) // _QS_STATUS_BATCH
        first = req_codes[:_QS_STATUS_BATCH]
        prices, reasons, resp_day, batch_ok = _qs_status_fetch_chunk(first, 1, total, miss)
        rest_codes = req_codes[_QS_STATUS_BATCH:]
        if not batch_ok:
            _qs_status_cache_clear()
            _QSFilterStatusState.day = ""
            for b in req_bares:
                miss.add(b)
        elif resp_day and resp_day == state_day:
            cache = _qs_status_cache_get()
            rest_missing = []
            for c in rest_codes:
                b = _bare_code(c)
                if b not in cache:
                    rest_missing.append(c)
            if rest_missing:
                chunks = _qs_status_chunks(rest_missing, _QS_STATUS_BATCH)
                total2 = 1 + len(chunks)
                for i in range(len(chunks)):
                    _qs_status_fetch_chunk(chunks[i], i + 2, total2, miss)
        elif resp_day:
            rest_chunks = _qs_status_chunks(rest_codes, _QS_STATUS_BATCH)
            total2 = 1 + len(rest_chunks)
            for i in range(len(rest_chunks)):
                _qs_status_fetch_chunk(rest_chunks[i], i + 2, total2, miss)
        else:
            _qs_status_cache_clear()
            _QSFilterStatusState.day = ""
            cache = _qs_status_cache_get()
            for b in prices.keys():
                cache[b] = prices[b]
            rest_chunks = _qs_status_chunks(rest_codes, _QS_STATUS_BATCH)
            total2 = 1 + len(rest_chunks)
            for i in range(len(rest_chunks)):
                _qs_status_fetch_chunk(rest_chunks[i], i + 2, total2, miss)
    else:
        pd_mod = globals().get("_qs_pd")
        np_mod = globals().get("_qs_np")
        legacy = bool(cache) and pd_mod is None and np_mod is None
        if legacy:
            missing = []
            for c in req_codes:
                b = _bare_code(c)
                if b not in cache:
                    missing.append(c)
            if missing:
                chunks = _qs_status_chunks(missing, _QS_STATUS_BATCH)
                total = len(chunks)
                for i in range(len(chunks)):
                    _qs_status_fetch_chunk(chunks[i], i + 1, total, miss)
        else:
            if cache:
                _qs_status_cache_clear()
            chunks = _qs_status_chunks(req_codes, _QS_STATUS_BATCH)
            total = len(chunks)
            for i in range(len(chunks)):
                _qs_status_fetch_chunk(chunks[i], i + 1, total, miss)
    cache = _qs_status_cache_get()
    for b in req_bares:
        if b not in cache:
            miss.add(b)


def _qs_status_history_close(code, miss=None):
    cache = _qs_status_cache_get()
    try:
        b = _bare_code(code)
    except Exception:
        b = str(code)
    if b in cache:
        return cache[b]
    if miss is not None:
        return None
    try:
        df = get_history(count=5, frequency="1d", field=["close"],
                         security_list=code, fq="pre", include=False)
        if df is not None and hasattr(df, "iloc") and len(df) > 0:
            try:
                v = float(df.iloc[-1].get("close", 0) or 0)
            except Exception:
                v = 0.0
            if _qs_math.isfinite(v) and v > 0:
                cache[b] = v
                return v
    except Exception:
        pass
    return None


def _qs_is_delisting_risk(code, miss=None):
    """退市风险兜底（P-D9，price 分支）：当日 close < 1 → 剔除。

    本地对齐 is_delisting_risk（close<1）；取数失败返回 False（fail-open）。
    """
    try:
        v = _qs_status_history_close(code, miss)
        if v is None:
            return False
        return v < _QS_FILTER_DELISTING_THRESHOLD
    except Exception:
        return False


def filter_stock_by_status(stocks, filter_type=None, query_date=None, *args, **kwargs):
    """平台原生过滤后，'ST' 语义补退市风险兜底（close<1 剔除）→ 与本地候选池一致。"""
    result = _QSFilterStatusState.orig(stocks, filter_type, query_date, *args, **kwargs)
    try:
        ft = filter_type if filter_type is not None else ["ST", "HALT", "DELISTING"]
        if "ST" in ft:
            _qs_status_cache_get()
            miss = set()
            _qs_status_prefetch_closes(result, miss)
            result = [c for c in result if not _qs_is_delisting_risk(c, miss)]
    except Exception as exc:
        try:
            gap = len(result) if result is not None else 0
        except Exception:
            gap = 0
        _qs_status_warn(0, 0, gap, "wrapper_error", exc)
    _qs_shape_check("filter_stock_by_status", "list", result)
    return result
'''


# source_import 日期归一化注入（2026-08-22，框架方案 PTrade 平台对齐治理 v4 §3.1 A3）
# 平台实测（测试456/908）：PTrade get_trade_days() 无 end_date 返回全量日历（含未来），
# 且日期格式混用 YYYYMMDD / datetime.date / 'YYYY-MM-DD'；本地 get_trade_days 已实现
# 'YYYY-MM-DD' ndarray + 缺省过滤至当前回测日（ptrade_api.py:1486-1497，不改）。
# A3 = PTrade 转换侧注入：格式归一 + 未来过滤（与本地同语义），策略层零自维护兜底。
# 补充：get_stock_info 返回的 listed_date 一并归一化（本地 'YYYY-MM-DD' string 契约）。
_QS_DATE_NORM_EXT = '''
{marker}
# [qs-import-generated] 交易日历/上市日归一化注入（source_import 门控扩展，2026-08-22）
# get_trade_days：PTrade 无 end_date 返回全量日历（含未来）+ 格式混用 → 归一 'YYYY-MM-DD' + <= today 过滤
# get_stock_info(listed_date)：统一 'YYYY-MM-DD'（与本地契约一致）
class _QSDateNormState:
    """原始 get_trade_days/get_stock_info 引用。

    class 属性承载（平台白名单识别 class 语句）。捕获时机 = 本模板 def 之前
    （此刻 get_trade_days/get_stock_info 仍是平台注入原函数，def 之后会被包装
    覆盖——若在 def 后惰性 globals() 解析会拿到包装自身 → 递归，2026-08-22 实证）。
    get_trade_days/get_stock_info 是真实 PTrade API（冒烟调用成功），顶层引用安全；
    非平台 API（如 current_price）才必须在顶层避免引用（见 A2 说明）。
    """
    orig_days = None
    orig_info = None


_QSDateNormState.orig_days = get_trade_days
_QSDateNormState.orig_info = get_stock_info


def _qs_norm_date_str(value):
    """把 PTrade 各种日期返回（str/date/datetime/YYYYMMDD）统一成 'YYYY-MM-DD'。"""
    if value is None:
        return ""
    if hasattr(value, 'year') and hasattr(value, 'month') and hasattr(value, 'day'):
        return "%04d-%02d-%02d" % (value.year, value.month, value.day)
    text = str(value)
    if len(text) == 10 and text[4] == '-' and text[7] == '-':
        return text
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) == 8:
        return "%s-%s-%s" % (digits[:4], digits[4:6], digits[6:8])
    return text


def get_trade_days(start_date=None, end_date=None, count=None, *args, **kwargs):
    """本地同语义包装：'YYYY-MM-DD' 列表 + 缺省 end_date 时过滤至当前回测日。"""
    result = _QSDateNormState.orig_days(start_date, end_date, count, *args, **kwargs)
    days = [_qs_norm_date_str(x) for x in result] if result is not None else []
    today = _qs_today_str()
    if end_date is None and today:
        days = [d for d in days if d and d <= today]
    _qs_shape_check('get_trade_days', 'list', days)
    return days


def get_stock_info(stocks, field=None, *args, **kwargs):
    """listed_date 归一化包装（'YYYY-MM-DD'，与本地契约一致）。"""
    result = _QSDateNormState.orig_info(stocks, field, *args, **kwargs)
    if field is None or 'listed_date' in (field if isinstance(field, (list, tuple)) else [field]):
        try:
            if isinstance(result, dict):
                for code in result:
                    rec = result[code]
                    if rec is not None and hasattr(rec, 'get'):
                        rec['listed_date'] = _qs_norm_date_str(rec.get('listed_date'))
        except Exception:
            pass
    _qs_shape_check('get_stock_info', 'dict', result)
    return result


def _qs_today_str():
    """当前回测日（'YYYY-MM-DD'）。

    优先取 A2 统一链的最近交易日 stamp（由 get_history 数据流推导，PIT 正确）；
    无记录时返回 ''（不过滤——保持与平台原始行为一致，避免错误截断）。
    """
    try:
        s = _QSLastCloseState.stamp
        if s:
            return str(s)[:10]
    except Exception:
        pass
    try:
        ctx = _QSContextHolder.ctx
        dt = getattr(ctx, 'current_dt', None)
        if dt is not None:
            return str(dt.date() if hasattr(dt, 'date') else dt)[:10]
    except Exception:
        pass
    return ''


class _QSContextHolder:
    ctx = None


def _qs_ctx_holder():
    return _QSContextHolder.ctx


def _qs_set_context(ctx):
    _QSContextHolder.ctx = ctx
'''

# P-D10 get_fundamentals 契约对齐注入（2026-08-22，框架方案 docs/p-d10-gf-contract-design.md）
# 平台探针实证（probe_gf_contract_ptrade.py，测试123 2026-08-22）：
#   U1: 平台 get_fundamentals 原生接受 list —— 单次调用返回 index=股票代码 的合并 DataFrame；
#   U2: 返回 index=code ✓；end_date/publ_date 为 object 'YYYY-MM-DD' 字符串（本地为数值时间戳，
#       策略 _latest_by_code 以 dtype=float 强转+数值排序 → 必须归一为 YYYYMMDD 数值，否则 ValueError）；
#   U3: 平台返回固定列集（fields 不做列过滤）→ 按请求 fields 列筛选（本地 ptrade_api available 同构）；
#       请求字段不在返回列集 → 平台吞错返回空 df → 识别为 QS_SHIM_FIELD_MISSING 显性失败（必查项①，
#       不得当正常空处理）；date 'YYYYMMDD'/'YYYY-MM-DD'/None 均可用；is_dataframe kwarg 三形态同值（透传）。
# 注入模板铁律（既有三条）：class 属性承载 / def 前捕获 / 非平台 API 顶层禁引
# （get_fundamentals 是真实平台 API，def 前捕获安全）。批量 shim 走本 wrapper（DF 拼装，本地 B1 契约）。
_QS_FUNDAMENTALS_EXT = '''
{marker}
# [qs-import-generated] get_fundamentals 契约对齐包装（P-D10，2026-08-22；
# v8.3 整合：B6c range+PIT 主路径 / B8 缺列种子短路 / P-A2 eps 口径映射，2026-08-31）
# list 原生单调用 + 列筛选 + end_date/publ_date 数值归一 + 形状自检（QS_SHIM_SHAPE_VIOLATION）
import pandas as _qs_pd
import numpy as _qs_np


# P-A2 eps 口径保真常量（单一来源，v8.3 整合——旧版独立 _QS_FIDELITY_EPS_EXT 另含
# def get_fundamentals，注入在后 → 同名覆盖本 wrapper 全部修复（B6c/seeds/PIT），
# 平台复验 v8.0~v8.2 总根因）。此处直接烘焙，产物始终只有一个 get_fundamentals。
_QS_FIDELITY_EPS_BASIS = '{eps_basis}'
_QS_FIDELITY_EPS_FIELD_MAP = {{'passthrough': {{}}, 'basic': {{'eps': 'basic_eps'}},
                               'diluted': {{'eps': 'diluted_eps'}}}}
_QS_FIDELITY_EPS_FIELD_MAP_REV = {{
    plat: loc for _basis, _m in _QS_FIDELITY_EPS_FIELD_MAP.items() for loc, plat in _m.items()}}
if _QS_FIDELITY_EPS_BASIS not in ('passthrough', 'basic', 'diluted'):
    raise RuntimeError('_QS_FIDELITY_EPS_BASIS=%r 非法（允许 passthrough/basic/diluted）'
                       % (_QS_FIDELITY_EPS_BASIS,))


class _QSFundState:
    orig = None


_QSFundState.orig = get_fundamentals


# 本地→平台 字段名映射（P-D10 探针二/三结论：growth_ability 表平台自有命名。
# or_yoy → operating_revenue_grow_rate 数值对照实证：000001.SZ/600000.SS @2026-03-31
# 平台值 == 本地 or_yoy（4.6516 / 1.4176，Δ=0.0000，同百分点单位同符号）。
# np_yoy 不映射（600000 Δ=0.72pct 口径差，无策略消费）；映射只翻译列名，不代理本地契约。
_QS_GF_FIELD_MAP = {{'or_yoy': 'operating_revenue_grow_rate'}}
# valuation 表列名映射（2026-09-04 §17 实证版；§16 推断版作废）：QS_VAL_MODE 探针实测
# 平台估值列集 = a_floats/a_shares/b_floats/b_shares/dividend_ratio/float_value/h_shares/
# naps/pb/pcf/pe_dynamic/pe_static/pe_ttm/ps/ps_ttm/roe/total_shares/total_value。
# ① 平台无 pe_ratio（本地 pe_ratio≡s.pe_ttm 别名同源）→ pe_ratio↔pe_ttm；
# ② pb_ratio/ps_ratio/pcf_ratio→pb/ps/pcf；total_share↔total_shares；
# ③ float_value/total_value/a_floats 平台同名存在（circ_mv 推断作废）；
# ④ 换手列平台名=turnover_rate（第八轮 cols 尾段 trading_day,turnove… 实证；§17「无换手
#    列」系 170 字符探针截断误判，教训登记证据 §18）→ turnover_ratio↔turnover_rate
#    直映（与本地 s.turnover_rate AS turnover_ratio 同源同量纲 %）；合成退居兜底。
_QS_VAL_PLATFORM_MAP = {{'pe_ratio': 'pe_ttm', 'pe_ratio_lyr': 'pe_static',
                         'pb_ratio': 'pb', 'ps_ratio': 'ps', 'pcf_ratio': 'pcf',
                         'total_share': 'total_shares',
                         'turnover_ratio': 'turnover_rate'}}
_QS_VAL_PLATFORM_REV = {{'pe_ttm': 'pe_ratio', 'pe_static': 'pe_ratio_lyr',
                         'pb': 'pb_ratio', 'ps': 'ps_ratio', 'pcf': 'pcf_ratio',
                         'total_shares': 'total_share',
                         'turnover_rate': 'turnover_ratio'}}
# 语义澄清（2026-09-07 B8）：本表是「平台列 ↔ 本地主名」双射。逆翻译语义 = 平台列保留 +
# 主名补充（非重命名覆盖）——消费方（_qs_frame_to_contract / _qs_fund_select_fields）以
# 别名保留方式构造返回 DataFrame，使本地双列并存契约（主名 + 别名）在转换端完整还原。
# 表内容不可重排/改键（正向 _QS_VAL_PLATFORM_MAP 与其互逆，双侧消费方依赖）。


# 2026-09-04 §17 get_history 末值提取（形态双兼容：平台宽表列=码 / 本地长表行=码，
# §17 探针实证两端形状不同 → NaN 教训）。
def _qs_gf_hist_last(hist, fld, secs):
    out = dict()
    try:
        if hist is None or not len(hist):
            return out
        # 本地长表形态（§17 探针实证：多码 concat 行序≠secs 序、code 列被字段筛选丢弃
        # → 位置对齐不可靠）→ 逐码单调用（仅小列表；平台宽表列=码永不走此分支，
        # 单码 count=1 时 (1,1) 表亦天然正确）。
        try:
            if (hasattr(hist, 'columns') and fld in hist.columns
                    and not any(c in hist.columns for c in secs)):
                if len(secs) <= 8:
                    for c in secs:
                        try:
                            _v1 = get_history(1, frequency='1d', field=[fld],
                                              security_list=[c], fq=None, include=False)
                            out[c] = float(_v1.iloc[-1][fld]) if (_v1 is not None and len(_v1)) else float('nan')
                        except Exception:
                            out[c] = float('nan')
                    return out
                return out
        except Exception:
            out = dict()
        for c in secs:
            val = float('nan')
            try:
                if hasattr(hist, 'columns') and c in hist.columns:
                    _s = hist[c]
                    if hasattr(_s, 'dropna'):
                        _s = _s.dropna()
                    if len(_s):
                        val = float(_s.iloc[-1])
            except Exception:
                val = float('nan')
            if val != val:
                try:
                    val = float(hist.iloc[-1][c])
                except Exception:
                    val = float('nan')
            if val != val:
                try:
                    val = float(hist.loc[c, fld])
                except Exception:
                    val = float('nan')
            out[c] = val
    except Exception:
        pass
    return out


# 2026-09-04 §16 估值自愈判据辅助：任一请求字段缺失/整列 NaN → 需回退重试
def _qs_gf_val_missing_any(df, field_list):
    try:
        if df is None or not len(df) or not field_list:
            return True
        for f in field_list:
            if f not in df.columns:
                return True
            try:
                col = df[f]
                ok = False
                for v in col.tolist():
                    sv = str(v).strip().lower()
                    if sv and sv not in ('nan', 'none', 'nat'):
                        ok = True
                        break
                if not ok:
                    return True
            except Exception:
                return True
        return False
    except Exception:
        return True


def _qs_gf_plat_field(table, f):
    """请求字段 → 平台字段（valuation 表按运行时列名判型映射，其余走 _QS_GF_FIELD_MAP）。"""
    if table == 'valuation' and _qs_val_map_enabled() and f in _QS_VAL_PLATFORM_MAP:
        return _QS_VAL_PLATFORM_MAP[f]
    return _QS_GF_FIELD_MAP.get(f, f)


def _qs_val_map_enabled():
    """valuation 列名判型（2026-09-04 §17 实证版）：fields=None 探针取平台真实列集，
    g 缓存（每次回测一次）。判别式（第七轮实证）：平台**无 pe_ratio**（pe 族只有
    pe_ttm/pe_dynamic/pe_static）且**有 pb/ps/pcf 短名**；本地必有 pe_ratio
    （pe_ttm 为共存别名，不可作判据——第六轮 float_value 判式误判教训）。
    探针失败 → 保守本名列（与未映射旧行为一致，纯增益）。"""
    try:
        _g = _qs_g_obj()
        if _g is not None:
            m = getattr(_g, '_qs_val_cols_mode', None)
            if m is not None:
                return m == 'platform'
        _probe = _QSFundState.orig(['600000.SS'], 'valuation', is_dataframe=True)
        _cols = set(str(c) for c in _probe.columns) if _probe is not None and hasattr(_probe, 'columns') else set()
        _mode = 'local'
        if _cols and 'pe_ratio' not in _cols and (
                'pe_ttm' in _cols or 'pb' in _cols or 'ps' in _cols):
            _mode = 'platform'
        # B8 种子校准（2026-09-07）：判型 platform 即平台列集已实测（§17 QS_VAL_MODE
        # 含 total_shares；total_share 经正向映射 _QS_VAL_PLATFORM_MAP 可达）→ gap 种子
        # 中 v8 时代旧实证（total_share/total_shares 平台缺列）与事实矛盾 → 原位永久
        # 剔除。否则 gap 短路先于别名保留构造执行，请求直接返回 NaN 契约行（PTrade
        # 「测试1」total_shares 场景零交易同族根因）。判型 local（探针失败/本地）→
        # 种子语义不变（保守，纯增益）。
        if _mode == 'platform':
            try:
                _QS_GF_GAP_SEEDS.discard(('valuation', 'total_share'))
                _QS_GF_GAP_SEEDS.discard(('valuation', 'total_shares'))
            except Exception:
                pass
        log.info('QS_VAL_MODE %s cols=%s' % (_mode, ','.join(sorted(_cols))[:400]))
        if _g is not None:
            _g._qs_val_cols_mode = _mode
        return _mode == 'platform'
    except Exception as _e:
        log.warning('QS_VAL_MODE probe fail %s（回退本名列）' % (type(_e).__name__,))
        return False
_QS_GF_FIELD_MAP_REV = {{v: k for k, v in _QS_GF_FIELD_MAP.items()}}


def _qs_norm_report_date(value):
    """'YYYY-MM-DD' / YYYYMMDD → epoch 毫秒（end_date 契约 v8.7）或 YYYYMMDD float（publ_date）。
    本地策略以 np.datetime64(int(end_date),'ms') 消费（F-Score L86/92）与
    pd.to_datetime(..., unit='ms', utc=True)（CANSLIM L391）——end_date 必须 epoch 毫秒，
    数值 YYYYMMDD（20250331）会被当作 1970+20250331ms→1970-01-01 垃圾日期 → prev
    同月日匹配崩 → 同比项恒加分 → fscore 虚高（v8.6 实跑 166 vs 探针复算 79 的残留根因）。"""
    try:
        import datetime as _qs_dt
        text = str(value).strip()
        if not text or text.lower() in ('nan', 'none', 'nat'):
            return None
        if len(text) == 10 and text[4] == '-' and text[7] == '-':
            _t = text[:4] + text[5:7] + text[8:10]
        else:
            _t = text
        if _t.isdigit() and len(_t) == 8:
            _d = _qs_dt.datetime(int(_t[:4]), int(_t[4:6]), int(_t[6:8]))
            return _d.replace(tzinfo=_qs_dt.timezone.utc).timestamp() * 1000.0
        if _t.isdigit():
            # 已是 epoch 毫秒（10+ 位）或本地原值 → 原样
            return float(_t)
        return None
    except Exception:
        return value


def _qs_norm_publ_date(value):
    """publ_date → YYYYMMDD float（PIT 过滤比较用，策略不消费）。"""
    try:
        text = str(value).strip()
        if len(text) == 10 and text[4] == '-' and text[7] == '-':
            return float(text[:4] + text[5:7] + text[8:10])
        if len(text) == 8 and text.isdigit():
            return float(text)
    except Exception:
        pass
    return value


def _qs_norm_fund_dates(df):
    """日期列归一（v8.7 契约：end_date → epoch 毫秒；publ_date → YYYYMMDD float）。"""
    try:
        if 'end_date' in df.columns:
            df['end_date'] = [_qs_norm_report_date(x) for x in df['end_date']]
    except Exception:
        pass
    try:
        if 'publ_date' in df.columns:
            df['publ_date'] = [_qs_norm_publ_date(x) for x in df['publ_date']]
    except Exception:
        pass
    return df


def _qs_fund_select_fields(df, fields, table=None):
    """按请求 fields 列筛选（本地 ptrade_api.py:763-768 available 同构）。
    请求字段不在返回列集 → QS_SHIM_FIELD_MISSING 一次性显性警报 + 登记 (table,field) gap
    （B8：平台缺列确认后短路，不再逐次告警/平台调用刷屏——v8 平台 total_share 60+ 次/日
    = 每次回退平台调用）；全部缺失 → 1 行 NaN 契约 DataFrame（P-D10 v1.2，⑦ 降级 RD-1）。"""
    if not fields:
        return df
    field_list = [fields] if isinstance(fields, str) else list(fields)
    # B8 别名兜底（2026-09-07，valuation 逆翻译别名修复双保险）：请求字段不在返回列集
    # 但存在别名（经 _QS_VAL_PLATFORM_REV 双向派生）时，从别名列复制填充——保证策略请求
    # 任意名（本地主名或别名）都能取到值，杜绝 QS_SHIM_FIELD_MISSING 误报/误登记 gap。
    # 钉死三点（审计§二.3）：① table=='valuation' 门控（别名表仅从 valuation REV 派生，
    # 防跨表误吸收 eps/growth 语义）；② 必须在 available/missing 计算之前复制（先复制后判
    # 缺失，否则 B8 known_gaps 会把 (valuation, pe_ttm) 永久登记短路）；③ 无别名的字段
    # 缺列仍照常 alarm（真缺列语义不被吞掉，下方 missing 循环保留）。
    if table == 'valuation' and df is not None and hasattr(df, 'columns') and len(df):
        try:
            df = df.copy()
            _alias_pairs = []
            for _pk, _lk in _QS_VAL_PLATFORM_REV.items():
                _alias_pairs.append((_pk, _lk))
                _alias_pairs.append((_lk, _pk))
            for _f in field_list:
                if _f in df.columns:
                    continue
                for _src, _dst in _alias_pairs:
                    if _dst == _f and _src in df.columns:
                        df[_f] = df[_src]
                        break
        except Exception:
            pass
    available = [f for f in field_list if f in df.columns]
    missing = [f for f in field_list if f not in df.columns]
    _gaps = _qs_gf_known_gaps()
    for _f in missing:
        if table and (table, _f) in _gaps:
            continue  # 已登记缺口 → 不再告警
        log.warning('QS_SHIM_FIELD_MISSING get_fundamentals table=%s field=%s '
                    '(requested but absent in platform return; contract gap)'
                    % (table or '?', _f))
        if table:
            _qs_gf_mark_gap(table, _f)
    if available:
        _out = df[available]
        if missing:
            # P-D10 v1.2：部分缺列 → 保留 available 值 + 缺失列补 NaN（策略 KeyError 免疫，
            # NaN 数学比较恒 False → ⑦ 类判定自然降级；v7 _qs_fund_fields_merge 同款语义）
            _out = _out.copy()
            for _f in missing:
                _out[_f] = float('nan')
        return _out
    # 全部字段缺失 → 平台吞错返回空 df（growth_ability 无 or_yoy 实证）：
    # P-D10 v1.2 缺列降级语义（2026-08-31，B8/B2-⑦）：返回 1 行 NaN 契约 DataFrame，
    # 而非空 columns-frame——策略"无数据加分"分支（如 ⑦ ts_now is None）不再误加分，
    # NaN 比较恒 False → 平台降级不判（RD-1）；列契约保留，策略 KeyError 免疫；
    # 完整性过滤仍自然剔除（NaN 参与数学比较恒 False）。显性警报先行（下方循环）。
    _nan = _qs_pd.DataFrame([[float('nan')] * len(field_list)], columns=field_list)
    return _nan


def _qs_frame_to_contract(df, secs, fields, table):
    """平台原始返回 → 本地契约：index=code 防御 + 字段名逆翻译 + 列筛选 + 日期数值归一 + 空行为。"""
    if df is None or not hasattr(df, 'columns') or not hasattr(df, 'index'):
        return _qs_fund_select_fields(_qs_pd.DataFrame(), fields, table)
    # 字段名逆翻译（平台列名 → 本地列名；growth_ability 表 + 映射命中才 rename）
    if table == 'growth_ability':
        try:
            df = df.rename(columns=_QS_GF_FIELD_MAP_REV)
        except Exception:
            pass
    # valuation 逆翻译（2026-09-04 §16 + 2026-09-07 B8 别名修复）：平台 pe_ttm/circ_mv/
    # turnover_rate → 本地名，采用「别名保留」而非「rename 覆盖」：保留平台原始列 + 新增
    # 本地主名列（主名已存在则不覆盖、平台列不存在则跳过；赋值前 copy 防平台返回帧原位修改）。
    # 本地 provider 双列并存（duckdb_data_access query_valuation_* :1422/1463 pe_ttm AS pe_ratio +
    # pe_ttm 裸列），策略可请求任意名——rename 覆盖会使 pe_ttm 类别名列在转换端消失，
    # 触发 QS_SHIM_FIELD_MISSING → 空池（PTrade 平台「测试1」零交易根因）。
    if table == 'valuation':
        try:
            df = df.copy()
            for _plat_col, _loc_col in _QS_VAL_PLATFORM_REV.items():
                if _plat_col not in df.columns:
                    continue
                if _loc_col in df.columns:
                    continue
                df[_loc_col] = df[_plat_col]
        except Exception:
            pass
    # P-A2 返回逆翻译（v8.3 整合进统一 wrapper）：平台 basic_eps/diluted_eps 列 →
    # 本地 eps/diluted_eps 名（策略无感知）；常量由 _QS_FIDELITY_EPS_EXT 提供。
    if table == 'eps' and _QS_FIDELITY_EPS_BASIS != 'passthrough':
        try:
            df = df.rename(columns=_QS_FIDELITY_EPS_FIELD_MAP_REV)
        except Exception:
            pass
    if not len(df):
        return _qs_fund_select_fields(df, fields, table)
    _idx = df.index
    is_code_index = False
    try:
        _s = str(_idx[0])
        is_code_index = bool(_s) and ('.' in _s or (_s.isdigit() and len(_s) >= 5))
    except Exception:
        is_code_index = False
    if not is_code_index:
        # 防御路径：平台返回 RangeIndex 等非代码 index → 用 code 列/行序重建（探针实证平台返回 code index）
        if 'code' in df.columns:
            df = df.set_index(df['code'].astype(str))
            df = df.drop(columns=['code'])
        elif len(df) == len(secs) and df.index.equals(_qs_pd.RangeIndex(len(df))):
            df = df.copy()
            df.index = [str(c) for c in secs]
    df = _qs_norm_fund_dates(df)
    return _qs_fund_select_fields(df, fields, table)


# ---- 2026-09-03 平台吸收（docs/strategy-compiler/gf-date-synthesis-design.md）----
# date=None 的白名单财务表调用 → 拼接前一日 PIT（对齐本地 get_fundamentals date=None →
# prev_date 语义；平台 get_fundamentals 仅 date 形态 list 批量已被 P-D10 探针实证，
# date=None 形态 income_statement 实测空返回 P2=0）。调用方显式传 date 时零影响（纯增益）。
# 顶层 import datetime（嵌套 import 别名会被 LOCAL-API-WHITELIST 误 BLOCK，2026-09-03 转换实证；
# 顶层模块名 + 属性调用为校验器已承认形态）。
import datetime
_QS_GF_DATE_SYNTH_TABLES = (
    'income_statement', 'balance_statement', 'cashflow_statement',
    'valuation', 'eps', 'profit_ability', 'growth_ability')
# 平台 list 单调用码数上限规避（P-D10 实证 500 码 OK；800 码空返回实证 2026-09-03）
_QS_GF_LIST_CHUNK = 500
# 报表表 range 路由（2026-09-03 §14）：平台 income_statement date 形态为披露时点单期语义
# （v8/v8.1 实证：date=2025-03-31 时返回 2024-12-31）——策略需 ≥2 年报期计算 CAGR → P2=0；
# P1 探针实证报表走 start_year/end_year range（12 期季报+PIT 可复现）。窗口 5 年覆盖 L-4 基期。
_QS_GF_STATEMENT_TABLES = ('income_statement', 'balance_statement', 'cashflow_statement')
_QS_GF_STATEMENT_RANGE_YEARS = 5


def _qs_gf_value_cols_allnan(df):
    """range 结果值域全空检测（2026-09-03 §15）：元数据列（end/publ/code/secu）之外全部
    None/NaN → True（本地引擎 years-only 形态值域空实证；平台 years-only 数值齐全 → False）。"""
    try:
        _vc = [c for c in df.columns if c not in ('end_date', 'publ_date', 'code', 'secu_code')]
        if not _vc or not len(df):
            return False
        for _i in range(min(len(df), 3)):
            _row = df.iloc[_i]
            for _c in _vc:
                _v = _row.get(_c)
                if _v is not None:
                    _vs = str(_v).strip().lower()
                    if _vs and _vs not in ('nan', 'none', 'nat'):
                        return False
        return True
    except Exception:
        return False


def _qs_prev_trade_day_str():
    """前一交易日 'YYYY-MM-DD'（gf-date-synthesis-design.md）。

    链：① captured ctx.previous_date（平台/本地标准属性）→ ② ctx.current_dt-1 →
    ③ _qs_today_str()-1 → ④ None（fail-open，调用方回退原 date=None，不阻断）。
    """
    _ctx = None
    try:
        _ctx = _QS_RUNTIME_CTX
    except Exception:
        _ctx = None
    if _ctx is None:
        try:
            _ctx = _QSContextHolder.ctx
        except Exception:
            _ctx = None
    try:
        if _ctx is not None:
            _pd = getattr(_ctx, 'previous_date', None)
            if _pd is not None:
                _s = str(_pd)[:10]
                if len(_s) == 10 and '-' in _s:
                    return _s
            _cd = getattr(_ctx, 'current_dt', None)
            if _cd is not None:
                try:
                    _d = _cd - datetime.timedelta(days=1)
                    return str(_d)[:10]
                except Exception:
                    pass
    except Exception:
        pass
    # ③ 回退链终点：不再依赖 _qs_today_str（该 helper 属 date-norm ext，随 get_trade_days/
    # get_stock_info 门控注入；funds wrapper 单独注入时不可用——2026-09-03 CANSLIM 实证
    # 悬空引用 NameError + LOCAL-API-WHITELIST 双重失败）。ctx 不可得 → None（fail-open）。
    return None


def get_fundamentals(security, table='valuation', fields=None, date=None,
                     is_dataframe=True, start_year=None, end_year=None,
                     report_types=None, *args, **kwargs):
    """本地契约包装：list 原生单调用 → DataFrame(index=code, columns=fields)。

    返回结构与本地 get_fundamentals（ptrade_api.py:698-772 / 1421-1442）一致：
    index=ptrade_code、columns=fields（筛选后）、end_date/publ_date 数值归一、
    空 → 1 行 NaN 契约 DataFrame(columns=fields) 不抛错（P-D10 v1.2，缺列降级）。
    防御路径：list 调用失败 → 逐码循环退化。
    本地→平台字段名映射：请求 fields 按 _QS_GF_FIELD_MAP 翻译（or_yoy→operating_revenue_grow_rate），
    返回列名逆翻译回本地名（_qs_frame_to_contract 内 rename）；策略按本地列名消费。

    B6 平台契约（2026-08-28，文档 L2335）：date 与 start_year/end_year 互斥。
    date+range 并存（本地 provider 支持）→ 平台 date-only 双查询拆分（date / date-1年），
    concat 返回多期；探针 P1（2026-08-31）：平台原生 start_year 多期返回
    index=multi2(end_date, secu_code) 击穿本地 index=code 契约 → 并存绝不透传 start_year。
    仅 start_year/end_year（无 date）→ 原样透传（平台原生多期，P1 实证 12 行）。
    B9/B10（2026-08-31）：平台无 get_fundamentals_batch → 批量 = list 模式
    （P-D10 实证 500 码 0.05s）；_qs_gf_maybe_prefetch 在 g.universe 全池就绪后
    自动触发当月两期批量预取（破逐股流控卡死），失败静默回退逐股。"""
    _secs = security if isinstance(security, (list, tuple)) else [security]
    # 2026-09-03 平台吸收（gf-date-synthesis-design.md 追加 §13）：平台 get_fundamentals
    # list 单调用存在码数上限——P-D10 实证 500 码 OK，本策略 800 码（本地批 800）平台
    # 空返回 P2=0（date 形态已实证仍空 → 码数上限）。→ 超限自递归分块（≤500/块，语义
    # 等价：分块独立走完整下游并 concat，index=code 唯一、列契约一致；本地无此限制亦
    # 行为不变）。常量单点可调。
    if len(_secs) > _QS_GF_LIST_CHUNK:
        _chunk_frames = []
        for _ci in range(0, len(_secs), _QS_GF_LIST_CHUNK):
            _sub = get_fundamentals(
                _secs[_ci:_ci + _QS_GF_LIST_CHUNK], table, fields, date,
                is_dataframe=is_dataframe, start_year=start_year, end_year=end_year,
                report_types=report_types, *args, **kwargs)
            if _sub is not None and len(_sub):
                _chunk_frames.append(_sub)
        if not _chunk_frames:
            _df = _qs_pd.DataFrame()
        else:
            _df = _qs_pd.concat(_chunk_frames)
        _qs_shape_check('get_fundamentals', 'dataframe', _df)
        return _df
    _field_list = [fields] if isinstance(fields, str) else (list(fields) if fields else None)
    # P-A2 eps 口径（2026-08-24，v8.3 整合）：eps 表且 basis 命中 → eps→basic_eps/diluted_eps
    # 请求翻译；其余走 _QS_GF_FIELD_MAP。常量由 _QS_FIDELITY_EPS_EXT（注入在后，仅常量）
    # 提供，函数体运行时解析（调用时不要求定义顺序）。
    if _field_list is not None and table == 'eps' and _QS_FIDELITY_EPS_BASIS != 'passthrough':
        _m = _QS_FIDELITY_EPS_FIELD_MAP.get(_QS_FIDELITY_EPS_BASIS, {{}})
        _plat_fields = [_m.get(f, f) for f in _field_list]
    else:
        _plat_fields = ([_qs_gf_plat_field(table, f) for f in _field_list]
                        if _field_list is not None else None)
    # §18：turnover_ratio 经 _QS_VAL_PLATFORM_MAP 直映 turnover_rate（平台原生存在），
    # §17 的「请求剔除+合成」不再需要；合成块退居兜底（仅当映射后列仍缺失/全 NaN 才触发）。
    # 2026-09-03 平台吸收（gf-date-synthesis-design.md）：date=None + 白名单财务表 →
    # 拼接前一日 PIT（本地 date=None → prev_date 语义）；platform 仅 date 形态实证。
    if date is None and table in _QS_GF_DATE_SYNTH_TABLES:
        _eff = _qs_prev_trade_day_str()
        if _eff:
            date = _eff
            log.info('QS_GF_DATE_SYNTH table=%s prev=%s（date=None → 前日 PIT）'
                     % (table, _eff))
        else:
            log.warning('QS_GF_DATE_SYNTH table=%s FAIL（前日不可合成，回退 date=None）'
                        % table)
    # P-D13b-B（任务一 2026-09-06）：gap 短路【上移】至 range 路由之前——
    # 失配定谳（w15 实测 + 代码结构核验）：原 gap 短路位于 range 主路径之后，
    # range 每次先外呼 → gap 登记永不生效（income ghost 二次请求仍 1 次平台调用，
    # "每请求 1 次调用"现状锁定断言在卷）。上移后：已登记 gap 命中 → 直接 NaN 契约行，
    # 免 range 外呼（恢复 v8.1 "二次短路 0 调用"契约）。
    try:
        if _field_list and set(_field_list) <= _qs_gf_gap_shortcut(table, _field_list):
            _df = _qs_pd.DataFrame([[float('nan')] * len(_field_list)], columns=_field_list)
            _qs_shape_check('get_fundamentals', 'dataframe', _df)
            return _df
    except Exception:
        pass
    # 2026-09-03 平台吸收（gf-date-synthesis-design.md §14）：报表表 → range 形态路由。
    # 平台 income_statement date 形态 = 披露时点单期（v8/v8.1 实证），策略需 ≥2 年报期 →
    # P2=0；P1 实证 range（start_year/end_year）返回 12 期季报 + PIT 可复现。仅当调用方
    # 未显式传 start_year/end_year 且 date 已就绪时补窗口；显式传参路径零影响（纯增益）。
    if (table in _QS_GF_STATEMENT_TABLES and date is not None
            and start_year is None and end_year is None):
        try:
            _sy = int(str(date)[:4]) - _QS_GF_STATEMENT_RANGE_YEARS
            _ey = int(str(date)[:4])
            start_year, end_year = _sy, _ey
            log.info('QS_GF_STATEMENT_RANGE table=%s date=%s years=%d-%d'
                     % (table, str(date)[:10], _sy, _ey))
        except Exception:
            pass
    # B6c 分派（2026-08-31 18:20，v8.1 平台复验二轮修正）：date 与 start_year/end_year 并存。
    # 主路径 = 平台原生 range 多期透传（探针 P1 实证 start_year/end_year → 12 期季报齐全、
    # index=multi2(end_date,secu_code)、含 publ_date 列、PIT 可复现 9/12）→ multi2 拍平 →
    # publ_date<=date PIT 过滤（对齐本地『ann_date<=date 最新已披露』）→ 本地 _latest_statement
    # 自取 cur(最新期)+prev(年-1 同月日) 两行。
    # 否决 date-only 双查询（v8/v8.1 实证）：平台 date 查询为披露时点语义——date=2025-03-31
    # 时 2025 一季报未披露 → 平台返回 2024-12-31，恒拿不到『cur 期年-1 同月日』期 →
    # prev 恒 None → 同比项恒加分 → fscore_pass=166 稳定虚高（vs 本地 97）。
    # multi2 由 _qs_multi_flat 拍平（审计 B-1 裁定击穿本地 index=code 契约 → wrapper 层修复，
    # 不透传多级 index 给策略）。
    if (date is not None) and (start_year is not None or end_year is not None):
        try:
            _qs_gf_progress(_secs, table, 'range:%s' % date)
            # v8.8 B6c range 缓存读：命中免平台调用；miss 触发全池分组预取
            _qs_gf_maybe_prefetch_range(_secs, table, fields, date, start_year, end_year)
            _ckey = _qs_gf_range_cache_key(table, fields)
            _cdf = None
            if _secs is not None and (not isinstance(_secs, (list, tuple)) or len(_secs) == 1):
                # v8.8：策略有多种传参形态（单码 str 或单元素 list）→ 单码一律走缓存
                _hit_code = _secs[0] if isinstance(_secs, (list, tuple)) else _secs
                _cdf = _qs_gf_range_cache_hit(_hit_code, table, fields)
            if _cdf is not None and report_types is None:
                # v8.8 缓存命中：预取 df 已是 contract 后多期形态（与逐码路径同构）
                _qs_shape_check('get_fundamentals', 'dataframe', _cdf)
                return _cdf
            _raw = _QSFundState.orig(_secs, table, fields=_plat_fields,
                                     start_year=start_year, end_year=end_year,
                                     is_dataframe=is_dataframe, *args, **kwargs)
            # 2026-09-03 自愈（§15）：years-only range 结果「行在但值域全空」（本地引擎
            # years-only 形态：end/publ_date 元数据在、operating_revenue 等全 None 实证——
            # 须在 pit 之前检测，pit 会把空值行剔光致后置检测失明）→ 以 date+years 重试
            # （本地引擎该形态数值齐全实证）；平台 P1 实证 years-only 数值齐全 → 不触发，
            # 零影响（纯增益）。
            if (len(_raw) and table in _QS_GF_STATEMENT_TABLES
                    and _qs_gf_value_cols_allnan(_raw)):
                try:
                    _raw = _QSFundState.orig(
                        _secs, table, fields=_plat_fields,
                        date=date, start_year=start_year, end_year=end_year,
                        is_dataframe=is_dataframe, *args, **kwargs)
                    log.info('QS_GF_RANGE_LOCAL_RETRY table=%s date=%s years=%d-%d'
                             % (table, str(date)[:10], start_year, end_year))
                except Exception:
                    pass
            _raw = _qs_multi_flat(_raw)
            # v8.5 PIT 位置修复（2026-08-31 五次复验实证 fscore_pass=4）：PIT 过滤必须在
            # _qs_frame_to_contract（字段筛选）之前——策略请求 fields 不含 publ_date，
            # 放后面则 publ_date 已被丢弃 → 过滤恒不生效 → 平台 range 返回的未披露期
            # （如 2026-06-30 中报，8 月底才披露）未被剔除 → cur 取错期（本地 2026-03-31
            # vs 平台 2026-06-30）→ 数值/阈值判定全偏（fscore_pass 166→4）。
            _raw = _qs_pit_filter(_raw, date)
            _df = _qs_frame_to_contract(_raw, _secs, fields, table)
            if report_types is not None:
                _df = _qs_filter_report_types(_df, report_types)
            if len(_df):
                _qs_shape_check('get_fundamentals', 'dataframe', _df)
                # v8.8：QS_GF_META 审计已退役（边界复核定论，噪音移除）
                return _df
        except Exception as _exc:
            log.warning('GF-RANGE-FAILOPEN get_fundamentals date+range %s: %s'
                        % (type(_exc).__name__, _exc))
        # 回退（B6b 保底）：date-only 双查询（cur + curED 年-1同月日窗口），平台披露时点
        # 语义下命中率有限，仅防主路径异常时给出两期近似。
        try:
            _cur_raw = _QSFundState.orig(_secs, table, fields=_plat_fields, date=date,
                                         is_dataframe=is_dataframe, *args, **kwargs)
            _cur = _qs_frame_to_contract(_cur_raw, _secs, fields, table)
            _prev_date = _qs_prev_window_date(_cur, date)
            _prev_raw = _QSFundState.orig(_secs, table, fields=_plat_fields, date=_prev_date,
                                          is_dataframe=is_dataframe, *args, **kwargs)
            _prev = _qs_frame_to_contract(_prev_raw, _secs, fields, table)
            _parts = [_f for _f in (_cur, _prev) if _f is not None and len(_f)]
            if not _parts:
                _df = _qs_fund_select_fields(_qs_pd.DataFrame(), fields, table)
            else:
                _df = _qs_pd.concat(_parts)
                if report_types is not None:
                    _df = _qs_filter_report_types(_df, report_types)
            if len(_df):
                _qs_shape_check('get_fundamentals', 'dataframe', _df)
                return _df
        except Exception as _exc:
            log.warning('GF-RANGE-FAILOPEN2 get_fundamentals date+range %s: %s'
                        % (type(_exc).__name__, _exc))
    # B8 gap 短路（2026-08-31 v8 平台复验修正）：请求字段全部已确认缺列（g 缓存）→
    # 直接返回 1 行 NaN 契约（免平台调用 + 免告警刷屏——v8 实证 total_share 60+ 次/日）。
    try:
        if _field_list and set(_field_list) <= _qs_gf_gap_shortcut(table, _field_list):
            _df = _qs_pd.DataFrame([[float('nan')] * len(_field_list)], columns=_field_list)
            _qs_shape_check('get_fundamentals', 'dataframe', _df)
            return _df
    except Exception:
        pass
    # B9/B10：平台自动批量预取（纯增益；无池/失败静默回退逐股）
    try:
        _qs_gf_maybe_prefetch(_secs, table, _field_list, date)
    except Exception:
        pass
    # 预取缓存命中（单码）→ 免平台调用（破流控）；未命中回退下方平台调用
    if len(_secs) == 1:
        try:
            _cached = _qs_gf_auto_cache_get(_secs[0], table, date, _field_list)
            if _cached is not None:
                _qs_shape_check('get_fundamentals', 'dataframe', _cached)
                return _cached
        except Exception:
            pass
    try:
        _qs_gf_progress(_secs, table, date)
        _df = _QSFundState.orig(_secs, table, fields=_plat_fields, date=date,
                                is_dataframe=is_dataframe, *args, **kwargs)
        _df = _qs_frame_to_contract(_df, _secs, fields, table)
    except Exception as exc:
        log.warning('GF-FAILOPEN get_fundamentals list-call %s: %s' % (type(exc).__name__, exc))
        _frames = []
        for _code in _secs:
            try:
                _one = _QSFundState.orig(_code, table, fields=_plat_fields, date=date,
                                         is_dataframe=is_dataframe, *args, **kwargs)
                if _one is None or not hasattr(_one, 'columns'):
                    continue
                _one = _qs_frame_to_contract(_one, [_code], fields, table)
                if len(_one) > 0:
                    _frames.append(_one)
            except Exception as exc2:
                log.warning('GF-FAILOPEN get_fundamentals %s %s: %s' % (_code, type(exc2).__name__, exc2))
        if not _frames:
            _df = _qs_pd.DataFrame(columns=[fields] if isinstance(fields, str)
                                   else (fields or []))
        else:
            _df = _qs_pd.concat(_frames)
    # 2026-09-04 §18 兜底合成（主路径=turnover_rate 直映；仅映射后列仍缺失/全 NaN 才到这里）：
    # tv% = volume×close/float_value×100（量纲自洽：三量同环境单位互消，wan-yuan/yuan
    # 歧义由中值数量级带自动校准 [med>200→/1e4；med<0.005→×1e4]，平台/本地通吃）。
    # 失败 → 保 NaN + vhit/chit 命中计数审计（策略 L423 自然降级仅 CV 判定，不掩差异）。形态双兼容：平台宽表（列=码）/本地长表（行=码）。
    if (table == 'valuation' and _field_list and 'turnover_ratio' in _field_list
            and len(_df) and _qs_val_map_enabled()
            and _qs_gf_val_missing_any(_df, ['turnover_ratio'])):
        try:
            _vmap = _qs_gf_hist_last(get_history(
                1, frequency='1d', field=['volume'], security_list=list(_secs),
                fq=None, include=False), 'volume', _secs)
            _cmap = _qs_gf_hist_last(get_history(
                1, frequency='1d', field=['close'], security_list=list(_secs),
                fq=None, include=False), 'close', _secs)
            if 'float_value' in _df.columns:
                _raw_tv = []
                for _code in _df.index:
                    _vv = _vmap.get(_code, float('nan'))
                    _cc = _cmap.get(_code, float('nan'))
                    try:
                        _fv = float(_df.loc[_code, 'float_value'])
                    except Exception:
                        _fv = float('nan')
                    _raw_tv.append(_vv * _cc / _fv * 100.0
                                   if (_fv == _fv and _fv > 0 and _vv == _vv and _cc == _cc)
                                   else float('nan'))
                _srt = sorted(v for v in _raw_tv if v == v and v > 0)
                _scale = 1.0
                if _srt:
                    _med = _srt[len(_srt) // 2]
                    if _med > 200.0:
                        _scale = 1e-4
                    elif _med < 0.005:
                        _scale = 1e4
                _df['turnover_ratio'] = [v * _scale if v == v else v for v in _raw_tv]
                _vh = sum(1 for _x in _vmap.values() if _x == _x)
                _chg = sum(1 for _x in _cmap.values() if _x == _x)
                log.info('QS_VAL_TRU_SYNTH n=%d med=%s scale=%g vhit=%d chit=%d'
                         % (len(_raw_tv), ('%.4f' % _med) if _srt else 'na',
                            _scale, _vh, _chg))
            else:
                log.warning('QS_VAL_TRU_SYNTH fail float_value missing')
        except Exception as _te:
            log.warning('QS_VAL_TRU_SYNTH exc %s' % (type(_te).__name__,))
    # 2026-09-04 §16 valuation 自愈（try/except 汇合后，覆盖异常与全 NaN 两路）：
    # 映射名取回空/全 NaN → 原生命名重试（本地引擎形态）；仍失败 → 列名探针一次性
    # 打印平台真实列（QS_SHIM_VAL_COLS，一轮收敛，不掩差异）。平台正常返回 → 不触发。
    if (table == 'valuation' and _field_list
            and any(f in _QS_VAL_PLATFORM_MAP for f in _field_list)
            and (not len(_df) or _qs_gf_value_cols_allnan(_df))):
        try:
            _fb = _QSFundState.orig(_secs, table, fields=_field_list, date=date,
                                    is_dataframe=is_dataframe, *args, **kwargs)
            _fb = _qs_frame_to_contract(_fb, _secs, fields, table)
            if len(_fb) and not _qs_gf_value_cols_allnan(_fb):
                _df = _fb
            elif len(_secs):
                # 第七轮实证：date=date 形态 fields=None 返回空列集 → 探针必须不带 date
                _probe = _QSFundState.orig(_secs[:2], table, is_dataframe=True)
                if _probe is not None and hasattr(_probe, 'columns'):
                    _cl = ','.join([str(c) for c in _probe.columns][:40])
                    log.info('QS_SHIM_VAL_COLS %s' % (_cl[:220],))
        except Exception as _fe:
            log.warning('QS_SHIM_VAL_FALLBACK %s: %s'
                        % (type(_fe).__name__, str(_fe)[:100]))
    # 2026-09-04 §21 ROE 覆盖确认探针（诊断注入，行为零改动；双端对齐差异分析裁定项③）。
    # 【重建记录】初版于 2026-09-04 被共享核心文件叠加写覆盖丢失（v10 线 c9a20ab 提交吞没
    # 未提交改动），本版为修正重建：触发判据改「roe 列缺失/整列 NULL」（平台 1-4 月 P3<P2
    # 实证形态是行在而 roe=NULL，非缺行——初版仅判缺行致探针哑火，第九轮平台日志无探针行）。
    # 每 run 一次性 dump roe 空值码清单 + 首个空值码全列探测（fields=None 不带 date——第七轮
    # 实证 date+fields=None 返回空列集）→ 判「永久缺列 vs 期间(季报)roe 空」。fail-soft 仅日志。
    if (table == 'profit_ability' and _field_list and 'roe' in _field_list
            and len(_secs) > 1 and _df is not None and len(_df) > 0
            and _qs_gf_val_missing_any(_df, ['roe'])):
        try:
            _g = _qs_g_obj()
            if _g is not None and getattr(_g, '_qs_roe_probed', False):
                pass
            else:
                if _g is not None:
                    _g._qs_roe_probed = True
                _missing = []
                for _c in _secs:
                    try:
                        _v = float(_df.loc[_c, 'roe'])
                        if _v != _v:
                            _missing.append(str(_c))
                    except Exception:
                        _missing.append(str(_c))
                if _missing:
                    log.info('QS_ROE_PROBE missing=%d/%d list=%s'
                             % (len(_missing), len(_secs), ','.join(_missing[:10])))
                    _mc = _missing[0]
                    _full = _QSFundState.orig([_mc], 'profit_ability', is_dataframe=True)
                    if _full is not None and hasattr(_full, 'columns') and len(_full):
                        _eds = None
                        try:
                            if 'end_date' in _full.columns:
                                _eds = [str(_qs_np.datetime64(int(float(x)) + 8 * 3600 * 1000, 'ms'))[:10]
                                        for x in _full['end_date'].tolist()[:8]
                                        if x is not None and str(x) not in ('nan', 'None')]
                        except Exception:
                            _eds = None
                        log.info('QS_ROE_PROBE detail code=%s cols=%s rows=%d ends=%s roecol=%s'
                                 % (_mc, ','.join([str(c) for c in _full.columns])[:150],
                                    len(_full), (_eds or [])[:8],
                                    'roe' in [str(c) for c in _full.columns]))
                    else:
                        log.info('QS_ROE_PROBE detail code=%s EMPTY（无任何行=覆盖缺失）' % (_mc,))
                    _inc = _QSFundState.orig([_mc], 'income_statement', date=date,
                                             is_dataframe=True)
                    log.info('QS_ROE_PROBE income-ref code=%s rows=%d'
                             % (_mc, len(_inc) if _inc is not None and hasattr(_inc, '__len__') else -1))
                else:
                    log.info('QS_ROE_PROBE roe-null set empty（全部有值）')
        except Exception as _re:
            log.warning('QS_ROE_PROBE exc %s' % (type(_re).__name__,))
    _qs_shape_check('get_fundamentals', 'dataframe', _df)
    return _df


def _qs_gf_progress(secs, table, date):
    """v8.7b 可观测性：wrapper 平台原语调用进度日志（定位 v8.7 平台卡死点，
    2026-08-31）——每表每月首 3 次 + 每 50 次打一行 QS_GF_CALL（table/date/序号）。
    卡住时最后一条日志即平台挂起的死调用。"""
    try:
        _g = _qs_g_obj()
        _n = 0
        if _g is not None:
            _c = getattr(_g, '_qs_gf_call_n', {{}})
            _k = '%s|%s' % (table, str(date)[:7])
            _n = _c.get(_k, 0) + 1
            _c[_k] = _n
            _g._qs_gf_call_n = _c
        if _n <= 1 or _n % 200 == 0:
            log.info('QS_GF_CALL n=%d table=%s date=%s secs=%d'
                     % (_n, table, str(date)[:10], len(secs)))
    except Exception:
        pass


def _qs_prev_window_date(cur_df, date):
    """B6b 回退路径平台同比窗口日期：cur 最新 end_date（epoch 毫秒契约，v8.7）还原
    'YYYY-MM-DD' 后反推（cur 年-1 + 同月日）。注：平台 date 查询为披露时点语义，
    该窗口常取不到期（主路径已改 range 多期 + PIT）。"""
    try:
        if cur_df is not None and len(cur_df) and 'end_date' in cur_df.columns:
            _ser = cur_df['end_date'].dropna()
            if len(_ser):
                _max = float(max(float(x) for x in _ser))
                _s = str(_qs_np.datetime64(int(_max), 'ms'))[:10]
                return str(int(_s[:4]) - 1) + _s[4:]
    except Exception:
        pass
    return str(int(str(date)[:4]) - 1) + str(date)[4:]

def _qs_multi_flat(df):
    """平台 range 多期返回 index=multi2(end_date, secu_code) → 普通行拍平：
    按 index 重建 end_date / code 列后 reset（探针 P1 实证，审计 B-1 裁定击穿本地
    index=code 契约 → wrapper 层修复，不透传多级 index）。非 MultiIndex 原样返回。"""
    if df is None or not hasattr(df, 'index'):
        return df
    try:
        if df.index.nlevels < 2:
            return df
    except Exception:
        return df
    try:
        _idx = list(df.index)
        _out = df.copy()
        _out['end_date'] = [str(_x[0]) for _x in _idx]
        if 'code' not in _out.columns and 'secu_code' not in _out.columns:
            _out['code'] = [(_x[1] if len(_x) > 1 else None) for _x in _idx]
        _out = _out.reset_index(drop=True)
        return _out
    except Exception:
        return df


def _qs_pit_filter(df, date):
    """平台 range 全期行过滤（对齐本地『ann_date<=date 最新已披露』）。PIT 判据
    （v8.6，2026-08-31 P5-7 实证）：
      1) 值域兜底：非 end_date/publ_date 数值列全 NaN（未披露占位，如 2026-06-30 中报
         range 返回 NaN 行）→ 剔除（不问 publ_date——平台 list+range 模式 publ_date
         全空，P5-1 empty=18 实证，仅靠 publ_date 无法剔占位期）
      2) publ_date 有值且 > date → 剔除；缺失/空串 → 不据此剔除
    关键：空串绝不能 astype(float)（P5-1 ValueError）→ 逐行安全比对。原始 BUG 链路：
    空串 ValueError → wrapper FAILOPEN/整表放行 → NaN 占位期被 _latest_statement 取为
    cur → fscore 实跑 3（P5-7 平台复算 79 的差异源，RD-4）。"""
    if df is None or not len(df) or 'publ_date' not in df.columns:
        return df
    try:
        import re as _qs_re
        _dn = _qs_re.sub(r'\\D', '', str(date))[:8]
        if not _dn.isdigit() or len(_dn) != 8:
            return df
        _dn = float(_dn)
        _val_cols = [c for c in df.columns if c not in ("end_date", "publ_date", "code", "secu_code")]
        keep = []
        for _i in range(len(df)):
            _row = df.iloc[_i]
            # 1) 值域兜底：数值列全 NaN → 未披露占位剔除
            _all_nan = True
            for _c in _val_cols:
                _v = _row.get(_c)
                try:
                    _vs = str(_v).strip() if _v is not None else ""
                    if _vs and _vs.lower() not in ("nan", "none", "nat"):
                        _all_nan = False
                        break
                except Exception:
                    _all_nan = False
                    break
            if _all_nan:
                keep.append(False)
                continue
            # 2) publ_date 判据（2026-09-03：数值单元先按数值处理——np.float64(…ms) 经 str() 拼
            # digits 会多尾 0（1535558400000.0 → 14 位）→ /1000 后年份爆表 2456 → 全剔；
            # 数值直取 [ms→YYYYMMDD] / [YYYYMMDD float]，平台字符串形态回退）
            _s = str(_row.get('publ_date') or "").strip()
            if not _s or _s.lower() in ("nan", "none", "nat"):
                keep.append(True)          # 空/缺失 → 不据此剔除（平台 list+range 全空）
                continue
            _pnum = None
            try:
                _f = float(_s)
                if _f == _f and _f != 0:
                    if abs(_f) >= 1e11:    # epoch 毫秒（本地引擎 publ_date=ann_date ms 实证）
                        _pnum = float(datetime.datetime.utcfromtimestamp(
                            _f / 1000.0 + 8 * 3600).strftime('%Y%m%d'))
                    elif _f >= 1e7:        # YYYYMMDD float
                        _pnum = float(str(int(_f))[:8])
            except (TypeError, ValueError):
                _num = _qs_re.sub(r'\\D', '', _s)
                if len(_num) == 8:
                    _pnum = float(_num)
            if _pnum is not None:
                keep.append(_pnum <= _dn)
            else:
                keep.append(True)          # 无法判定 → 不据此剔除（值域兜底已挡占位期）
        return df[[bool(b) for b in keep]]
    except Exception:
        return df

# B8 缺列种子（探针 P2 实证，2026-08-31）：balance/income/valuation × 8 净资产/股本字段
# 平台全 EMPTY（KeyError not in index）→ 首调即短路（免平台调用免告警刷屏，v8/v8.1 实证
# total_share 60+ 次/日）。运行时动态 gap（_qs_gf_mark_gap）追加合并。
_QS_GF_GAP_SEEDS = set()
for _qs_gap_t in ('balance', 'income', 'valuation'):
    for _qs_gap_f in ('total_equity', 'total_hldr_eqy', 'total_hldr_eqy_excl_min_int',
                      'total_hldr_eqy_inc_min_int', 'total_share', 'total_shares',
                      'capital_reserve', 'share_capital'):
        _QS_GF_GAP_SEEDS.add((_qs_gap_t, _qs_gap_f))


def _qs_gf_known_gaps():
    """已知缺列集 = 探针实证种子 ∪ 运行时登记（g._qs_gf_field_gaps）；无 g/未登记 → 种子集。

    种子过时项校准（2026-09-07 B8）在 _qs_val_map_enabled 判型 platform 处原位执行
    （probe 判型成功后 discard total_share/total_shares 两项）——本函数不触发判型 probe
    （每次 known_gaps 调用都 probe 会破坏 probe 计数契约，test_p10_wrapper_* 基线）。"""
    _gaps = set(_QS_GF_GAP_SEEDS)
    _g = _qs_g_obj()
    if _g is not None:
        _gaps.update(getattr(_g, '_qs_gf_field_gaps', None) or set())
    return _gaps


def _qs_gf_mark_gap(table, field):
    """登记缺列（一次性告警 + 短路依据；B8 平台缺列确认后不再逐次平台调用/刷屏）。"""
    _g = _qs_g_obj()
    if _g is None or not table or not field:
        return
    _gaps = getattr(_g, '_qs_gf_field_gaps', None) or set()
    _gaps.add((table, field))
    _g._qs_gf_field_gaps = _gaps


def _qs_gf_gap_shortcut(table, field_list):
    """已确认缺列命中集（约束 wrapper：命中全部请求字段 → 直接 NaN 行短路）。
    注：模板经 .format 渲染，禁止 set 推导式字面量（花括号括 f 遍历式会被当作占位符）。"""
    _gaps = _qs_gf_known_gaps()
    if not _gaps or not field_list:
        return set()
    _hit = set()
    for _f in field_list:
        if (table, _f) in _gaps:
            _hit.add(_f)
    return _hit


_QS_REPORT_TYPE_MD = {{1: '0331', 2: '0630', 3: '0930', 4: '1231'}}


def _qs_filter_report_types(df, report_types):
    """B-1 report_types 多期过滤（2026-08-31 探针 P1：平台 report_types 为 start_year 模式
    参数，date 模式不可传）→ 双查询返回后按 end_date 月日过滤（1/2/3/4 → 0331/0630/0930/1231）。
    v8.7：end_date 为 epoch 毫秒契约——经 np.datetime64 还原 'MMDD'（YYYYMMDD 数值切片 [4:8]
    对 ms epoch 失效，2026-08-31 v8.6 复验后修复）。
    2026-09-03 §15：UTC 截断偏移——本地报告期零点为北京时间，UTC 取 'MMDD' 整体早一天
    （12-31 → '1230'）致年报行漏配；+8h 后还原。"""
    try:
        _md = _QS_REPORT_TYPE_MD.get(int(report_types))
        if _md and df is not None and len(df) and 'end_date' in df.columns:
            def _mm(_v):
                try:
                    _t = str(_qs_np.datetime64(int(float(_v)) + 8 * 3600 * 1000, 'ms'))
                    return _t[5:7] + _t[8:10]
                except Exception:
                    return ''
            _ser = df['end_date'].map(_mm)
            return df[_ser == _md]
    except Exception:
        pass
    return df


def _qs_gf_pit_filter(df, date):
    """B-1 publ_date PIT 过滤（2026-08-31 探针 P1：publ_date≤date 过滤 12 行→9 行可复现）：
    返回 publ_date 数值 ≤ date 数值 的行。本地 provider / 平台 date 模式均已 PIT，
    本 helper 供多期查询/审计/未来显式语义使用。v8.7：日期归一用 _qs_norm_publ_date
    （YYYYMMDD 比较语义）——_qs_norm_report_date 现为 end_date 契约（epoch 毫秒），
    混用会把 publ_date（YYYYMMDD）误判（2026-08-31）。"""
    if df is None or not len(df) or date is None or 'publ_date' not in df.columns:
        return df
    try:
        _d = float(_qs_norm_publ_date(str(date)))
        _ok = df['publ_date'].map(
            lambda _x: (float(_qs_norm_publ_date(_x)) if _x == _x else _d) <= _d)
        return df[_ok]
    except Exception:
        return df


# v8.8（2026-08-31 批复）：大池分组预取 + B6c range 缓存——噪音/慢双修。
# 平台单码 range（fscore 249 只 × 3 表 + ROE）≈1000 次往返 ≈15 分钟；
# 3 码/组 list（P5-7 实证安全）→ ~332 次 ≈3 倍提速；行为等价（缓存同源同值）。
def _qs_gf_range_cache_key(table, flds):
    """B6c range 缓存 key 规范化：预取与命中必须同构（end_date/publ_date 恒入键，
    否则 预取 key(含日期列) ≠ 命中 key(仅请求列) → 恒 miss）。v8.8。"""
    _n = ["end_date", "publ_date"] + [f for f in (flds or [])
                                      if f not in ("end_date", "publ_date")]
    return "%s|%s" % (table, ",".join(sorted(_n)))


def _qs_gf_range_cache_hit(code, table, flds):
    """B6c range 预取缓存读：命中返回 contract 后多期 df（同单码 B6c 产物），
    miss/无缓存 → None（调用方回退平台调用）。v8.8。"""
    try:
        _g = _qs_g_obj()
        _c = getattr(_g, "_qs_gf_range_cache", None)
        if not _c:
            return None
        return _c.get(_qs_gf_range_cache_key(table, flds), {{}}).get(str(code))
    except Exception:
        return None


def _qs_gf_maybe_prefetch_range(secs, table, field_list, date, start_year, end_year):
    """B6c range 全池分组预取（v8.8，替代 >32 整体 SKIP）：
    首个 range 调用触发该表全池 3 码/组 list range 预取 → _qs_gf_range_cache；
    后续同表同字段单码 B6c 命中缓存免平台调用。幂等按 (table,月,字段族)；
    失败逐组 continue + 整表标 done（fail-open 回退逐股，防再挂）。
    调用形态与探针 P5-7 分组 3 码实证一致（83 组跑通）。"""
    _g = _qs_g_obj()
    _pool = None
    try:
        _pool = getattr(_g, "universe", None) or getattr(_g, "candidates", None)
    except Exception:
        _pool = None
    if not _pool or len(_pool) <= 1:
        return
    _mkey = str(date)[:7]
    _k = "%s|%s|%s" % (table, _mkey, "|".join(sorted(field_list or [])))
    _done = dict(getattr(_g, "_qs_gf_range_prefetched", {{}}))
    if _done.get(_k):
        _g._qs_gf_range_prefetched = _done
        return
    _flds = ["end_date", "publ_date"] + [f for f in (field_list or []) if f not in ("end_date", "publ_date")]
    _plat = _plat_fields_of(_flds, table)
    _cache = getattr(_g, "_qs_gf_range_cache", None)
    if _cache is None:
        _cache = {{}}
        _g._qs_gf_range_cache = _cache
    _ckey = _qs_gf_range_cache_key(table, _flds)
    _by_key = _cache.setdefault(_ckey, {{}})
    import numpy as _qs_np8
    for _i in range(0, len(_pool), 3):
        _grp = list(_pool[_i:_i + 3])
        try:
            _raw = _QSFundState.orig(_grp, table, fields=_plat,
                                    start_year=start_year, end_year=end_year,
                                    is_dataframe=True)
        except Exception:
            continue
        if _raw is None or not len(_raw):
            continue
        try:
            _dfp = _qs_multi_flat(_raw)
            _dfp = _qs_pit_filter(_dfp, date)
            _dfp = _qs_frame_to_contract(_dfp, _grp, _flds, table)
            for _c2 in _grp:
                _sub = _dfp[_dfp.index == _c2] if len(_dfp) else None
                if _sub is not None and len(_sub):
                    _by_key[str(_c2)] = _sub.copy()
        except Exception:
            continue
    _done[_k] = 1
    _g._qs_gf_range_prefetched = _done
    log.info("QS_GF_PREFETCH_RANGE date=%s table=%s pool=%d groups=%d" % (
        str(date)[:10], table, len(_pool), (len(_pool) + 2) // 3))


def _qs_gf_maybe_prefetch(secs, table, field_list, date):
    """B9/B10 自动批量预取（2026-08-31，平台无 get_fundamentals_batch → list 模式，
    P-D10 实证 500 码 0.05s FULL；破逐股 1488 次/日流控卡死）：
    策略在 g.universe/g.candidates 设全池后，首个单码/小批 get_fundamentals 触发
    该表当月两期（date / date-1年）全池 list 预取 → g._qs_gf_cache；后续单码命中
    _qs_gf_auto_cache_get 免平台调用。纯增益：无池/失败静默回退逐股，不改变契约返回。
    缓存按月幂等（g._qs_gf_prefetched[table] == 月 key）。"""
    _g = _qs_g_obj()
    _pool = None
    try:
        _pool = getattr(_g, 'universe', None) or getattr(_g, 'candidates', None)
    except Exception:
        _pool = None
    if not _pool or date is None:
        return
    _dkey = str(date)[:10]
    _mkey = _dkey[:7]
    _done = getattr(_g, '_qs_gf_prefetched', {{}})
    if _done.get(table) == _mkey:
        return
    if isinstance(secs, (list, tuple)) and len(secs) > 32:
        return  # 已是批量调用 → 无需预取
    # v8.4 平台卡死修复（2026-08-31 四次复验）：大池禁止批量 list 预取——fscore
    # universe=300 时首个 ROE 单码触发 profit_ability 全池 list（2 期×300 码），
    # 平台该表 list 批量未获探针实证（P-D10 仅 income/valuation 500 码 0.05s）、
    # 实测挂起（日志停在 QS_GF_PREFETCH 后）。>32 码跳过批量预取 → 回退逐股
    # （v7/v8.2 覆盖版同路径可跑完 07-01）；池 ≤32（小池策略）保留批量预取。
    # SKIP 按月幂等（_done[table]=_mkey），避免后续单码每次重复打 SKIP 日志。
    if len(_pool) > 32:
        log.info('QS_GF_PREFETCH_SKIP date=%s table=%s pool=%d（>32 不批量预取，逐股回退）'
                 % (_dkey, table, len(_pool)))
        _done[table] = _mkey
        _g._qs_gf_prefetched = _done
        return
    _mkey = _dkey[:7]
    _done = getattr(_g, '_qs_gf_prefetched', {{}})
    if _done.get(table) == _mkey:
        return
    _cache = getattr(_g, '_qs_gf_cache', None)
    if _cache is None:
        _cache = {{}}
        _g._qs_gf_cache = _cache
    _prev_date = str(int(_dkey[:4]) - 1) + _dkey[4:]
    _flds = ['end_date'] + [f for f in (field_list or []) if f != 'end_date']
    for _dk in (_dkey, _prev_date):
        try:
            _raw = _QSFundState.orig(_pool, table, fields=_plat_fields_of(_flds, table),
                                     date=_dk, is_dataframe=True)
            _df = _qs_frame_to_contract(_raw, _pool, _flds, table)
        except Exception as _e:
            log.warning('QS_GF_PREFETCH table=%s date=%s error=%s（回退逐股）'
                        % (table, _dk, repr(_e)[:60]))
            continue
        if _df is None or not len(_df):
            continue
        _by_code = _cache.setdefault(table, {{}})
        for _code in _pool:
            try:
                _r = _df.loc[_code] if _code in _df.index else None
                if _r is None:
                    continue
                if getattr(_r, 'ndim', 1) > 1:
                    _r = _r.sort_values('end_date').iloc[-1]
                _by_code.setdefault(str(_code), {{}})[_dk] = _r
            except Exception:
                continue
    _done[table] = _mkey
    _g._qs_gf_prefetched = _done
    log.info('QS_GF_PREFETCH date=%s table=%s pool=%d' % (_dkey, table, len(_pool)))


def _qs_gf_auto_cache_get(code, table, date, field_list):
    """单码预取缓存读（B9）：date 视角最近一期单行 → 本地契约 df(index=[code], cols=fields)。
    未命中/无缓存 → None（调用方回退平台调用）。"""
    _g = _qs_g_obj()
    _cache = getattr(_g, '_qs_gf_cache', None)
    if not _cache:
        return None
    _by_code = _cache.get(table)
    if not _by_code:
        return None
    _rows = _by_code.get(str(code))
    if not _rows:
        return None
    _dk = str(date)[:10]
    _cand = [(_k, _sr) for (_k, _sr) in _rows.items() if _k and str(_k)[:10] == _dk]
    if not _cand:
        return None
    _cand.sort(key=lambda _p: float(_p[1].get('end_date') or 0))
    _sr = _cand[-1][1]
    _flds = list(field_list) if field_list else [c for c in _sr.index if c != 'end_date']
    _out = _qs_pd.DataFrame([[float(_sr.get(f)) for f in _flds]], columns=_flds)
    _out.index = [code]
    return _out


def _plat_fields_of(flds, table='valuation'):
    """请求字段集 → 平台字段集（_QS_GF_FIELD_MAP 翻译；batch/list 预取同构）。

    table 感知（2026-09-04 §16）：valuation 表用平台聚源列名映射（与主调用一致，
    避免预取路径 KeyError/空值）。"""
    return [_qs_gf_plat_field(table, f) for f in (flds or [])]


def _qs_equity_probe(code, date):
    """B-2 净资产/总股本可用性一次性探测（2026-08-31 探针 P2：字段族全缺失）：
    g 缓存一次判定；⑦ 平台恒降级由 NaN 缺列自动达成（RD-1），本函数供审计/策略显式用。"""
    _g = _qs_g_obj()
    if getattr(_g, '_qs_equity_checked', False):
        return bool(getattr(_g, '_qs_equity_usable', False))
    if _g is not None:
        _g._qs_equity_checked = True
    _usable = False
    try:
        _eqt = _QSFundState.orig([code], 'balance_statement', fields=['total_equity'],
                                 date=date, is_dataframe=True)
        _clean = _qs_frame_to_contract(_eqt, [code], ['total_equity'], 'balance_statement')
        if _clean is not None and len(_clean) and 'total_equity' in _clean.columns:
            _usable = bool(_clean['total_equity'].notna().any())
    except Exception:
        _usable = False
    if _g is not None:
        _g._qs_equity_usable = _usable
    log.info('QS_EQUITY_PROBE date=%s equity_usable=%s' % (date, _usable))
    return _usable
'''

# ===== B1/B7 get_industry 平台替代（2026-08-31，双端行业剔除对齐） =====
# 平台探针 P4（probe v2.1b）：get_industry 不可用（LOCAL_ONLY）、
# get_industry_stocks('480000.XBHS') 银行 42 只有效（480000 裸码/801780 全形态无效）→
# 反向金融池双码方案（v7 产物实证 finance_pool=121 = 银行42+非银79）。
# 行业码集 _QS_INDUSTRY_CODES 转换期从策略源码烘焙（6 位数字引号字面量，如
# ('801780','801790','480000','490000')）——框架层通用，任意剔除行业语义自动生效。
# 语义差异登记 RD-3：本地 fail-closed（无法确认行业→剔除）vs 平台 fail-open
# （池外/池无效→非金融哨兵 999999→不剔），防平台全剔空仓（B1 初始 300 只根因）。
_QS_INDUSTRY_EXT = '''
{marker}
# [qs-import-generated] get_industry 平台替代包装（B1/B7，2026-08-31）
class _QSIndustryState:
    """平台 get_industry_stocks / get_industry 引用（class 属性承载过平台
    LOCAL-API-WHITELIST；模块级变量持函数引用再调用会被 BLOCK，2026-08-22 实证同款）。"""
    get_industry_stocks_orig = None
    get_industry_orig = None


_QSIndustryState.get_industry_stocks_orig = get_industry_stocks
try:
    _QSIndustryState.get_industry_orig = get_industry
except Exception:
    _QSIndustryState.get_industry_orig = None

# 转换期从策略源码烘焙的行业码集（__QS_INDUSTRY_CODES__ 占位，渲染后替换）
_QS_INDUSTRY_CODES = __QS_INDUSTRY_CODES__


def _qs_finance_pool():
    """懒构建反向金融池（行业码双码尝试：裸/.XBHS/.XBKS；命中即停）；g 缓存一次。
    返回 (pool, valid)。valid=False → 下游回退原生 get_industry + fail-open。"""
    _g = _qs_g_obj()
    _pool = getattr(_g, '_qs_finance_pool', None)
    if _pool is not None:
        return _pool, bool(getattr(_g, '_qs_finance_pool_valid', False))
    _pool = []
    _got = False
    for _ind in _QS_INDUSTRY_CODES:
        for _c in (_ind, _ind + '.XBHS', _ind + '.XBKS'):
            try:
                _members = _QSIndustryState.get_industry_stocks_orig(_c) or []
            except Exception:
                continue
            if _members:
                _got = True
                for _m in _members:
                    if _m not in _pool:
                        _pool.append(_m)
                break
    if _g is not None:
        _g._qs_finance_pool = _pool
        _g._qs_finance_pool_valid = _got
    log.info('QS_INDUSTRY_POOL industries=%s pool_size=%d valid=%s'
             % (','.join(_QS_INDUSTRY_CODES), len(_pool), _got))
    return _pool, _got


def get_industry(code):
    """平台替代：返回本地 get_industry 契约（{{'sw_l1': {{'industry_code': ...}}}}）。
    - 池有效：code ∈ 池 → 首个策略行业码（∈ 策略剔除集 → 剔）；否则 → '999999'
      （非金融哨兵，∉ 策略行业集 → 不剔，fail-open）；
    - 池无效：回退原生 get_industry（如有）；无 → '999999' 不剔 + 一次性告警
      QS_INDUSTRY_UNAVAILABLE（RD-3 降级登记，防本地 fail-closed 全剔空仓）。"""
    _g = _qs_g_obj()
    _pool, _valid = _qs_finance_pool()
    if _valid:
        if str(code) in _pool:
            _hit = _QS_INDUSTRY_CODES[0] if _QS_INDUSTRY_CODES else '999999'
            return {{'sw_l1': {{'industry_code': _hit}}}}
        return {{'sw_l1': {{'industry_code': '999999'}}}}
    if _QSIndustryState.get_industry_orig is not None:
        try:
            _ind = _QSIndustryState.get_industry_orig(code)
            if _ind:
                return _ind
        except Exception:
            pass
    _flag = '_qs_industry_warned'
    if _g is not None and not getattr(_g, _flag, False):
        _g._qs_industry_warned = True
        log.warning('QS_INDUSTRY_UNAVAILABLE get_industry 平台不可用且行业池无效'
                    '（行业剔除降级 fail-open，登记 RD-3）')
    return {{'sw_l1': {{'industry_code': '999999'}}}}
'''

# ===== P-D11 持仓视图归一（2026-08-26，P-POS 平台实证 docs/evidence/pd11-pos-probe-20260826.md） =====
# 平台实证契约事实（F1~F7）：
#   F1 get_positions() 键 = XSHG/XSHE 四位后缀，而 get_Ashares() = .SS/.SZ 两位
#      （同平台双后缀体系并存）→ 策略侧裸串匹配持仓键恒 False（CANSLIM basis=-1.0000、
#      周频三层 tier1 静默、fall_reversal positions 虚报的共同根因，双端对齐分析闭环）；
#   F2 Position.sid = '.SS' 两位形（输出键归一主锚点，恒存在）；
#   F4 残影行：卖出当日 amount=0 行仍在（次日清理）→ amount>0 过滤；
#   F5 get_position('.SH') 平台内部崩溃（NoneType.asset）、裸码返回 cost_basis=None
#      空壳 → 输入必须归一；未持仓返回 amount=0 空仓对象（与本地契约一致）；
#   F3 字段集与本地 ptrade_api.Position 同构（缺 avg_cost → cost_basis 别名；
#      含费口径差 F7 已登记，本注入只对形状不动数值语义）。
# 设计：docs/pd11-position-view-normalization-design.md（v1.2 审定冻结）。
# 归一规则 = 本地权威 security_code_rules.exchange() 五分支序逐字镜像
# （BSE 精确表(920*/legacy 表) → 后缀 → 可转债段 → 5/6/9|0/1/2/3 前缀 → SS 兜底），
# 等价性由 tests/test_pd11_position_view.py T11 差分测试永久钉死；
# _QS_BSE_LEGACY 为转换期烘焙快照（__QS_BSE_SET__/__QS_BSE_N__ 占位，渲染后替换）。
_QS_POSITION_VIEW_EXT = '''
{marker}
# [qs-import-generated] 持仓视图归一注入（P-D11，2026-08-26）
# 输出契约 = 本地 ptrade_api.Position：键 .SS/.SZ/.BJ、无残影行、
# sid/amount/enable_amount/cost_basis/last_sale_price/market_value + avg_cost 别名。
class _QSPositionState:
    """平台原始持仓 API 引用（class 属性承载过平台 LOCAL-API-WHITELIST，
    模块级变量持函数引用再调用会被 BLOCK，2026-08-22 平台实证同款）。"""
    get_positions_orig = None
    get_position_orig = None


_QSPositionState.get_positions_orig = get_positions
_QSPositionState.get_position_orig = get_position

# 北交所存量映射烘焙快照（来源 security_code_rules.BSE_LEGACY_TO_920，
# n=__QS_BSE_N__ 条；官方稳定映射转换期固化；模板自包含——平台无 quantstudio 可导入）。
_QS_BSE_LEGACY = __QS_BSE_SET__


def _qs_norm_code(code):
    """代码归一 → .SS/.SZ/.BJ；本地权威 exchange() 分支序逐字镜像（T11 钉死）：
    ① BSE 精确表（startswith 920 或 ∈ legacy 表）——权威同序，优先于后缀判定
    ② 入参后缀（.SH/.SS/.XSHG→SS；.SZ/.XSHE→SZ；.BJ/.XBJ/.XBSE→BJ）
    ③ 可转债段（110/111/113/118→SS；123/127/128→SZ）
    ④ 前缀（5/6/9→SS；0/1/2/3→SZ；startswith 语义，空串安全）
    ⑤ SS 兜底（权威 unknown 回退=SH）。"""
    s = str(code).strip().upper()
    bare = s.split(".", 1)[0]
    if bare.startswith("920") or bare in _QS_BSE_LEGACY:
        return bare + ".BJ"
    if "." in s:
        suf = s.split(".", 1)[1]
        if suf in ("SH", "SS", "XSHG"):
            return bare + ".SS"
        if suf in ("SZ", "XSHE"):
            return bare + ".SZ"
        if suf in ("BJ", "XBJ", "XBSE"):
            return bare + ".BJ"
        # 未知后缀：剥除走裸码规则
    if bare.startswith(("110", "111", "113", "118")):
        return bare + ".SS"
    if bare.startswith(("123", "127", "128")):
        return bare + ".SZ"
    if bare.startswith(("5", "6", "9")):
        return bare + ".SS"
    if bare.startswith(("0", "1", "2", "3")):
        return bare + ".SZ"
    return bare + ".SS"


def _qs_pos_sid_key(pos, raw_key):
    """输出键归一：主锚 pos.sid（实证 '.SS' 形）；缺失/异常回退 _qs_norm_code(raw_key)。"""
    sid = getattr(pos, "sid", None)
    if sid:
        s = str(sid).upper()
        if s.endswith((".SS", ".SZ", ".BJ")):
            return s
        return _qs_norm_code(s)
    return _qs_norm_code(raw_key)


class _QSPositionView:
    """平台 Position → 本地 ptrade_api.Position 契约视图（透传 + avg_cost 别名）。"""

    def __init__(self, p, key):
        self._p = p
        self._key = key

    def __getattr__(self, name):
        p = object.__getattribute__(self, "_p")
        if name == "sid":
            return object.__getattribute__(self, "_key")
        if name == "avg_cost":
            # 平台无 avg_cost → cost_basis 别名（含费口径差 F7 已登记，不动数值语义）
            return getattr(p, "cost_basis", 0.0)
        if name in ("amount", "enable_amount"):
            return getattr(p, name, 0)
        return getattr(p, name, 0.0)


def get_positions(security=None):
    """键归一 + 残影过滤（amount>0）+ 契约视图；平台返回形态漂移 fail-loud。"""
    raw = _QSPositionState.get_positions_orig()
    if raw is None:
        return {{}}
    try:
        items = list(raw.items())
    except AttributeError:
        raise ValueError("QS_POS_VIEW_VIOLATION get_positions 返回非 dict（%s）"
                         % type(raw).__name__)
    out = {{}}
    for k, p in items:
        try:
            amt = float(getattr(p, "amount", 0) or 0)
        except (TypeError, ValueError):
            amt = 0.0
        if amt <= 0:
            continue
        key = _qs_pos_sid_key(p, k)
        out[key] = _QSPositionView(p, key)
    if security is not None:
        tgt = _qs_norm_code(security)
        return {{tgt: out[tgt]}} if tgt in out else {{}}
    _qs_shape_check("get_positions", "dict", out)
    return out


def get_position(security):
    """输入归一（防 .SH 平台崩溃/裸码空壳）+ 契约视图；空仓语义 amount=0（F5）。"""
    code = _qs_norm_code(security)
    p = _QSPositionState.get_position_orig(code)
    return _QSPositionView(p, code)
'''

# P-D11 渲染：{marker} format + BSE 烘焙快照替换（占位符在 format 之后 replace，
# 避免 248 条映射字面量进入 format 花括号扫描域）。


def _bse_legacy_bare_codes() -> frozenset:
    """权威 BSE legacy 裸码集（security_code_rules.BSE_LEGACY_TO_920 键集）。

    fail-loud：同包内权威文件不可读属环境损坏，静默烘焙空集会让 BJ 判定
    退化为仅 920* 前缀（违反 v1.2 审定「精确表优先」），故显性报错。"""
    try:
        from quantstudio.backtest.libs.security_code_rules import BSE_LEGACY_TO_920
    except Exception as exc:  # pragma: no cover - 环境损坏防护
        raise ValueError(
            "P-D11 BSE 权威映射不可导入（security_code_rules）： %r" % (exc,))
    if not BSE_LEGACY_TO_920:
        raise ValueError(
            "P-D11 BSE 权威映射为空（bse_legacy_code_mapping.json 缺失/损坏）"
            "—— 禁止烘焙空集（fail-loud，见 pd11 设计 v1.2 必改②）")
    return frozenset(str(k).split(".")[0] for k in BSE_LEGACY_TO_920)


def _render_position_view_ext(marker: str) -> str:
    """P-D11 模板渲染：format(marker) → 替换 BSE 烘焙字面量与条数注记。"""
    codes = sorted(_bse_legacy_bare_codes())
    literal = "{%s}" % ", ".join("'%s'" % c for c in codes)
    return (_QS_POSITION_VIEW_EXT.format(marker=marker)
            .replace("__QS_BSE_SET__", literal)
            .replace("__QS_BSE_N__", str(len(codes))))


def _render_industry_ext(marker: str, industry_codes: tuple[str, ...]) -> str:
    """B1 模板渲染：format(marker) → 替换 _QS_INDUSTRY_CODES 烘焙行业码字面量（tuple）。

    industry_codes 为空 → 烘焙空 tuple（wrapper 池空 → fail-open + RD-3 告警，
    转换器另有 warnings 条目；不抛错，保持转换可用）。
    注意：必须渲染为 tuple（模板内 _QS_INDUSTRY_CODES[0] 下标、','.join 保序），
    渲染为 set 会运行 TypeError。"""
    literal = "(%s)" % ", ".join("'%s'" % c for c in industry_codes)
    return (_QS_INDUSTRY_EXT.format(marker=marker)
            .replace("__QS_INDUSTRY_CODES__", literal))


# 2026-09-03 平台吸收（docs/strategy-compiler/ptrade-platform-absorptions-design.md）：
# set_commission 值域下限——平台 arg_checker 要求佣金费率与最低佣金均 >0（IQInvalidArgument 实证）。
# 本地权威语义（min_commission=0 等）由转换层映射到平台可表达下限；常量单点可调（平台实证如不同）。
_COMMISSION_MIN_FLOOR = 0.01        # 平台可表达的下限（≈无最低佣金，F-2 语义忠实，经济影响 <0.01 元/笔）
_COMMISSION_RATIO_FLOOR = 1e-6      # commission_ratio 对称下限（正常策略 ≥万3，不触发）


# ===== P-D13 C1a/C1b/C3a：宇宙差审计 + 北交所过滤 + 窗口审计（2026-08-27） =====
# C1a 板块统计：get_Ashares 返回后输出 QS_ASHARES_BREAKDOWN（定位 322 北交所差）。
# C1b exclude_bse：_QS_EXCLUDE_BSE 常量（转换期 CLI --exclude-bse 烘焙，默认 False
# ——P-D9 纪律：本地语义权威；对齐验证需显式 opt-in）。
# C3a 窗口审计：get_history(count≥100) 返回前输出 QS_HISTORY_WINDOW
# （vol_regime q 0.9333 vs 0.9000 单点故障定位器）。
_QS_DATA_AUDIT_EXT = '''
{marker}
# [qs-import-generated] P-D13 数据层审计注入（C1a/C1b/C3a，2026-08-27）
# C1b：北交所过滤开关（默认 False 保持平台全 A 行为；对齐本地口径时设 True）
_QS_EXCLUDE_BSE = {exclude_bse}


class _QSAsharesRefState:
    """原始 get_Ashares 引用（class 属性承载——白名单兼容）。"""
    orig = None


_QSAsharesRefState.orig = get_Ashares


def get_Ashares(date=None):
    """P-D13 包装：板块统计（QS_ASHARES_BREAKDOWN）+ exclude_bse 过滤。"""
    _codes = _QSAsharesRefState.orig(date)
    try:
        _bse = [c for c in _codes
                if str(c).split('.', 1)[0].startswith('920')
                or str(c).split('.', 1)[0] in _QS_BSE_LEGACY]
        if _QS_EXCLUDE_BSE and _bse:
            _codes = [c for c in _codes if c not in set(_bse)]
        log.info('QS_ASHARES_BREAKDOWN total=%d bse=%d non_bse=%d exclude_bse=%s'
                 % (len(_codes), len(_bse), len(_codes) - len(_bse),
                    _QS_EXCLUDE_BSE))
    except Exception:
        pass
    return _codes
'''


def _render_data_audit_ext(marker: str, exclude_bse: bool = False) -> str:
    """P-D13 C1a/C1b/C3a 模板渲染。"""
    return _QS_DATA_AUDIT_EXT.format(marker=marker,
                                     exclude_bse='True' if exclude_bse else 'False')


# ===== P-A2 PTrade 保真模式：eps 口径双端映射（2026-08-24，探针乙实证） =====
# 平台 eps 表监听（24 列）中与本地 eps 语义相关的字段 + 数值对照（PIT @2026-06-30）：
#   code    本地eps  平台basic_eps  平台eps  平台diluted_eps  本地diluted_eps
#   000001  0.67     0.67          0.75     0.67             0.67
#   600000  0.52     0.52          0.54     0.52             0.52
# → 本地 eps 语义 == 平台 basic_eps/diluted_eps（逐位一致）；平台默认 eps 是加权口径
#   （+12%/+3.8% 偏差源，P-D10 归因核对）。
# fidelity_eps_basis（产物侧固化常量，平台运行时零环境变量）决定 get_fundamentals
# 请求 eps 表时向平台请求的列，使平台产物向本地正确语义锚收敛：
#   'passthrough'（默认）：请求平台 eps 列（现状，容忍平台加权口径差异）；
#   'basic'：请求平台 basic_eps 列（本地 eps 语义）；
#   'diluted'：请求平台 diluted_eps 列（本地 diluted_eps 语义）。
# 平台返回的 basic_eps/diluted_eps 列经逆翻译回本地 'eps'/'diluted_eps' 名。
# v8.3 整合（2026-08-31）：常量 + 请求/返回翻译全部并入 _QS_FUNDAMENTALS_EXT（唯一
# wrapper、唯一 get_fundamentals 定义）——旧版 _QS_FIDELITY_EPS_EXT 独立 def 在后注入
# 同名覆盖 B6c/seeds/PIT 全部修复（平台复验 v8.0~v8.2 总根因）已删除；eps_basis 由
# 转换器经 _QS_FUNDAMENTALS_EXT.format(eps_basis=...) 烘焙进产物。

# 档 2 表达式内嵌的等价字面量（H2）：本地函数 → PTrade 语义等价字面量
_REWRITE_LITERALS: dict[str, str] = {
    "set_backtest": "None",
}
# B 轨收尾（2026-11-16·DRIFT-N7-r3 限定批准）：原 `"is_trade": "False"` 条目已删除。
# 该条目自 2026-11-11 A 项公有化后不可达——分派要求 name 在 DENY_REMOVE 内才进档 2 改写，
# 而 is_trade 已移入 PTRADE_REGISTERED_WARN（KEEP）。保留 set_backtest 改写不变。

# 行情字段名映射中枢在 _QS_HISTORY_WRAPPER 内（请求本地→PTrade / 返回 PTrade→本地）
# DENY_REMOVE 中允许档 2 改写的函数；其余 DENY_REMOVE 档 2 → BLOCK
_REMOVE_ALLOW_INLINE: frozenset[str] = frozenset(_REWRITE_LITERALS.keys())


def _source_uses_trade_date(source: str) -> bool:
    """门控：源策略是否显式使用本地合成伪列 trade_date（而非调用它在 PTrade 上会被拒）。

    判定 = 源码文本出现 trade_date 字面量（get_history 的 field 列表或
    _extract_history_field(..., 'trade_date') 提取调用）。用双/单引号两种字面量探测，
    覆盖策略源码两种写法；不使用则注入旧 wrapper（输出与改造前逐字节一致）。
    """
    return "'trade_date'" in source or '"trade_date"' in source


_MINUTE_FREQ_SET = ("'1m'", '"1m"', "'5m'", '"5m"', "'15m'", '"15m"',
                    "'30m'", '"30m"', "'60m'", '"60m"')


def _source_uses_minute_history(source: str) -> bool:
    """门控（v10）：源策略是否调用分钟频率行情（get_history/get_price unit/frequency）。

    判定 = AST 扫描 get_history*/get_price 调用的 unit/frequency 关键字字面量 ∈
    分钟集合；AST 失败时退化为分钟字面量文本探测。命中 → 注入 data 捕获行与
    分钟 bar 合成（known-limitation：平台回测分钟 include 双模式不可安全表达
    上一已完成 bar，v1.1 立项方案 §3.2）。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return any(f in source for f in _MINUTE_FREQ_SET)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in ("get_history", "get_history_batch", "get_price"):
            for kw in node.keywords:
                if kw.arg in ("unit", "frequency") and \
                        isinstance(kw.value, ast.Constant) and \
                        isinstance(kw.value.value, str) and \
                        ("'%s'" % kw.value.value) in _MINUTE_FREQ_SET:
                    return True
    return False


_ORDER_APIS = ("order_target_value", "order_target_percent", "order_value",
               "order_percent", "order")


def _source_uses_order_api(source: str) -> bool:
    """门控：源策略是否调用任一订单 API（是 → 注入拆单 wrapper）。

    判定 = AST 调用名匹配（import 语句除外），避免字符串字面量误伤。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        # 无法解析时退化文本探测（只在调用语境出现才命中）
        return any(("(%s" % name) in source for name in _ORDER_APIS)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in _ORDER_APIS:
                return True
            if isinstance(fn, ast.Attribute) and fn.attr in _ORDER_APIS:
                return True
    return False


_DATE_APIS = ("get_trade_days", "get_stock_info")


def _source_uses_date_api(source: str) -> bool:
    """门控：源策略调用 get_trade_days / get_stock_info → 注入 A3 归一化包装。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return any(("(%s" % name) in source for name in _DATE_APIS)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in _DATE_APIS:
                return True
            if isinstance(fn, ast.Attribute) and fn.attr in _DATE_APIS:
                return True
    return False


def _source_uses_filter_status(source: str) -> bool:
    """门控（P-D9）：源策略调用 filter_stock_by_status → 注入退市风险兜底包装。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return "filter_stock_by_status(" in source
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id == "filter_stock_by_status":
                return True
            if isinstance(fn, ast.Attribute) and fn.attr == "filter_stock_by_status":
                return True
    return False


_POSITION_APIS = ("get_positions", "get_position")


def _source_uses_position_api(source: str) -> bool:
    """门控（P-D11）：源策略调用 get_positions / get_position → 注入持仓视图归一。

    判定 = AST 调用名匹配（import/字符串字面量不触发），与 _source_uses_order_api
    同款；退化路径只在调用语境出现才命中。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return any(("(%s" % name) in source for name in _POSITION_APIS)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in _POSITION_APIS:
                return True
            if isinstance(fn, ast.Attribute) and fn.attr in _POSITION_APIS:
                return True
    return False


def _source_uses_ashares_api(source: str) -> bool:
    """门控（P-D13）：源策略调用 get_Ashares → 注入数据层审计（板块统计/过滤）。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return "get_Ashares(" in source
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id == "get_Ashares":
                return True
            if isinstance(fn, ast.Attribute) and fn.attr == "get_Ashares":
                return True
    return False


def _source_uses_fundamentals(source: str) -> bool:
    """门控（P-D10）：源策略调用 get_fundamentals / get_fundamentals_batch →
    注入契约对齐包装（list 单调用 + 列筛选 + 日期归一 + 形状自检 + B6 双查询分派 + 批量预取）。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ("get_fundamentals(" in source) or ("get_fundamentals_batch(" in source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if name in ("get_fundamentals", "get_fundamentals_batch"):
                return True
    return False


def _source_uses_industry_api(source: str) -> bool:
    """门控（B1）：源策略调用 get_industry → 注入平台替代包装（反向金融池双码 + fail-open）。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return "get_industry(" in source
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id == "get_industry":
                return True
            if isinstance(fn, ast.Attribute) and fn.attr == "get_industry":
                return True
    return False


# ---- 行业码提取：锚定「专用声明位」，替代全文件字符串扫描（ISS-004 修复，2026-09-19）
#
# 旧判据「ast.walk 遍历全文件全部字符串常量，凡纯 6 位数字即收」无法区分
# 「行业码」与「业务哨兵 / 无关代码表」，四策略直测实测三例误提取：
#   · 断板反包策略：`_QS_BSE_LEGACY`（n=248 北交所映射快照，**另一语义**）被整表收走；
#   · 连板梯队策略：业务哨兵 '999999' 被收走；
#   · F-Score：恰好正确（源码内只有那 4 个 6 位数字）——**属侥幸，非判据有效**。
# 新判据 = 两路锚定 + 三面排除，且**保守偏空**（宁空集告警，不误收）。
_INDUSTRY_VAR_NAMES = frozenset({
    "ic", "ind", "industry", "industry_code", "ind_code",
    "sw_industry", "sw_l1", "l1_code", "industry_codes",
})
_INDUSTRY_CONST_NAME_RE = re.compile(
    r"^(?:[A-Za-z_]*_)?(?:INDUSTRY_EXCLUDE|QS_INDUSTRY_CODES)[A-Za-z_]*$", re.I)
# 已知「非行业语义」的常量名（同形的 6 位数字集合，如北交所存量映射）
_NON_INDUSTRY_NAME_RE = re.compile(r"BSE|LEGACY_TO_920", re.I)
# 哨兵/魔法值（非行业码）
_INDUSTRY_SENTINELS = frozenset({"999999", "000000"})


def _is_industry_code_literal(value) -> bool:
    """6 位数字字面量，且非哨兵/魔法值（E2 排除）。"""
    return (isinstance(value, str)
            and len(value.strip()) == 6
            and value.strip().isdigit()
            and value.strip() not in _INDUSTRY_SENTINELS)


def _extract_industry_codes(source: str) -> tuple[str, ...]:
    """从策略源码提取行业码集 → 烘焙进 _QS_INDUSTRY_EXT 的 _QS_INDUSTRY_CODES。

    **锚定「专用声明位」**（替代旧的全文件字符串扫描）：

      路 A 结构位：``<行业语义变量> in (<字面量元组/集合>)``，左值名精确匹配
                  ``_INDUSTRY_VAR_NAMES``（如 ``ic in ('801780', ...)``）；
      路 B 命名常量：``Assign`` 目标名匹配 ``_INDUSTRY_CONST_NAME_RE``
                  （如 ``INDUSTRY_EXCLUDE`` / ``_QS_INDUSTRY_CODES``）。

    排除三面：

      E1 docstring / 注释 —— **不再遍历全量 Constant**，结构上天然排除（非补丁过滤）；
      E2 哨兵 / 魔法值 —— ``_INDUSTRY_SENTINELS``；
      E3 已知无关集合 —— 常量名黑名单 ``_NON_INDUSTRY_NAME_RE``（BSE 映射等）。

    判据**保守偏空**：宁可返回空集（仍触发转换器告警 + 下游 fail-open，RD-3），
    也不误收非行业码——误收会把无关集合烘焙进产物、在 PTrade 端逐个查行业（池灾难）。

    返回 tuple（模板内 ``[0]`` 下标与 ``','.join`` 保序依赖此形态）。空 → 空元组。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ()
    codes: list[str] = []

    def _take_literal(node) -> None:
        if isinstance(node, (ast.Tuple, ast.Set, ast.List)):
            for elt in node.elts:
                if isinstance(elt, ast.Constant) and _is_industry_code_literal(elt.value):
                    v = elt.value.strip()
                    if v not in codes:
                        codes.append(v)

    for node in ast.walk(tree):
        # 路 B：显式命名常量
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                name = tgt.id if isinstance(tgt, ast.Name) else ""
                if (name and _INDUSTRY_CONST_NAME_RE.match(name)
                        and not _NON_INDUSTRY_NAME_RE.search(name)):
                    _take_literal(node.value)
        # 路 A：``<行业语义变量> in (字面量元组)``
        elif isinstance(node, ast.Compare) and isinstance(node.left, ast.Name):
            if node.left.id.lower() in _INDUSTRY_VAR_NAMES:
                for op, comp in zip(node.ops, node.comparators):
                    if isinstance(op, ast.In):
                        _take_literal(comp)
    return tuple(codes)

# ============================================================================
# 工具
# ============================================================================

_LIFECYCLE = ("initialize", "before_trading_start", "handle_data", "after_trading_end")
_BLOCK_API_NO_FUNCTION = frozenset({"load_research_signals", "get_trades_file",
                                    "convert_position_from_csv", "SharedCostModel"})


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
# 转换器
# ============================================================================


class SourceConverter:
    def __init__(self, *, strategy_id: Optional[str] = None, inject_helpers: bool = True,
                 verbose: bool = True,
                 etf_pool_start_date: Optional[str] = None,
                 db_path: Optional[str] = None,
                 etf_type: str = "equity",
                 active_only: bool = True,
                 fidelity_eps_basis: str = "basic",
                 exclude_bse: bool = False,
                 engine_profile: Optional[str] = None):
        self.strategy_id = strategy_id
        self.inject_helpers = inject_helpers
        self.verbose = verbose
        # 2026-09-09 转换门禁：get_index_day_bar 生命周期/profile 判定输入
        # （缺失/非法 → 该 API 调用 BLOCK，禁止默认 daily-bar-v1）
        self._engine_profile = engine_profile
        # 2026-09-09 design_metadata 解析结果（convert_source 构造前注入；无 design=legacy 时 None）
        self.design_metadata_resolution: Optional[dict] = None
        # 2026-09-08 转换门禁：名称绑定收集（通用 else 排除集）+ 本地专用引用级拦截去重
        self._defined_names: set[str] = set()
        self._local_only_refs: list[ast.AST] = []
        self._ref_blocked_positions: set[tuple[int, int]] = set()
        # P-A2：产物侧 eps 口径保真映射（P-D13 D2 审计通过 2026-08-27：默认
        # basic——探针三实证 basic_eps == 本地 eps Δ=0.0000；passthrough 显式
        # 可指定向后兼容。D8：行为变化纳入合并基线重验）。
        self._fidelity_eps_basis = fidelity_eps_basis
        # P-D13 C1b：北交所过滤旗标（CLI --exclude-bse，默认 False=P-D9 语义权威）
        self._exclude_bse = exclude_bse
        # v10（data[code] 分钟 bar 捕获与合成）：分钟策略检测命中 → 注入捕获行
        self._minute_synth_injected = False
        # 2026-09-03 平台吸收（ptrade-platform-absorptions-design.md）：
        # exclude_bse 源语义解析（多调用点并集；None=不可静态解析 → 回退 CLI）
        self._asharess_exclude_bse_resolved: Optional[bool] = None
        self._asharess_exclude_bse_source_seen = False
        # R1 整节点重建（date+exclude_bse 组合）已处理的调用点 id——date 规则跳过防范围重叠
        self._rewritten_call_ids: set[int] = set()
        self.actions: list[ConversionAction] = []
        self.warnings: list[str] = []
        self.errors: list[str] = []
        self._set_backtest_body: Optional[str] = None  # T5: set_backtest 函数体（供调用点内联）
        # 07 规格：ETF 动态池 FREEZE 固化
        self._etf_pool_start_date = etf_pool_start_date
        self._db_path = db_path
        self._etf_type = etf_type
        self._active_only = active_only
        self._freeze_calls: list[ast.Call] = []
        self._etf_pool_block: Optional[str] = None
        self._etf_pool_meta: dict[str, Any] = {}
        self._etf_frozen = False
        self.coverage: dict[str, Any] = {
            "api_calls_seen": 0, "denylist_hits": 0, "normalized_params": 0,
            "injected_helpers": [], "fq_warn_kept": [], "aliases_seen": {},
            "mytt_used": [], "ashare_used": [], "inject_libs": [],
        }
        self._replacements: list[tuple[int, int, int, int, str]] = []
        self._fq_injected_nodes: set[int] = set()  # P3-1：fq 被注入/归一化的 node id
        self._mytt_needed: set[str] = set()
        self._ashare_needed: set[str] = set()
        self._need_shim: set[str] = set()
        self._need_helpers = False
        self._sklearn_used = False

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------
    def convert(self, source_code: str, source_path: Optional[str] = None) -> SourceImportResult:
        # N1：BOM 已在调用侧用 utf-8-sig 处理；此处兜底
        if source_code.startswith("\ufeff"):
            source_code = source_code.lstrip("\ufeff")
            self.warnings.append("源文件含 BOM（已剥离，读取应使用 utf-8-sig）")

        try:
            tree = ast.parse(source_code)
        except SyntaxError as e:
            self.errors.append(f"SyntaxError: {e}")
            return self._result(source_code)

        self._tree = tree
        self._src = source_code
        self._lines = source_code.splitlines(keepends=True)
        self._aliases = _analyze_aliases(tree)
        self.coverage["aliases_seen"] = {
            k: v for k, v in self._aliases.items() if v not in ("numpy", "pandas")
        }

        # 1) 生命周期扫描 + set_backtest FunctionDef 删除（H2）
        self._handle_lifecycle(tree)

        # 2) sklearn 检测（N2：WARN + PTRADE_RUNTIME_UNVERIFIED，不 BLOCK）
        self._check_third_party(tree)

        # 2b) 名称绑定收集（2026-09-08 转换门禁）：defined_names 供通用 else 排除集；
        #     local_only_refs 供本地专用 API 引用级拦截（终审补强 1/2）。
        self._defined_names = _collect_defined_names(tree)
        self._local_only_refs = _collect_local_only_refs(tree, self._aliases)

        # 3) AST 全量扫描（别名归一化后匹配）
        self._scan_calls(tree)

        # 3a0) 本地专用 API 引用级拦截（终审补强 2）：调用之外的别名赋值/传参形态
        #      （f = get_index_day_bar / df.apply(get_index_day_bar)）逐一 BLOCK。
        for ref in self._local_only_refs:
            self._block_call_ref(ref)

        # 3a) 代码后缀规范化（聚宽风格 XSHG/XSHE → PTrade SS/SZ，AST 字符串常量级）
        self._normalize_code_suffixes(tree)

        # 3a2) PTrade 契约合规改写（get_Ashares 日期 / get_history 签名 B /
        #       set_benchmark 后缀 / get_stock_status 关键字）
        self._normalize_ptrade_contract_calls(tree)

        # 3b) ETF FREEZE 档（07 规格 §2）：get_etf_list_local → 静态池固化
        self._freeze_etf_pool()

        # 4) 应用文本改写（从后往前）
        converted = _apply_replacements(source_code, self._replacements)

        # v10 门控检测（data[code] 分钟 bar 捕获与合成）：分钟策略 → 注入捕获行
        self._minute_synth_injected = _source_uses_minute_history(source_code)

        # 5) 注入（helper / shim / MyTT / A股规则）
        if self.inject_helpers:
            converted = self._inject_all(converted)

        # 6) 头部
        converted = self._build_header(source_path) + converted
        converted = self._py35_downgrade(converted)  # 6.5) Python 3.5 语法降级（Item172 C3-FOLLOWUP）
        # 7) 转换后语法自检
        try:
            ast.parse(converted)
        except SyntaxError as e:
            self.errors.append(f"转换产物 SyntaxError（转换器 bug）: {e}")

        return self._result(converted)

    def _result(self, code: str) -> SourceImportResult:
        self.coverage["denylist_hits"] = sum(
            1 for a in self.actions if a.action_type in ("REMOVE", "REWRITE", "SHIM", "BLOCK")
        )
        return SourceImportResult(
            converted_code=code,
            actions=self.actions,
            warnings=self.warnings,
            errors=self.errors,
            coverage=self.coverage,
            design_metadata_resolution=getattr(self, "design_metadata_resolution", None),
        )

    def _find_parent(self, node: ast.AST) -> Optional[ast.AST]:
        """在语法树中查找 node 的父节点。"""
        for n in ast.walk(self._tree):
            for child in ast.iter_child_nodes(n):
                if child is node:
                    return n
        return None

    # ------------------------------------------------------------------
    # 生命周期 + set_backtest
    # ------------------------------------------------------------------
    def _handle_lifecycle(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = node.name
                if name == "set_backtest":
                    sl, el = node.lineno, node.end_lineno
                    # T5 修复：set_backtest 函数体可能含真实配置调用（set_limit_mode/
                    # set_commission/set_slippage 等）。模块级提升时机过早（引擎未 attach
                    # 时 set_commission 被忽略，实测默认 0.00035 未改为 0.00015）。
                    # 正确做法：函数体存入 self._set_backtest_body，由调用点内联
                    # （保持原 initialize 执行时机）；函数定义删除。
                    body_src = ""
                    for stmt in node.body:
                        seg = ast.get_source_segment(self._src, stmt) or ""
                        if seg:
                            body_src += "\n" + seg
                    stripped_body = body_src.strip()
                    if stripped_body and stripped_body != "pass":
                        lines = stripped_body.splitlines()
                        indent = len(lines[0]) - len(lines[0].lstrip())
                        self._set_backtest_body = "\n".join(
                            (ln[indent:] if len(ln) >= indent else ln.lstrip())
                            for ln in lines)
                        self.actions.append(ConversionAction(
                            action_type="REWRITE", rule_id="DENY-SET_BACKTEST-LIFT",
                            api_name="set_backtest", line=sl, severity="WARN",
                            old_text=f"def set_backtest() 定义（行 {sl}-{el}）",
                            new_text=self._set_backtest_body[:80],
                            message="set_backtest 定义已删除，函数体配置调用将由调用点内联"
                                    "（保留 set_limit_mode/set_commission 语义与执行时机）"))
                    self._replacements.append(
                        (sl, 0, el, len(self._lines[el - 1].rstrip("\r\n")), ""))
                    if stripped_body and stripped_body != "pass":
                        self.actions.append(ConversionAction(
                            action_type="REMOVE", rule_id="DENY-SET_BACKTEST",
                            api_name="set_backtest", line=sl, severity="INFO",
                            old_text=f"def set_backtest() 定义（行 {sl}-{el}）",
                            message="本地自创 API 定义已删除（真实 PTrade 无此函数）"))
                    elif stripped_body == "pass":
                        self.actions.append(ConversionAction(
                            action_type="REMOVE", rule_id="DENY-SET_BACKTEST",
                            api_name="set_backtest", line=sl, severity="INFO",
                            old_text=f"def set_backtest() 定义（行 {sl}-{el}）",
                            message="本地自创 API 定义已整体删除（空函数体，真实 PTrade 无此函数）"))
                elif name not in _LIFECYCLE:
                    # 策略自定义函数：保留（函数体内部调用在 _scan_calls 处理）
                    pass

    def _line_start_abs(self, line: int) -> int:
        pos = 0
        for i in range(line - 1):
            pos += len(self._lines[i])
        return pos

    def _line_end_abs(self, line: int) -> int:
        return self._line_start_abs(line) + len(self._lines[line - 1].rstrip("\r\n"))

    # ------------------------------------------------------------------
    # sklearn / 第三方
    # ------------------------------------------------------------------
    def _check_third_party(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and "sklearn" in node.module:
                self._sklearn_used = True
                self.warnings.append(
                    "检测到 sklearn 依赖（行 %d）：PTrade 平台可用性未验证，"
                    "记 PTRADE_RUNTIME_UNVERIFIED，不 BLOCK" % node.lineno)

    # ------------------------------------------------------------------
    # AST 调用扫描（核心）
    # ------------------------------------------------------------------
    def _scan_calls(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            raw = ""
            f = node.func
            if isinstance(f, ast.Name):
                raw = f.id
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                raw = f.attr  # 形如 obj.func() —— 仅按属性名匹配（g.foo 等）
            if not raw:
                continue
            name = self._aliases.get(raw, raw)  # H3：别名归一化
            if name in ("numpy", "pandas"):
                continue
            self.coverage["api_calls_seen"] += 1

            if name in _BLOCK_API_NO_FUNCTION:
                self._block_call(node, name)
            elif name == "get_etf_list_local":
                # 07 规格：FREEZE 档（非 REMOVE）——收集调用点，由 _freeze_etf_pool 处理
                self._freeze_calls.append(node)
            elif name in DENY_REMOVE:
                self._remove_call(node, name)
            elif name in DENY_SHIM:
                # 2026-09-09 机器门禁：get_index_day_bar 生命周期/profile 判定
                # （engine_profile 五层贯通 + 调用图可达性；判定矩阵见
                #   docs/index-bar-rewrite-rule-design.md §4.3）。其余 DENY_SHIM API 不受影响。
                if name == "get_index_day_bar":
                    verdict = self._gate_get_index_day_bar(node)
                    if verdict is not None:
                        # 返回非 None = BLOCK（含原因）
                        self._block_call(node, name, reason=verdict)
                        continue
                    self._need_shim.add(name)
                    self.actions.append(ConversionAction(
                        action_type="SHIM", rule_id="DENY-SHIM", api_name=name,
                        line=_line_of(node), severity="WARN",
                        message="get_index_day_bar() 将注入同名 shim（平台 get_history 重写实现；"
                                "daily-bar-v1 收盘路径门禁通过）"))
                    continue
                self._need_shim.add(name)
                self.actions.append(ConversionAction(
                    action_type="SHIM", rule_id="DENY-SHIM", api_name=name,
                    line=_line_of(node), severity="WARN",
                    message=f"{name}() 为本地批量 API，将注入同名 shim（循环单调用）"))
            elif name in MYTT_FUNCTIONS:
                self._mytt_needed.add(name)
                self.coverage["mytt_used"].append(name)
            elif name in ASHARE_RULES_FUNCTIONS:
                self._ashare_needed.add(name)
                self.coverage["ashare_used"].append(name)
            elif name in PTRADE_REGISTERED_WARN:
                # KEEP-WARN：保留调用；参数级归一化/删除单独处理
                self._normalize_call(node, name)
            elif name in ("get_history", "get_price"):
                # get_history 的 fq 归一化与签名 A→B 改写由 _normalize_ptrade_contract_calls
                # 统一处理（同一调用内避免替换区域重叠）；get_price 仍走参数删除
                if name == "get_price":
                    self._normalize_call(node, name)
            elif name in LOCAL_ONLY_PASSTHROUGH_BLOCK:
                # 本地专用 API（人工 curated，无误杀风险）：裸 Name 与 Attribute 双形式均精确拦截。
                # 经 _block_call_ref 统一通道（按 (lineno,col_offset) 跨 pass 去重——
                # 直接调用在 _scan_calls 与 3a0 引用级 pass 各出现一次，去重防重复 BLOCK）。
                self._block_call_ref(node.func if isinstance(node.func, ast.Name)
                                     else node.func)
            elif isinstance(node.func, ast.Name) and name not in _else_block_excluded(
                    self._defined_names):
                # 通用 fail-closed：裸 Name 且非 builtins/源码定义/import/赋值绑定/形参 → BLOCK
                # （Attribute 形式 obj.method 不进此分支，维持现状——平台 NameError 仅存在于未定义裸名）
                self._block_call(
                    node, name,
                    reason="未登记的平台 API 或本地专用 API（转换门禁 fail-closed；"
                           "本地专用需平台探针+重写映射，D4 序列）")

    # ------------------------------------------------------------------
    # DENY_REMOVE 分档（H2）
    # ------------------------------------------------------------------
    def _remove_call(self, node: ast.Call, name: str) -> None:
        line = _line_of(node)
        # T5 修复：set_backtest 调用点内联函数体（配置调用保留原执行时机）。
        # 原语义：initialize 内 `if not is_trade(): set_backtest()` 恒执行 → 配置生效。
        if name == "set_backtest" and self._set_backtest_body:
            replacement = ""
            if _is_bare_expr_stmt(node, self._tree):
                # 档 1：裸语句 → 内联配置（保持调用点缩进）
                raw = self._lines[line - 1]
                indent = raw[: len(raw) - len(raw.lstrip())]
                inlined = "\n".join(indent + ln for ln in self._set_backtest_body.splitlines())
                replacement = inlined + "\n"
                self.actions.append(ConversionAction(
                    action_type="REWRITE", rule_id="DENY-SET_BACKTEST-INLINE",
                    api_name="set_backtest", line=line, severity="WARN",
                    old_text=f"{name}(...) 调用",
                    new_text=inlined[:80],
                    message="set_backtest() 调用已内联为配置调用"
                            "（set_limit_mode/set_commission 保留原执行时机）"))
            else:
                # 档 2：内嵌表达式 → None（配置调用丢弃，记 WARN）
                self._replacements.append((
                    node.lineno, node.col_offset, node.end_lineno, node.end_col_offset,
                    "None"))
                self.actions.append(ConversionAction(
                    action_type="REWRITE", rule_id="DENY-SET_BACKTEST-INLINE",
                    api_name="set_backtest", line=line, severity="WARN",
                    old_text=f"{name}(...)",
                    new_text="None",
                    message="set_backtest() 内嵌于表达式，改写为 None；"
                            "其函数体内的配置调用未保留（请人工核对）"))
            self._replacements.append(
                (line, 0, line, len(self._lines[line - 1].rstrip("\r\n")), replacement))
            return
        if _is_bare_expr_stmt(node, self._tree):
            # 档 1：裸表达式语句 → 删整行（含缩进）；若父复合语句体仅此一条，
            # 替换为 pass 保缩进（防 "if x:\n  set_backtest()" 删除后空块语法错误）
            replacement = ""
            parent = self._find_parent(node)
            if isinstance(parent, ast.Expr):
                gp = self._find_parent(parent)
                body = getattr(gp, "body", None)
                if isinstance(body, list) and len(body) == 1 and body[0] is parent:
                    raw = self._lines[line - 1]
                    indent = raw[: len(raw) - len(raw.lstrip())]
                    replacement = indent + "pass\n"
            self._replacements.append((line, 0, line, len(self._lines[line - 1].rstrip("\r\n")),
                                       replacement))
            self.actions.append(ConversionAction(
                action_type="REMOVE", rule_id=f"DENY-{name.upper()}", api_name=name,
                line=line, severity="INFO",
                old_text=f"{name}(...) 裸语句",
                message=f"{name}() 为本地扩展 API，整行已删除"
                        + ("（父块置 pass）" if replacement else "")))
        elif name in _REMOVE_ALLOW_INLINE:
            # 档 2：表达式内嵌 → 等价字面量
            literal = _REWRITE_LITERALS[name]
            self._replacements.append((
                node.lineno, node.col_offset, node.end_lineno, node.end_col_offset, literal))
            self.actions.append(ConversionAction(
                action_type="REWRITE", rule_id=f"DENY-{name.upper()}-INLINE", api_name=name,
                line=line, severity="WARN",
                old_text=f"{name}(...)",
                new_text=literal,
                message=f"{name}() 内嵌于表达式，改写为等价字面量 {literal}"))
        else:
            # 档 3：无法确定等价语义 → BLOCK
            self._block_call(node, name)

    def _block_call(self, node: ast.Call, name: str, reason: str = "") -> None:
        """BLOCK 转换。reason 非空时消息追加原因与指引；默认空 = 既有行为逐字不变。"""
        line = _line_of(node)
        base_msg = f"{name}() 无 PTrade 自动替代，转换失败（交人工）"
        if reason:
            base_msg = f"{name}() 无法自动转换：{reason}；需人工改用 PTrade 等价数据源或按 D4 序列登记平台探针+重写映射"
        self.errors.append(f"BLOCK: {base_msg}（行 {line}）")
        self.actions.append(ConversionAction(
            action_type="BLOCK", rule_id=f"BLOCK-{name.upper()}", api_name=name,
            line=line, severity="BLOCK",
            old_text=f"{name}(...)",
            message=base_msg))

    # ------------------------------------------------------------------
    # 参数归一化（G1：只按 grade 执行）
    # ------------------------------------------------------------------
    def _block_call_ref(self, ref: ast.AST) -> None:
        """本地专用 API 引用级 BLOCK（终审补强 2）：别名赋值/传参等非 Call func 引用形态。

        Call func 位置的引用已由 _scan_calls 的 LOCAL_ONLY 分支拦截；此处按 (lineno, col_offset)
        去重，避免同一直接调用被重复 BLOCK（幂等）。
        """
        key = (getattr(ref, "lineno", 0), getattr(ref, "col_offset", 0))
        blocked = getattr(self, "_ref_blocked_positions", set())
        if key in blocked:
            return
        blocked.add(key)
        self._ref_blocked_positions = blocked
        # 兼容 Name（.id）与 Attribute（.attr）两种节点
        name = getattr(ref, "id", "") or getattr(ref, "attr", "")
        line = _line_of(ref)
        base_msg = (f"{name}() 无法自动转换：QuantStudio 本地专用 API（PTrade 平台不存在；"
                    "探针未过前禁止转换，D4 序列）；含间接引用（别名赋值/传参）")
        self.errors.append(f"BLOCK: {base_msg}（行 {line}）")
        self.actions.append(ConversionAction(
            action_type="BLOCK", rule_id=f"BLOCK-{name.upper()}", api_name=name,
            line=line, severity="BLOCK",
            old_text=f"{name}(...)", message=base_msg))

    # ------------------------------------------------------------------
    # get_index_day_bar 机器门禁（2026-09-09，docs/index-bar-rewrite-rule-design.md §4）
    # engine_profile 五层贯通 + 调用图可达性 + run_daily 时刻解析。
    # 判定矩阵：§4.3 表。返回 None=放行 SHIM；返回 str=BLOCK 原因。
    # ------------------------------------------------------------------
    _IDX_GATE_LIFECYCLE_ENTRIES = ("initialize", "before_trading_start",
                                   "handle_data", "after_trading_end")

    def _build_call_graph(self, tree: ast.AST) -> tuple[dict, dict, list]:
        """构建调用图：函数名→内部调用的函数名集合；生命周期入口；run_daily 注册。

        返回 (call_edges, lifecycle_entries, run_daily_regs)：
        - call_edges: {caller_name: set(callee_name)}（Name 调用 + self.method 调用）
        - lifecycle_entries: {"initialize"/"before_trading_start"/"handle_data"/"after_trading_end": node}
        - run_daily_regs: [{"func": 回调名, "time": "HH:MM" 或 None}]
        """
        call_edges: dict = {}
        lifecycle_entries: dict = {}
        run_daily_regs: list = []
        func_nodes: dict = {}

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_nodes[node.name] = node
                if node.name in self._IDX_GATE_LIFECYCLE_ENTRIES:
                    lifecycle_entries[node.name] = node
            elif isinstance(node, ast.ClassDef):
                func_nodes[node.name] = node

        def _calls_of(fn_node):
            called = set()
            for sub in ast.walk(fn_node):
                if isinstance(sub, ast.Call):
                    f = sub.func
                    if isinstance(f, ast.Name):
                        called.add(f.id)
                    elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                        called.add(f.attr)   # self.helper() → helper
            return called

        for fname, fnode in func_nodes.items():
            called = _calls_of(fnode)
            # run_daily 注册解析（time 字面量）
            for sub in ast.walk(fnode):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) \
                        and sub.func.id == "run_daily":
                    cb_name = None
                    tval = None
                    for a in sub.args:
                        if isinstance(a, ast.Name):
                            cb_name = a.id
                    for kw in sub.keywords:
                        if kw.arg == "time" and isinstance(kw.value, ast.Constant):
                            try:
                                # 稳态字符串归一（'9:31'/'09:31:00' → 'HH:MM'），
                                # 不经 pd.Timestamp（防环境差异静默吞异常）
                                parts = str(kw.value.value).strip().split(":")
                                hh = int(parts[0])
                                mm = int(parts[1]) if len(parts) > 1 else 0
                                tval = "%02d:%02d" % (hh, mm)
                            except Exception:
                                tval = None
                    if cb_name is not None:
                        run_daily_regs.append({"func": cb_name, "time": tval,
                                               "registered_in": fname})
                        # 注意：回调是独立入口（由 run_daily 时刻决定生命周期分类），
                        # 不作为注册函数的调用边——否则 initialize 内注册盘前回调
                        # 会被误判为 initialize 可达（f6 测试实证）。
            call_edges[fname] = called
        return call_edges, lifecycle_entries, run_daily_regs

    def _gate_get_index_day_bar(self, node: ast.Call) -> Optional[str]:
        """get_index_day_bar 生命周期/profile 门禁。返回 None=SHIM 放行；str=BLOCK 原因。

        判定矩阵（docs/index-bar-rewrite-rule-design.md §4.3）：
        profile 缺失/非法/minute/proxy → BLOCK；
        daily-bar-v1 下：盘前类（initialize/before_trading_start/盘前 run_daily）可达 → BLOCK；
        双路径可达 → BLOCK；仅 handle_data/收盘 run_daily（time>=14:55）可达 → SHIM。
        """
        profile = getattr(self, "_engine_profile", None)
        if profile == "minute-bar-v1":
            return "minute-bar-v1 下当日日线 bar 未完成（include 语义不含 T），平台重写不适用"
        if profile == "daily-open-close-proxy-v1":
            return "daily-open-close-proxy-v1 未探针（仅 daily-bar-v1 收盘路径解锁）"
        if profile != "daily-bar-v1":
            return (f"engine_profile={profile!r} 无法判定或未解锁"
                    "（get_index_day_bar 重写 shim 仅适用日线收盘路径；"
                    "转换需显式传入 engine_profile='daily-bar-v1'）")

        call_edges, lifecycle_entries, run_daily_regs = self._build_call_graph(self._tree)

        # 反向可达：从 get_index_day_bar 调用点所在函数向上？→ 正向：从入口 BFS，
        # 判定哪些入口可达该 API。
        # 找到本调用点所在函数（node.lineno 落入的 FunctionDef 区间）→ 从该函数名起。
        caller_fn = self._find_enclosing_function(node)
        if caller_fn is None:
            return "get_index_day_bar 调用位于函数外（模块级），无法判定生命周期 → BLOCK"

        # 正向 BFS：入口 → 可达函数集合
        def reachable_from(entry: str) -> set:
            seen = set()
            stack = [entry]
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                for callee in call_edges.get(cur, set()):
                    if callee not in seen:
                        stack.append(callee)
            return seen

        premarket_reachable = ("get_index_day_bar" in reachable_from("initialize")
                               or "get_index_day_bar" in reachable_from("before_trading_start"))
        intraday_reachable = ("get_index_day_bar" in reachable_from("handle_data"))
        close_rd_reachable = False
        rd_pre = False
        for reg in run_daily_regs:
            if "get_index_day_bar" not in reachable_from(reg["func"]):
                continue
            t = reg.get("time")
            if t is None:
                rd_pre = True   # 时刻无法解析 → BLOCK
            elif t >= "14:55":
                close_rd_reachable = True
            else:
                rd_pre = True   # 盘前时刻 → BLOCK

        if premarket_reachable or rd_pre:
            return "盘前/初始化路径可达（before_trading_start/initialize/盘前 run_daily）——当日日线 bar 未完成，禁止读取"
        if intraday_reachable or close_rd_reachable:
            return None   # 收盘路径 SHIM 放行
        if rd_pre and not intraday_reachable:
            return "仅盘前 run_daily 可达，禁止读取"
        # 双可达在上方已拦（premarket_reachable 覆盖盘前侧）；handle_data 与收盘 run_daily
        # 同为收盘类，共存不阻断。
        return "get_index_day_bar 不可从任何已登记生命周期入口到达（死代码或调用图盲区）→ BLOCK"

    def _find_enclosing_function(self, node: ast.AST) -> Optional[str]:
        """返回包含 node（按行号区间）的最内层 FunctionDef 名；找不到返回 None。"""
        line = getattr(node, "lineno", 0)
        best = None
        for sub in ast.walk(self._tree):
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = sub.lineno
                end = getattr(sub, "end_lineno", start)
                if start <= line <= end:
                    if best is None or sub.lineno >= best[1]:
                        best = (sub.name, sub.lineno)
        return best[0] if best else None

    def _normalize_call(self, node: ast.Call, name: str) -> None:
        for kw in node.keywords:
            if kw.arg is None:
                continue
            param = kw.arg
            # 1) 参数删除表（get_price 的 panel/fill_paused/skip_paused）
            if name == "get_price" and param in GET_PRICE_DROP_PARAMS:
                self._replacements.append((
                    kw.lineno, kw.col_offset, kw.end_lineno, kw.end_col_offset, ""))
                self.actions.append(ConversionAction(
                    action_type="NORMALIZE", rule_id="NORM-GETPRICE-PARAM",
                    api_name=name, line=_line_of(node), severity="INFO",
                    old_text=f"{param}=...",
                    message=f"get_price 不支持的参数 {param} 已删除（本地与 PTrade 均不消费）"))
                self.coverage["normalized_params"] += 1
                continue
            # 2) NORMALIZE_RULES（fq 等）
            for api, p, old_v, new_v, rule_id, grade in NORMALIZE_RULES:
                if api != name or p != param:
                    continue
                val = kw.value
                if isinstance(val, ast.Constant) and str(val.value).lower() == str(old_v).lower():
                    if grade == "NORMALIZE":
                        self._replacements.append((
                            val.lineno, val.col_offset, val.end_lineno, val.end_col_offset,
                            repr(new_v)))
                        self.actions.append(ConversionAction(
                            action_type="NORMALIZE", rule_id=rule_id, api_name=name,
                            line=_line_of(node), severity="INFO",
                            old_text=f"{param}={old_v}", new_text=f"{param}={new_v}",
                            message=f"G1 证据（provider 同分支）：{old_v}≡{new_v}，已归一化"))
                        self.coverage["normalized_params"] += 1
                    else:  # WARN_KEEP
                        self.coverage["fq_warn_kept"].append(f"{name}:{old_v}")
                        self.actions.append(ConversionAction(
                            action_type="KEEP_COMMENT", rule_id=rule_id, api_name=name,
                            line=_line_of(node), severity="WARN",
                            old_text=f"{param}={old_v}",
                            message=f"{param}={old_v} 保留原值：本地 {old_v} 与 {new_v} 语义不等价"
                                    f"（G1），该策略不进入 1:1 复刻清单"))
                    break

    # ------------------------------------------------------------------
    # PTrade 契约合规改写（2026-08-12，fall_reversal 平台零交易根因 4 处）
    # ------------------------------------------------------------------
    # 契约证据（skills/quantstudio-strategy-compiler/references/ptrade-api-signatures.json）：
    # - get_Ashares: notes "date uses YYYYmmdd when supplied"（示例 get_Ashares('20260724')）
    # - get_history: count-first（示例 get_history(60, frequency='1d', field=['close'],
    #   security_list='600000.SS', fq='pre', include=False, is_dict=True)）
    # - set_benchmark: 带后缀（示例 set_benchmark('000300.SS')）
    # - get_stock_status: 关键字 stocks/query_type/query_date（示例 query_type='ST',
    #   query_date='20260724'）
    # 本地等价性（改写产物在本地引擎语义不变）：
    # - get_history 双签名：本地首参 int → count-first（PR4 接受 frequency/field/security_list）
    # - set_benchmark：本地 bare_code 剥离后缀
    # - get_Ashares：本地 _end_ms → pd.Timestamp('YYYYmmdd') 可解析
    # - get_stock_status：本地签名 (stocks, query_type='ST', query_date=None) 关键字兼容
    # 幂等：count-first 形态（首参 int 常量或 count/frequency/security_list 关键字）跳过。
    # fq 归一化（NORMALIZE 档）并入签名改写（同一调用内避免替换区域重叠）。

    def _normalize_ptrade_contract_calls(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if not isinstance(f, ast.Name):
                continue
            name = self._aliases.get(f.id, f.id)
            # P3-1：对 get_history/get_price 注入 fq='pre'（必须在签名改写之前）
            # PTrade 默认 fq=不复权（实证 2026-08-14），不注入会导致两端信号不一致
            if name in ("get_history", "get_price"):
                self._inject_fq_pre(node)
                # get_price 不走 _rewrite_history_signature，需在此创建 replacement
                if name == "get_price" and id(node) in self._fq_injected_nodes:
                    new_text = ast.unparse(node)
                    self._replacements.append(
                        (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset, new_text))
            if name == "get_Ashares":
                self._rewrite_asharess_date(node)
                self._rewrite_asharess_exclude_bse(node)
            elif name == "get_history":
                self._rewrite_history_signature(node)
            elif name == "set_benchmark":
                self._rewrite_benchmark_suffix(node)
            elif name == "get_stock_status":
                self._rewrite_stock_status_keywords(node)
            elif name == "get_index_stocks":
                self._rewrite_index_stocks_date(node)
            elif name == "set_commission":
                self._rewrite_commission_value_domain(node)
        # 独立 pass：X['col'].values 是 Attribute 模式（非 Call），单独遍历
        self._rewrite_values_access(tree)

    # ---- P3-1：fq='pre' 注入（确保 PTrade 端信号前复权一致）----
    def _inject_fq_pre(self, node: ast.Call) -> None:
        """对没有 fq 参数的 get_history/get_price 注入 fq='pre'。

        PTrade 平台 get_history 默认 fq=不复权（实证 2026-08-14），
        本地引擎默认 fq='pre'（前复权）。不注入会导致两端信号不一致。
        - 无 fq 参数 → 注入 fq='pre'
        - fq='none' → 归一化为 fq=None（PTrade fq='none' 返回空数据）
        - fq='pre' / fq=None → 不变
        """
        modified = False
        has_fq = False
        for kw in node.keywords:
            if kw.arg == "fq":
                has_fq = True
                if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str) \
                        and kw.value.value.lower() == "none":
                    kw.value = ast.Constant(value=None)
                    self.actions.append(ConversionAction(
                        action_type="NORMALIZE", rule_id="NORM-FQ-NONE",
                        api_name="get_history", line=_line_of(node), severity="WARN",
                        old_text="fq='none'", new_text="fq=None",
                        message="fq='none' PTrade 不支持（返回空），归一化为 fq=None"))
                    self.coverage["normalized_params"] += 1
                    modified = True
                break
        if not has_fq:
            node.keywords.append(ast.keyword(arg="fq", value=ast.Constant(value="pre")))
            self.actions.append(ConversionAction(
                action_type="INJECT", rule_id="INJECT-FQ-PRE",
                api_name="get_history", line=_line_of(node), severity="INFO",
                old_text="(no fq)", new_text="fq='pre'",
                message="P3-1: PTrade 默认 fq=不复权，注入 fq='pre' 确保信号前复权一致"))
            self.coverage["normalized_params"] += 1
            modified = True
        if modified:
            self._fq_injected_nodes.add(id(node))

    # ---- 修复 1：get_Ashares(date) 日期格式 YYYY-MM-DD → YYYYmmdd ----
    def _rewrite_asharess_date(self, node: ast.Call) -> None:
        if id(node) in self._rewritten_call_ids:
            return  # R1 已整节点重建（date+exclude_bse 组合），防范围重叠损坏
        arg = self._asharess_call_arg(node)
        if arg is None:
            return  # get_Ashares() 无参：平台默认当天
        new_value, changed = self._asharess_date_normalized_value(arg)
        if not changed:
            return
        new_text = ast.unparse(new_value)
        self._replacements.append(
            (arg.lineno, arg.col_offset, arg.end_lineno, arg.end_col_offset, new_text))
        self.actions.append(ConversionAction(
            action_type="NORMALIZE", rule_id="NORM-ASHARES-DATE",
            api_name="get_Ashares", line=_line_of(node), severity="WARN",
            old_text=ast.unparse(arg), new_text=new_text,
            message="get_Ashares date 改为 YYYYmmdd（PTrade 契约；本地 pd.Timestamp 兼容解析）"))
        self.coverage["normalized_params"] += 1

    def _rewrite_index_stocks_date(self, node: ast.Call) -> None:
        """get_index_stocks date 参数归一 YYYY-MM-DD/date 对象 → YYYYmmdd（PTrade 契约）。

        2026-09-09 平台实跑修复（恐慌抄底 07-17 选股空仓归因）：策略
        get_index_stocks('000905.SS', date=prev) 中 prev=context.previous_date 为
        datetime.date 对象，平台要求 YYYYmmdd → KeyError/异常 → except 吞掉 → L1=0。
        复用 _asharess_date_normalized_value 模式（str → replace('-','')；date/datetime/动态
        → strftime('%Y%m%d') 三元包装；已归一/已包装 → 幂等跳过）。
        """
        if id(node) in self._rewritten_call_ids:
            return
        arg = None
        if node.args and len(node.args) >= 2:
            arg = node.args[1]  # 位置形态 get_index_stocks(code, date)
        else:
            for kw in node.keywords:
                if kw.arg == "date":
                    arg = kw.value
                    break
        if arg is None:
            return  # 无 date：平台回测注入当前日期（契约注释）
        new_value, changed = self._asharess_date_normalized_value(arg)
        if not changed:
            return
        new_text = ast.unparse(new_value)
        if node.args and len(node.args) >= 2:
            self._replacements.append(
                (node.args[1].lineno, node.args[1].col_offset,
                 node.args[1].end_lineno, node.args[1].end_col_offset, new_text))
        else:
            for kw in node.keywords:
                if kw.arg == "date":
                    self._replacements.append(
                        (kw.value.lineno, kw.value.col_offset,
                         kw.value.end_lineno, kw.value.end_col_offset, new_text))
                    break
        self.actions.append(ConversionAction(
            action_type="NORMALIZE", rule_id="NORM-INDEX_STOCKS-DATE",
            api_name="get_index_stocks", line=_line_of(node), severity="WARN",
            old_text=ast.unparse(arg), new_text=new_text,
            message="get_index_stocks date 改为 YYYYmmdd（PTrade 契约；date 对象/YYYY-MM-DD 兼容）"))
        self.coverage["normalized_params"] += 1

    def _asharess_call_arg(self, node: ast.Call):
        """get_Ashares 的 date 参数节点（位置 0 或关键字 date），无 → None。"""
        if node.args:
            return node.args[0]
        for kw in node.keywords:
            if kw.arg == "date":
                return kw.value
        return None

    def _asharess_date_normalized_value(self, arg):
        """返回 (归一后的值节点 or None, 是否变化)。与旧 date 规则行为逐位等价：
        常量"YYYY-MM-DD"→剥离"-"；strftime('%Y-%m-%d')→'%Y%m%d'；IfExp 已包装/strftime
        无"-"→不变（幂等）；其余动态表达式→包装 replace/strftime 三元。"""
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and "-" in arg.value:
            return ast.Constant(value=arg.value.replace("-", "")), True
        if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
                and arg.func.attr == "strftime" and arg.args
                and isinstance(arg.args[0], ast.Constant)
                and arg.args[0].value == "%Y-%m-%d"):
            return (ast.Call(func=arg.func, args=[ast.Constant(value="%Y%m%d")], keywords=[]), True)
        if (isinstance(arg, ast.IfExp) and isinstance(arg.test, ast.Call)
                and isinstance(arg.test.func, ast.Name)
                and arg.test.func.id == "isinstance"):
            return None, False  # 已包装（幂等：二次转换不重复包装）
        if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
                and arg.func.attr == "strftime" and arg.args
                and isinstance(arg.args[0], ast.Constant)
                and "-" not in str(arg.args[0].value)):
            return None, False  # 已是 YYYYmmdd 形态（幂等）
        wrapped = ast.IfExp(
            test=ast.Call(func=ast.Name(id="isinstance"), args=[arg, ast.Name(id="str")],
                          keywords=[]),
            body=ast.Call(func=ast.Attribute(value=arg, attr="replace"),
                          args=[ast.Constant(value="-"), ast.Constant(value="")],
                          keywords=[]),
            orelse=ast.Call(func=ast.Attribute(value=arg, attr="strftime"),
                            args=[ast.Constant(value="%Y%m%d")], keywords=[]))
        return wrapped, True

    # ---- 2026-09-03 平台吸收 R1：get_Ashares exclude_bse 剥离 + 语义烘焙 ----
    def _rewrite_asharess_exclude_bse(self, node: ast.Call) -> None:
        """剥离 exclude_bse（本地扩展参数，平台 get_Ashares 仅接受 date）。

        烘焙语义：源常量值 → 多调用点并集；不可静态解析（条件分支/前向引用/动态表达式）
        → fail-soft：剥离 kwarg + 烘焙回退 CLI(--exclude-bse) + WARN（不静默丢语义，
        已知差异登记见验收证据）。date+exclude_bse 组合在此单次整节点重建（date 规则跳过）。
        """
        kw = None
        for candidate in node.keywords:
            if candidate.arg == "exclude_bse":
                kw = candidate
                break
        if kw is None:
            return  # 幂等：无该 kwarg
        self._asharess_exclude_bse_source_seen = True
        resolved = self._resolve_exclude_bse_value(kw.value)
        if resolved is None:
            self.warnings.append(
                "get_Ashares(exclude_bse=<动态表达式>)：值不可静态解析，已剥离 kwarg；"
                "北交所过滤回退 CLI(--exclude-bse)，与本地动态语义可能存在池构成差异"
                "（验收证据登记为已知差异，不掩差异）")
        elif self._asharess_exclude_bse_resolved is None:
            self._asharess_exclude_bse_resolved = resolved
        elif resolved:
            self._asharess_exclude_bse_resolved = True  # 并集：任一调用点要求过滤 → 过滤（保守）
        new_call = ast.Call(
            func=node.func,
            args=list(node.args),
            keywords=[k for k in node.keywords if k.arg != "exclude_bse"])
        date_arg = self._asharess_call_arg(new_call)
        if date_arg is not None:
            new_val, changed = self._asharess_date_normalized_value(date_arg)
            if changed:
                if new_call.args:
                    new_call.args[0] = new_val
                else:
                    for k in new_call.keywords:
                        if k.arg == "date":
                            k.value = new_val
        new_text = ast.unparse(new_call)
        self._replacements.append(
            (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset, new_text))
        self._rewritten_call_ids.add(id(node))
        self.actions.append(ConversionAction(
            action_type="NORMALIZE", rule_id="NORM-ASHARES-EXCLUDE_BSE",
            api_name="get_Ashares", line=_line_of(node), severity="WARN",
            old_text=ast.unparse(node), new_text=new_text,
            message="exclude_bse 为本地扩展参数（平台仅接受 date），已剥离；"
                    "北交所过滤由转换侧 _QS_EXCLUDE_BSE 烘焙（源语义优先，CLI 显式覆盖）"))
        self.coverage["normalized_params"] += 1

    def _resolve_exclude_bse_value(self, value_node) -> Optional[bool]:
        """解析 exclude_bse 常量值：ast.Constant → 直取；ast.Name → 模块级**最后一次**
        同值 bool 赋值（P2-2 钉死：与 Python 执行语义一致）；其余 → None（不可静态解析
        → 调用方走 fail-soft 路径）。"""
        if isinstance(value_node, ast.Constant):
            v = value_node.value
            if isinstance(v, bool):
                return v
            if isinstance(v, int) and v in (0, 1):
                return bool(v)
            return None
        if isinstance(value_node, ast.Name):
            src = getattr(self, "_src", None)
            if not src:
                return None
            try:
                tree = ast.parse(src)
            except Exception:
                return None
            hit: list[bool] = []
            for top in tree.body:
                if (isinstance(top, ast.Assign) and len(top.targets) == 1
                        and isinstance(top.targets[0], ast.Name)
                        and top.targets[0].id == value_node.id
                        and isinstance(top.value, ast.Constant)
                        and isinstance(top.value.value, bool)):
                    hit.append(top.value.value)
            return hit[-1] if hit else None  # 最后一次赋值（P2-2）
        return None

    # ---- 修复 2：get_history 签名 A（security-first）→ B（count-first）----
    def _rewrite_history_signature(self, node: ast.Call) -> None:
        kw_names = {kw.arg for kw in node.keywords if kw.arg}
        if node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, int):
            # P3-1：签名 B 不改写签名，但 fq 可能已被 _inject_fq_pre 注入 → 创建 replacement
            if id(node) in self._fq_injected_nodes:
                new_text = ast.unparse(node)
                self._replacements.append(
                    (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset, new_text))
            return  # count-first（首参 int）：已符合 PTrade 契约，不动（include 不映射）
        if "security_list" in kw_names or "frequency" in kw_names:
            # P3-1：同上，签名 B 关键字形态
            if id(node) in self._fq_injected_nodes:
                new_text = ast.unparse(node)
                self._replacements.append(
                    (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset, new_text))
            return  # count-first 关键字形态（security_list/frequency 为 B 独有）：不动
        if not node.args and not ("security" in kw_names or "unit" in kw_names
                                  or "fields" in kw_names):
            return  # get_history() 无参或无法判定：跳过
        # 其余（含 security/unit/fields 任一关键字，或位置参数非 int）→ 签名 A，改写
        # fq 归一化（NORMALIZE 档）——count-first 形态也在此处理（见 _scan_calls 改动）
        fq = ast.Constant(value="pre")
        include = ast.Constant(value=False)
        is_dict = ast.Constant(value=False)
        for kw in node.keywords:
            if kw.arg == "fq":
                fq = kw.value
            elif kw.arg == "include":
                include = kw.value
            elif kw.arg == "is_dict":
                is_dict = kw.value
        # include 不映射（2026-08-13 第二次实测确认：PTrade include 语义与本地一致，
        # True=含当天、False=前一交易日/前一 bar——两端不需要任何映射）。
        # include 保持原值（默认 False = 本地默认值，与 PTrade 默认语义一致）。
        if isinstance(fq, ast.Constant) and isinstance(fq.value, str):
            for api, p, old_v, new_v, rule_id, grade in NORMALIZE_RULES:
                if api == "get_history" and p == "fq" \
                        and str(fq.value).lower() == str(old_v).lower() \
                        and grade == "NORMALIZE":
                    fq = ast.Constant(value=new_v)
                    self.actions.append(ConversionAction(
                        action_type="NORMALIZE", rule_id=rule_id, api_name="get_history",
                        line=_line_of(node), severity="INFO",
                        old_text=f"fq={old_v}", new_text=f"fq={new_v}",
                        message=f"G1 证据（provider 同分支）：{old_v}≡{new_v}，已归一化"))
                    self.coverage["normalized_params"] += 1
                    break
        # 签名 A 提取：位置 (security, count, unit, fields) 或关键字
        def take(index, key, default):
            if node.args and len(node.args) > index:
                return node.args[index]
            for kw in node.keywords:
                if kw.arg == key:
                    return kw.value
            return default
        security = take(0, "security", None)
        count = take(1, "count", None)
        unit = take(2, "unit", ast.Constant(value="1d"))
        fields = take(3, "fields", None)
        if security is None or count is None:
            return  # 参数不全：不改写（交给校验器）
        sec_expr = security
        if isinstance(security, ast.List) and len(security.elts) == 1:
            sec_expr = security.elts[0]  # 单只列表拆包为标量（PTrade 契约示例形态）
        new_call = ast.Call(
            func=ast.Name(id="get_history"),
            args=[count],
            keywords=[
                ast.keyword(arg="frequency", value=unit),
                ast.keyword(arg="security_list", value=sec_expr),
                ast.keyword(arg="fq", value=fq),
                ast.keyword(arg="include", value=include),
                ast.keyword(arg="is_dict", value=is_dict),
            ])
        if fields is not None:
            new_call.keywords.insert(1, ast.keyword(arg="field", value=fields))
        new_text = ast.unparse(new_call)
        self._replacements.append(
            (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset, new_text))
        self.actions.append(ConversionAction(
            action_type="REWRITE", rule_id="NORM-GETHISTORY-SIG",
            api_name="get_history", line=_line_of(node), severity="WARN",
            old_text=ast.unparse(node), new_text=new_text,
            message="get_history 签名 A→B（count-first，PTrade 契约；本地双签名兼容）"))
        self.coverage["normalized_params"] += 1

    # ---- 修复 4：set_benchmark 裸码补后缀 ----
    def _rewrite_benchmark_suffix(self, node: ast.Call) -> None:
        if not node.args:
            return
        arg = node.args[0]
        if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
            return
        code = arg.value
        if not re.fullmatch(r"\d{6}", code):
            return
        # 指数优先（set_benchmark 语义=基准指数；000xxx 与深市个股代码重叠，
        # 静态无法区分 → 按指数处理。契约示例 set_benchmark('000300.SS')）：
        # 000xxx → .SS（上证指数系列：上证指数/沪深300/中证系列）
        # 399xxx → .SZ（深证指数系列）
        # 其余 6 位裸码 → security_code_rules.normalize_to_ptrade（股票/ETF 规则）
        if re.fullmatch(r"000\d{3}", code):
            new_text = repr(f"{code}.SS")
        elif re.fullmatch(r"399\d{3}", code):
            new_text = repr(f"{code}.SZ")
        else:
            from quantstudio.backtest.libs.security_code_rules import normalize_to_ptrade
            new_text = repr(normalize_to_ptrade(code))
        self._replacements.append(
            (arg.lineno, arg.col_offset, arg.end_lineno, arg.end_col_offset, new_text))
        self.actions.append(ConversionAction(
            action_type="NORMALIZE", rule_id="NORM-BENCHMARK-SUFFIX",
            api_name="set_benchmark", line=_line_of(node), severity="WARN",
            old_text=repr(code), new_text=new_text,
            message=f"set_benchmark 裸码 {code} 补后缀（PTrade 契约；本地 bare_code 剥离等价）"))
        self.coverage["normalized_params"] += 1

    # ---- 2026-09-03 平台吸收 R2：set_commission 值域下限 ----
    def _rewrite_commission_value_domain(self, node: ast.Call) -> None:
        """平台 arg_checker 要求 set_commission 佣金费率/最低佣金均 >0（IQInvalidArgument
        实证 2026-09-03）。常量 ≤0 → 平台可表达下限；动态表达式 → max(expr, floor)（已为
        max 形态 → 幂等跳过）。仅替换对应 kwarg.value 源码区间——无关调用逐字节不变（纯增益）。"""
        for kw in node.keywords:
            if kw.arg is None:
                continue
            if kw.arg == "min_commission":
                floor = _COMMISSION_MIN_FLOOR
            elif kw.arg == "commission_ratio":
                floor = _COMMISSION_RATIO_FLOOR
            else:
                continue
            new_text = self._commission_floor_text(kw.value, floor)
            if new_text is None:
                continue
            if getattr(kw.value, "lineno", None) is None:
                self.warnings.append(
                    "set_commission %s 值节点无源码区间（合成节点），跳过值域吸收" % kw.arg)
                continue
            self._replacements.append(
                (kw.value.lineno, kw.value.col_offset,
                 kw.value.end_lineno, kw.value.end_col_offset, new_text))
            self.actions.append(ConversionAction(
                action_type="NORMALIZE", rule_id="NORM-COMMISSION-MIN-FLOOR",
                api_name="set_commission", line=_line_of(node), severity="WARN",
                old_text=ast.unparse(kw.value), new_text=new_text,
                message="平台 arg_checker 要求佣金费率/最低佣金 >0（IQInvalidArgument 实证）；"
                        "≤0 吸收为可表达下限（min_commission=0.01 忠实「无最低佣金」语义，"
                        "经济影响 <0.01 元/笔；commission_ratio=1e-6）"))
            self.coverage["normalized_params"] += 1

    def _commission_floor_text(self, value_node, floor: float) -> Optional[str]:
        """返回替换文本；None = 无需改写（>0 常量 / 已 max 形态 → 幂等 P2-4）。"""
        if isinstance(value_node, ast.Constant):
            try:
                v = float(value_node.value)
            except (TypeError, ValueError):
                return None
            if v > 0:
                return None
            return repr(floor)
        if (isinstance(value_node, ast.UnaryOp) and isinstance(value_node.op, ast.USub)
                and isinstance(value_node.operand, ast.Constant)):
            try:
                v = -float(value_node.operand.value)
            except (TypeError, ValueError):
                return None
            if v > 0:
                return None
            return repr(floor)
        if (isinstance(value_node, ast.Call) and isinstance(value_node.func, ast.Name)
                and value_node.func.id == "max"):
            return None  # 幂等：已是 max(...) 形态（两种参数顺序均跳过，P2-4）
        return "max(%s, %r)" % (ast.unparse(value_node), floor)

    # ---- 修复 5：get_stock_status 位置传参 → 关键字 query_type ----
    def _rewrite_stock_status_keywords(self, node: ast.Call) -> None:
        kw_names = {kw.arg for kw in node.keywords if kw.arg}
        if "query_type" not in kw_names and len(node.args) >= 2:
            qtype = node.args[1]
            new_text = f"query_type={ast.unparse(qtype)}"
            self._replacements.append(
                (qtype.lineno, qtype.col_offset, qtype.end_lineno, qtype.end_col_offset,
                 new_text))
            self.actions.append(ConversionAction(
                action_type="REWRITE", rule_id="NORM-STOCKSTATUS-KW",
                api_name="get_stock_status", line=_line_of(node), severity="WARN",
                old_text=ast.unparse(qtype), new_text=new_text,
                message="get_stock_status 位置传参改为关键字 query_type=（PTrade 契约）"))
            self.coverage["normalized_params"] += 1
        # query_date：策略已有该关键字且值为含 '-' 常量 → 转 YYYYmmdd；无则不注入
        for kw in node.keywords:
            if kw.arg == "query_date" and isinstance(kw.value, ast.Constant) \
                    and isinstance(kw.value.value, str) and "-" in kw.value.value:
                new_text = repr(kw.value.value.replace("-", ""))
                self._replacements.append(
                    (kw.value.lineno, kw.value.col_offset,
                     kw.value.end_lineno, kw.value.end_col_offset, new_text))
                self.actions.append(ConversionAction(
                    action_type="NORMALIZE", rule_id="NORM-STOCKSTATUS-DATE",
                    api_name="get_stock_status", line=_line_of(node), severity="WARN",
                    old_text=repr(kw.value.value), new_text=new_text,
                    message="get_stock_status query_date 改为 YYYYmmdd（PTrade 契约）"))
                self.coverage["normalized_params"] += 1

    # ---- 修复 6：行情字段 `.values` 访问归一化（返回类型兼容）----
    # 证据（2026-08-13 fall_reversal 平台第二次报错）：
    # - PTrade get_history 返回 numpy structured_array/recarray（非 pandas DataFrame），
    #   平台日志：AttributeError: 'numpy.ndarray' object has no attribute 'values'
    # - 源策略 `df['close'].values` 是 pandas DataFrame 专属写法，直接透传必崩
    # - 契约档案 get_history.return_contract.normalization 要求数值使用前归一化：
    #   "np.asarray(item[field], dtype=float).reshape(-1) or an equivalent
    #    hasattr(values, 'values') guarded helper"
    # 改写：X['col'].values → np.asarray(X['col'])（保持 dtype 语义，两边通用）
    #   - pandas DataFrame：np.asarray(Series) 等价 Series.values（保持 dtype）
    #   - numpy structured array：np.asarray(ndarray) 恒等（保持 dtype）
    # 不匹配场景（安全）：
    #   - .values() 方法调用（dict.values() 等）：node 是 Call 而非 Attribute
    #   - 非字符串下标（x[0].values 等）：下标限定 str 常量或 str 列表
    # 幂等：改写后无 `[...].values` 形态，二次转换不重复处理。
    def _rewrite_values_access(self, tree: ast.AST) -> None:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute) or node.attr != "values":
                continue
            sub = node.value
            if not isinstance(sub, ast.Subscript):
                continue
            if isinstance(sub.slice, ast.Constant) and isinstance(sub.slice.value, str):
                pass  # 单列 X['col'].values
            elif isinstance(sub.slice, ast.List) and sub.slice.elts and all(
                    isinstance(e, ast.Constant) and isinstance(e.value, str)
                    for e in sub.slice.elts):
                pass  # 多列 X[['a','b']].values
            else:
                continue
            new_text = f"np.asarray({ast.unparse(sub)})"
            self._replacements.append(
                (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset,
                 new_text))
            self.actions.append(ConversionAction(
                action_type="NORMALIZE", rule_id="NORM-HIST-VALUES",
                api_name="get_history", line=_line_of(node), severity="WARN",
                old_text=ast.unparse(node), new_text=new_text,
                message="行情字段 .values 访问改为 np.asarray(...)（PTrade get_history 返回"
                        " structured array 非 DataFrame；契约 return_contract.normalization）"))
            self.coverage["normalized_params"] += 1

    # ------------------------------------------------------------------
    # 代码后缀规范化（聚宽风格 XSHG/XSHE/SH → PTrade SS/SZ）
    # ------------------------------------------------------------------
    # 证据（2026-08-11 评估结论 B）：
    # - security_code_rules.py:156,201 —— PTrade 目标输出规范后缀为 .SS（SH/SS/XSHG 同组）
    # - ptrade-profile-contract.md —— "策略代码后缀"为 PTrade 渲染检查项
    # - 本地 index_daily code 为 bare 格式，.SH/.SS 经 bare_code 归一化后等价
    # - T5 逐位断言用于验证规范化后回测数值逐位一致
    _CODE_SUFFIX_RE = re.compile(r"^(\d{6})\.(XSHG|XSHE|SH)$")
    _CODE_SUFFIX_MAP = {"XSHG": "SS", "XSHE": "SZ", "SH": "SS"}

    def _normalize_code_suffixes(self, tree: ast.AST) -> None:
        """把字符串常量中的 6 位代码 XSHG/XSHE 后缀规范化为 SS/SZ（PTrade 约定）。

        背景：本地策略可用聚宽风格后缀（本地引擎 bare_code 规范化可跑，T5 证实）；
        PTrade 公共契约用 .SS/.SZ/.BJ，且 validate_local_strategy 对 XSHG/XSHE
        字符串常量 BLOCK（PORTFOLIO-POSITIONS-EXACT-MATCH）。转换时规范化，
        产物才可通过校验并在 PTrade 平台使用。仅匹配精确 code 形态（6 位数字+后缀），
        不误伤注释/日志文本。
        """
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            val = node.value
            if "." not in val:
                continue
            new_val = self._CODE_SUFFIX_RE.sub(
                lambda m: f"{m.group(1)}.{self._CODE_SUFFIX_MAP[m.group(2)]}", val)
            if new_val == val:
                continue
            self._replacements.append((
                node.lineno, node.col_offset, node.end_lineno, node.end_col_offset,
                repr(new_val)))
            self.actions.append(ConversionAction(
                action_type="NORMALIZE", rule_id="NORM-CODE-SUFFIX",
                api_name="code_suffix", line=_line_of(node), severity="INFO",
                old_text=val,
                new_text=new_val,
                message=f"代码后缀规范化：{val} → {new_val}（聚宽 XSHG/XSHE → PTrade SS/SZ）"))
            self.coverage["normalized_params"] += 1

    # ------------------------------------------------------------------
    # ETF FREEZE 档（07 规格 §2）：get_etf_list_local → 静态池固化
    # ------------------------------------------------------------------
    def _freeze_etf_pool(self) -> None:
        if not self._freeze_calls:
            return
        # 幂等（07 §6 测试 17）：产物已有静态池 → 不再 FREEZE
        if "ETF_POOL_STATIC" in self._src:
            self.coverage["idempotent_skip"] = True
            return
        if not self._etf_pool_start_date:
            self.errors.append(
                "策略使用 get_etf_list_local，需提供 --etf-pool-start-date 才能固化静态池")
            for node in self._freeze_calls:
                self.actions.append(ConversionAction(
                    action_type="BLOCK", rule_id="FREEZE-MISSING-START-DATE",
                    api_name="get_etf_list_local", line=_line_of(node), severity="BLOCK",
                    old_text="get_etf_list_local(...)",
                    message="需提供 --etf-pool-start-date 才能固化静态池"))
            return
        # 边界检测（07 §2.2 步骤 5）：len(pool) 直接参与时变判断 → BLOCK
        for node in self._freeze_calls:
            parent = self._find_parent(node)
            if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) \
                    and parent.func.id == "len":
                self.errors.append(
                    "该策略依赖动态池时变性（len(pool) 直接计算），不适合转 PTrade（无法静态固化）")
                self.actions.append(ConversionAction(
                    action_type="BLOCK", rule_id="FREEZE-LEN-TIMEVARY",
                    api_name="get_etf_list_local", line=_line_of(node), severity="BLOCK",
                    message="len(get_etf_list_local(...)) 依赖池子大小随时间变化，无法静态固化"))
                return
        # 快照查询（前置检查 + DATA_BLOCKED，07 §2.2 步骤 4a）
        pool, meta = self._query_etf_snapshot()
        if pool is None:
            return  # errors 已记录 DATA_BLOCKED
        # 后缀转换（07 §2.3）：.SH → .SS 等 PTrade 约定
        from ..backtest.libs.security_code_rules import normalize_to_ptrade
        ptrade_pool = [normalize_to_ptrade(c) for c in pool]
        # 注入静态池定义（07 §2.2 步骤 4e）
        pool_literal = ",\n        ".join(f'"{c}"' for c in ptrade_pool)
        n = len(ptrade_pool)
        m = meta.get("new_listed_excluded", [])
        k = meta.get("delisted_included", [])
        lines = [
            f"{INJECTED_MARKER}",
            f"# PTrade 静态 ETF 池（起始日 {self._etf_pool_start_date} 快照，共 {n} 只）",
            "# 本地版用 get_etf_list_local 动态池，PTrade 版固化为静态",
            f"# 不含起始日后新上市（{len(m)} 只：{('、'.join(m[:10]) + ('...' if len(m) > 10 else '')) if m else '无'}）",
            f"# 仍含起始日后退市（{len(k)} 只：{('、'.join(k[:10]) + ('...' if len(k) > 10 else '')) if k else '无'}；撮合拒单不影响持仓）",
            "ETF_POOL_STATIC = [",
            pool_literal,
            "]",
        ]
        self._etf_pool_block = "\n".join(lines) + "\n\n"
        self._etf_frozen = True
        self._etf_pool_meta = meta
        # 调用点替换为 ETF_POOL_STATIC（07 §2.2 步骤 4f）
        for node in self._freeze_calls:
            self._replacements.append((
                node.lineno, node.col_offset, node.end_lineno, node.end_col_offset,
                "ETF_POOL_STATIC"))
            self.actions.append(ConversionAction(
                action_type="FREEZE", rule_id="FREEZE-STATIC-POOL",
                api_name="get_etf_list_local", line=_line_of(node), severity="WARN",
                old_text="get_etf_list_local(...)",
                new_text="ETF_POOL_STATIC",
                message=f"get_etf_list_local() 已固化为静态池 ETF_POOL_STATIC"
                        f"（起始日 {self._etf_pool_start_date} 快照，{n} 只）"))
        # 提示文案（07 §2.4）
        self.warnings.append(
            f"PTrade 版基于回测起始日 {self._etf_pool_start_date} 的 ETF 池快照生成，共 {n} 只。\n"
            f"- 不含起始日后新上市的 ETF（{len(m)} 只）：{('、'.join(m[:10]) + ('...' if len(m) > 10 else '')) if m else '无'}\n"
            f"- 仍含起始日后退市的 ETF（{len(k)} 只）：{('、'.join(k[:10]) + ('...' if len(k) > 10 else '')) if k else '无'}。\n"
            f"  本地 PIT 版会在其退市后自动剔除；PTrade 静态版保留但撮合拒单，实际不持仓。\n"
            f"  如需完全对齐本地版，可手动从池中移除。\n"
            f"- 重要：在 PTrade 平台运行此代码时，回测起始日期不得早于 {self._etf_pool_start_date}。")

    def _query_etf_snapshot(self) -> tuple[Optional[list[str]], dict[str, Any]]:
        """07 §2.2 步骤 4a-4c：前置检查 + PIT 快照 + 差异计算。

        Returns (pool, meta)；pool=None 表示 DATA_BLOCKED（errors 已记录）。
        """
        import duckdb
        import pandas as pd
        db_path = Path(self._db_path) if self._db_path else Path("data/quantstudio.db")
        if not db_path.exists():
            self.errors.append(f"DATA_BLOCKED: db_path 不存在: {db_path}")
            return None, {}
        try:
            conn = duckdb.connect(str(db_path), read_only=True)
        except Exception as e:
            self.errors.append(f"DATA_BLOCKED: 无法打开 {db_path}: {e}")
            return None, {}
        try:
            tables = {r[0] for r in conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'main'").fetchall()}
            missing = {"etf_basic", "etf_daily"} - tables
            if missing:
                self.errors.append(
                    f"DATA_BLOCKED: 缺表 {sorted(missing)}（请运行 scripts/sync_etf_basic.py 后重试）")
                return None, {}
            start_ms = int(pd.Timestamp(self._etf_pool_start_date).value // 10**6)
            # 全量元数据（供差异计算）
            rows = conn.execute(
                "SELECT code, list_date, delist_date, etf_type, is_cross_border "
                "FROM etf_basic").fetchall()
            # 起始日 PIT 快照（07 §1.2 SQL 语义 + data_access equity 过滤）
            type_pred = ("e.etf_type = ? AND COALESCE(e.is_cross_border, FALSE) = FALSE"
                         if self._etf_type == "equity"
                         else ("e.etf_type = ?" if self._etf_type != "all" else "TRUE"))
            # 参数顺序必须与 SQL 谓词出现顺序一致：
            # list_date(1) + EXISTS(1) + active(1) + type(1)
            params: list[Any] = [start_ms, start_ms]
            if self._active_only:
                params.append(start_ms)
            if self._etf_type != "all":
                params.append(self._etf_type)
            active_pred = ("(e.delist_date IS NULL OR e.delist_date > ?)" if self._active_only
                           else "TRUE")
            sql = f"""
                SELECT e.code FROM etf_basic e
                WHERE e.list_date IS NOT NULL
                  AND e.list_date <= ?
                  AND EXISTS (SELECT 1 FROM etf_daily d WHERE d.code = e.code AND d.time <= ?)
                  AND {active_pred}
                  AND {type_pred}
                ORDER BY e.code
            """
            pool = sorted(r[0] for r in conn.execute(sql, params).fetchall())
        except Exception as e:
            self.errors.append(f"DATA_BLOCKED: etf_basic 查询失败: {e}")
            return None, {}
        finally:
            conn.close()
        if not pool:
            self.errors.append(
                f"DATA_BLOCKED: 起始日 {self._etf_pool_start_date} 的 ETF 快照为空"
                f"（etf_basic/etf_daily 数据不足，不得退化为全 ETF 兜底）")
            return None, {}
        # 差异计算（07 §2.2 步骤 4c）
        pool_set = set(pool)
        new_listed = sorted(c for c, ld, dd, et, cb in rows
                            if ld is not None and ld > start_ms)
        delisted = sorted(c for c, ld, dd, et, cb in rows
                          if c in pool_set and dd is not None and dd > start_ms)
        meta = {"new_listed_excluded": new_listed, "delisted_included": delisted}
        return pool, meta

    # ------------------------------------------------------------------
    # 注入（helper / shim / MyTT / A股规则 / ETF 静态池）
    # ------------------------------------------------------------------
    def _inject_all(self, code: str) -> str:
        # 幂等：产物已有注入标记则跳过（测试 9）
        if INJECTED_MARKER in code:
            self.coverage["idempotent_skip"] = True
            return code
        blocks: list[str] = []
        # ETF 静态池（07 规格：FREEZE 固化产物，放在注入块最前）
        if self._etf_pool_block:
            blocks.append(self._etf_pool_block)
            self.coverage["injected_helpers"].append("ETF_POOL_STATIC")
        # helper 总是注入（防御函数，模板同款）
        blocks.append(_PTRADE_HELPERS.format(marker=INJECTED_MARKER))
        blocks.append(_QS_COMMON_EXT.format(marker_common=INJECTED_MARKER))
        self.coverage["injected_helpers"].append("_qs_g_obj")
        self.coverage["injected_helpers"].extend(
            ["_lookup_history_item", "_extract_history_field", "_bare_code",
             "_finite_float", "_finite_series", "_get_ma", "_portfolio_total_value"])
        # 方向 B：get_history 返回类型统一（structured array → DataFrame）。
        # 注入顺序：helper → wrapper → shim → 策略 def →
        #  - wrapper 在 shim 之前 → shim 内部调 get_history 已是 wrapper 版本 → 返回 DataFrame
        #  - wrapper 在策略 def 之前 → 策略 handle_data 调 get_history 已是 wrapper 版本
        blocks.append(_QS_HISTORY_WRAPPER.format(marker=INJECTED_MARKER))
        self.coverage["injected_helpers"].append("get_history_wrapper")
        # trade_date 门控扩展：仅当源策略显式使用 trade_date 时追加（旧 wrapper 保持逐字节不变）
        if _source_uses_trade_date(code):
            blocks.append(_QS_HISTORY_TRADE_DATE_EXT.format(marker=INJECTED_MARKER))
            self.coverage["injected_helpers"].append("trade_date_synth")
        # 市价单拆单门控扩展（A1）：仅当源策略调用订单 API 时注入（无订单 = 逐字节不变）
        _order_ext_injected = False
        if _source_uses_order_api(code):
            blocks.append(_QS_ORDER_SPLIT_EXT.format(marker=INJECTED_MARKER))
            _order_ext_injected = True
            self.coverage["injected_helpers"].extend(
                ["order_split", "_qs_split_order", "order_target_value_wrapper",
                 # PD-2026-0020 §12 期1：零预算拒单（a-2）+ 账本回写/非负守卫（b/B3/B4）
                 "cash_reject", "_qs_ledger_release", "_qs_ledger_nn"])
        # 日期归一化门控扩展（A3）：仅当源策略调用 get_trade_days/get_stock_info 时注入
        if _source_uses_date_api(code):
            blocks.append(_QS_DATE_NORM_EXT.format(marker=INJECTED_MARKER))
            self.coverage["injected_helpers"].extend(
                ["date_norm", "get_trade_days_wrapper", "get_stock_info_wrapper"])
        # P-D9 退市风险兜底门控扩展：仅当源策略调用 filter_stock_by_status 时注入
        if _source_uses_filter_status(code):
            blocks.append(_QS_FILTER_STATUS_EXT.format(marker=INJECTED_MARKER))
            self.coverage["injected_helpers"].extend(
                ["filter_status_norm", "_qs_is_delisting_risk",
                 "filter_stock_by_status_wrapper"])
        # P-D10 契约对齐门控扩展：源策略调用 get_fundamentals/get_fundamentals_batch 时注入
        # （在 shim 之前 → shim 内部调 get_fundamentals 已是 wrapper 版本 → 返回本地契约 DataFrame）
        # v8.3 整合：eps 常量与映射烘焙进 _QS_FUNDAMENTALS_EXT（唯一 wrapper、唯一
        # get_fundamentals 定义）——旧独立 _QS_FIDELITY_EPS_EXT def 覆盖（v8.0~v8.2
        # 平台复验总根因）已删除，此处不再二次注入。
        if _source_uses_fundamentals(code):
            blocks.append(_QS_FUNDAMENTALS_EXT.format(
                marker=INJECTED_MARKER, eps_basis=self._fidelity_eps_basis))
            self.coverage["injected_helpers"].extend(
                ["fundamentals_wrapper", "_qs_norm_fund_dates",
                 "_qs_fund_select_fields", "get_fundamentals_wrapper",
                 "_qs_gf_maybe_prefetch", "_qs_gf_auto_cache_get",
                 "_qs_gf_pit_filter", "_qs_equity_probe",
                 "_qs_multi_flat", "_qs_pit_filter", "_QS_GF_GAP_SEEDS"])
        # B1 get_industry 平台替代门控扩展：源策略调用 get_industry 时注入
        # （反向金融池双码 + fail-open；行业码集从策略源码烘焙，框架层通用）
        if _source_uses_industry_api(code):
            _ind_codes = _extract_industry_codes(code)
            blocks.append(_render_industry_ext(INJECTED_MARKER, _ind_codes))
            self.coverage["injected_helpers"].extend(
                ["industry_wrapper", "_qs_finance_pool", "get_industry_wrapper"])
            if not _ind_codes:
                self.warnings.append(
                    "B1 行业码集未从策略源码提取到（无 6 位数字引号字面量）——"
                    "get_industry 平台替代池为空，行业剔除降级 fail-open（RD-3 登记）；"
                    "请确认策略行业剔除判定含 6 位行业码字面量")
        # P-D11 持仓视图归一门控扩展：源策略调用 get_positions/get_position 时注入
        # （键 .SS/.SZ/.BJ 归一 + 残影过滤 + 本地 Position 契约视图；设计 v1.2 审定）
        if _source_uses_position_api(code):
            blocks.append(_render_position_view_ext(INJECTED_MARKER))
            self.coverage["injected_helpers"].extend(
                ["position_view", "_qs_norm_code", "_qs_pos_sid_key",
                 "_QSPositionView", "get_positions_wrapper",
                 "get_position_wrapper"])
        # P-D13 数据层审计门控扩展：源策略调用 get_Ashares 时注入
        # （C1a 板块统计 + C1b exclude_bse + C3a 窗口审计；设计审计通过 2026-08-27）
        if _source_uses_ashares_api(code):
            bake = self._asharess_exclude_bse_resolved
            if bake is None:
                bake = self._exclude_bse  # 无源语义（未调用 exclude_bse 或不可静态解析）→ CLI 覆盖/默认
            elif bake != self._exclude_bse:
                self.warnings.append(
                    "get_Ashares(exclude_bse=<源常量>)：北交所过滤按源语义烘焙 "
                    "_QS_EXCLUDE_BSE=%s（源语义权威 > CLI --exclude-bse=%s）"
                    % (bake, self._exclude_bse))
            blocks.append(_render_data_audit_ext(
                INJECTED_MARKER, exclude_bse=bake))
            self.coverage["injected_helpers"].extend(
                ["data_audit", "QS_ASHARES_BREAKDOWN", "exclude_bse"])
        for shim_name in sorted(self._need_shim):
            blocks.append(self._shim_source(shim_name))
            self.coverage["injected_helpers"].append(f"shim:{shim_name}")
        if self._mytt_needed:
            mytt_src = self._extract_lib_functions("MyTT", self._mytt_needed, "_mytt_")
            if mytt_src:
                blocks.append(mytt_src)
                self.coverage["inject_libs"].append("MyTT")
                self.coverage["injected_helpers"].extend(
                    f"_mytt_{n}" for n in sorted(self._mytt_needed))
                self.warnings.append(
                    "已注入 MyTT 函数（_mytt_ 前缀，用到才注入）：%s；"
                    "该策略不在 1:1 复刻承诺内（MyTT 在 PTrade 平台行为需验证）"
                    % ", ".join(sorted(self._mytt_needed)))
        if self._ashare_needed:
            ashare_src = self._extract_lib_functions("ashare", self._ashare_needed, "_ashare_")
            if ashare_src:
                blocks.append(ashare_src)
                self.coverage["inject_libs"].append("shared_ashare_rules")
                self.coverage["injected_helpers"].extend(
                    f"_ashare_{n}" for n in sorted(self._ashare_needed))
                self.warnings.append(
                    "已注入 A股规则函数（_ashare_ 前缀）：%s；"
                    "该策略不在 1:1 复刻承诺内"
                    % ", ".join(sorted(self._ashare_needed)))
        if not blocks:
            return code
        injected = "\n".join(blocks) + "\n\n"
        out = self._insert_before_first_def(code, injected)
        # D4-S7 #5 接线（ZCode 方案 A，2026-08-27）：订单扩展注入时，在 handle_data 入口
        # 注入 _qs_capture_ctx(context)。机械安全：仅当存在 def handle_data 且签名含 context
        # 时注入一行；任何不匹配（无 handle_data / 签名异常 / 多重歧义）→ 不注入 + 告警，
        # 钳制沿用 fail-open（与不接线等价的现状），禁止半注入。
        if _order_ext_injected:
            out = self._inject_handle_data_capture(out, code)
        # v10（data[code] 分钟 bar 捕获与合成）：分钟策略在 handle_data 入口注入
        # _qs_capture_data(data)（O(1) 引用捕获，wrapper 分钟合成数据来源）。
        # 机械安全门控同 D4-S7 #5：无 def handle_data(context, data) → 不注入 + 告警。
        if self._minute_synth_injected:
            out = self._inject_data_capture(out)
        return out

    def _inject_data_capture(self, code: str) -> str:
        """v10：在 handle_data 入口注入 _qs_capture_data(data)（机械安全门控，幂等）。"""
        import re as _re
        _m = _re.search(
            r'^def handle_data\(\s*context\s*,\s*data\s*[,)]', code, _re.MULTILINE)
        if not _m:
            self.warnings.append(
                "v10: handle_data data 捕获未注入（无 def handle_data(context, data)"
                "）——分钟 bar 合成降级 fail-open（返回体保持原样）")
            return code
        _def_end = code.index('\n', _m.start())
        _body = code[_def_end + 1:]
        _m2 = _re.match(r'(\s+)\S', _body)
        if not _m2:
            self.warnings.append(
                "v10: handle_data 函数体为空/异常——不注入（fail-open）")
            return code
        _indent = _m2.group(1)
        # 幂等：已有捕获行则跳过（v10.3：同时捕获 context——合成日期守卫数据源）
        _first_line = _body.split('\n', 1)[0]
        if '_qs_capture_data(' in _first_line:
            return code
        _capture_line = _indent + '_qs_capture_data(context, data)\n'
        out = code[:_def_end + 1] + _capture_line + _body
        self.coverage["injected_helpers"].append("handle_data_capture_data")
        return out

    def _inject_handle_data_capture(self, code: str, source_code: str = None) -> str:
        """D4-S7 #5 泛化：生命周期/回调入口注入 _qs_capture_ctx(context)（幂等、机械安全门控）。

        覆盖范围（目标函数首参必须为 context）：
          - 生命周期：before_trading_start / handle_data / after_trading_end；
          - run_daily(context, <fn>, ...) 与 run_daily(<fn>, ...) 注册的回调函数。
        注入行为：
          - 在目标函数体首行注入 _qs_capture_ctx(context)；
          - 幂等去重：首行已含 _qs_capture_ctx( 则跳过；
          - 不注入 initialize（避免早期 context 不完整）；
          - 保留 handle_data_capture_ctx 覆盖键兼容；
          - 其余生命周期/回调写入对应覆盖键（覆盖键列表内去重）；
          - 函数体为空/异常或无匹配目标：fail-open 仅告警，返回原代码不改写；
          - 幂等：已有 _qs_capture_ctx(context) 首行时不重复追加注入行；
          - 签名匹配：正则锚定 def <name>(context 且首参位 context，支持空白与后随参数；
        覆盖键映射（保留既有键，新增键幂等去重）：
          - handle_data -> handle_data_capture_ctx；
          - before_trading_start -> before_trading_start_capture_ctx；
          - after_trading_end -> after_trading_end_capture_ctx；
          - run_daily 回调 -> run_daily_callback_capture_ctx；
        平台/本地契约与边界：
          - _qs_capture_ctx 仅由订单拆单扩展注入，调用点仅在订单扩展在位时启用；
          - 仅作用于策略顶层 def 首参位 context，不触碰 helper/平台 API 定义；
          - 同一回调经生命周期与 run_daily 多路径注册时按函数名去重只注入一次；
          - run_daily 回调签名不符/未定义时跳过并告警，整体无目标时告警一次；
          - 实现委托模块级 _qs_inject_lifecycle_ctx（定义于类体之后，不占行锚）。"""
        return _qs_inject_lifecycle_ctx(
            self, code, source_code if source_code is not None else code)

    def _shim_source(self, name: str) -> str:
        if name == "get_history_batch":
            return f'''{INJECTED_MARKER}
def get_history_batch(security_list, count, unit='1d', fields=None, fq='pre',
                      include=False, is_dict=True, **kwargs):
    """SHIM: 本地批量 API → 循环单调用（PTrade 兼容；返回 code→DataFrame 字典）。

    与原生 B1 实现语义一致：is_dict=True 的 get_history 返回 code→DataFrame 字典，
    此处解包出 DataFrame 再按 code 组装（T5 修复：禁止把整个 CodeDict 存入 result）。"""
    result = {{}}
    for code in security_list:
        try:
            df_dict = get_history(count, frequency=unit, field=fields,
                                  security_list=code, fq=fq, include=include,
                                  is_dict=True)
            if isinstance(df_dict, dict):
                for k, df in df_dict.items():
                    result[k] = df
        except Exception as exc:
            log.warning('get_history_batch skip %s: %s' % (code, exc))
    _qs_shape_check('get_history_batch', 'dict', result)
    return result
'''
        if name == "get_fundamentals_batch":
            return f'''{INJECTED_MARKER}
def get_fundamentals_batch(security_list, table='valuation', fields=None,
                           date=None, is_dataframe=True, **kwargs):
    """SHIM: 本地批量 API → 平台原生 list 单调用（P-D10）。

    返回合并 DataFrame（index=code, columns=fields），与本地 B1 契约
    （ptrade_api.py:1421-1442）逐字段一致；委托 get_fundamentals wrapper
    （列筛选 + end_date/publ_date 数值归一 + QS_SHIM_FIELD_MISSING 显性警报）。"""
    result = get_fundamentals(security_list, table, fields=fields, date=date,
                              is_dataframe=is_dataframe, **kwargs)
    _qs_shape_check('get_fundamentals_batch', 'dataframe', result)
    return result
'''
        if name == "get_index_day_bar":
            # 2026-09-09 重写解锁（D4 两轮平台探针 PRECLOSE_PATH_UNLOCK）
            # platform contract: count-first / field / security_list / fq=pre / include=True
            # 2026-09-09 platform fix v2: shim requests LOCAL fields (incl pctChg); the injected wrapper
            # does amount->money mapping, pctChg strip + preclose injection, (close/preClose-1)*100 synthesis,
            # column rename (money->amount, preclose->preClose). shim consumes normalized result only
            # (audit: no second field-translation source).
            return f'''{INJECTED_MARKER}
def get_index_day_bar(security, count=1, fields=None):
    """SHIM: completed index daily bars (local contract; platform get_history impl).

    Contract (docs/index-bar-rewrite-rule-design.md §3.2):
    - count in [1, 250] else ValueError; illegal fields ValueError;
    - DataFrame index=trade_date (ascending, index.name='trade_date'),
      canonical cols open/high/low/close/pctChg/volume/amount (fields=None full);
    - fields=[] -> 0 data cols + date index; trade_date in fields -> index only;
    - insufficient data -> actual rows; no data -> empty DataFrame.
    """
    n = int(count)
    if n < 1 or n > 250:
        raise ValueError('get_index_day_bar count must be in [1, 250], got %r' % (count,))
    _CANONICAL = ['open', 'high', 'low', 'close', 'pctChg', 'volume', 'amount']
    req = None
    if fields is not None:
        req = [fields] if isinstance(fields, str) else list(fields)
        bad = [f for f in req if f != 'trade_date' and f not in _CANONICAL]
        if bad:
            raise ValueError('get_index_day_bar unsupported fields %r; allowed: %r' % (bad, _CANONICAL))
    df = get_history(
        n,
        frequency='1d',
        field=['open', 'high', 'low', 'close', 'pctChg', 'volume', 'amount'],
        security_list=[security],
        fq='pre',
        include=True,
    )
    if df is None or len(df) == 0:
        return pd.DataFrame()
    # wrapper normalized columns + synthesized pctChg already
    idx_vals = None
    if 'trade_date' in df.columns:
        idx_vals = [str(t)[:10] for t in df['trade_date']]
    if idx_vals is None:
        idx_vals = [str(ix)[:10] for ix in df.index]
        if not all(v[:1].isdigit() and len(v) == 10 and v[4] == '-' for v in idx_vals):
            if 'time' in df.columns:
                idx_vals = [str(t)[:10] for t in df['time']]
    out = df.copy()
    out.index = idx_vals
    out.index.name = 'trade_date'
    out = out.drop(columns=[c for c in ('time', 'code', 'trade_date') if c in out.columns])
    out = out.sort_index()
    if req is None:
        out = out[[_c for _c in _CANONICAL if _c in out.columns]]
    else:
        keep = [f for f in req if f != 'trade_date' and f in out.columns]
        out = out[keep]
    return out
'''

        return ""

    def _extract_lib_functions(self, lib: str, needed: set[str], prefix: str) -> str:
        """从 MyTT.py / shared_ashare_rules.py 提取用到的函数源码（含递归依赖），
        统一加 prefix 前缀（含函数体内互相调用，D1 约束②）。"""
        if lib == "MyTT":
            lib_path = Path(__file__).resolve().parents[1] / "backtest" / "libs" / "MyTT.py"
        else:
            lib_path = Path(__file__).resolve().parents[1] / "backtest" / "libs" / "shared_ashare_rules.py"
        try:
            src = lib_path.read_text(encoding="utf-8")
            tree = ast.parse(src)
        except Exception:
            self.errors.append(f"注入库读取失败: {lib_path}")
            return ""
        funcs: dict[str, ast.FunctionDef] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                funcs[node.name] = node
        # 递归收集依赖（ashare 依赖 security_code_rules 的 4 个判定函数）
        todo = set(needed)
        collected: set[str] = set()
        while todo:
            name = todo.pop()
            if name in collected or name not in funcs:
                continue
            collected.add(name)
            body_src = ast.get_source_segment(src, funcs[name]) or ""
            # 递归依赖：函数体内调用的同库函数名
            for m in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", body_src):
                if m in funcs and m not in collected and m != name:
                    todo.add(m)
        # ashare 附加依赖：从 security_code_rules.py 提取判定函数（跨文件依赖）
        if lib == "ashare":
            if collected & {"get_price_limit_pct", "is_price_limit_blocked"}:
                for extra in ("is_bse_market", "is_chinext_market", "is_star_market", "is_st_stock"):
                    if extra not in collected:
                        collected.add(extra)
        # 提取源码（按文件顺序）并重命名：函数名 + 函数体内调用名
        order = [n for n in funcs if n in collected]
        parts: list[str] = []
        for n in order:
            seg = ast.get_source_segment(src, funcs[n]) or ""
            seg = re.sub(rf"\b{n}\b", f"{prefix}{n}", seg, count=1)
            # 函数体内对同库已收集函数的调用加前缀
            for dep in collected:
                seg = re.sub(rf"\b{dep}\s*\(", f"{prefix}{dep}(", seg)
            parts.append(seg)
        # ashare：security_code_rules 的 4 个判定函数（无前缀，避免与平台 API 冲突即可；
        # 但需保证其内部无本地依赖——security_code_rules 为纯代码判定，安全）
        if lib == "ashare" and collected & {"is_bse_market", "is_chinext_market",
                                              "is_star_market", "is_st_stock"}:
            scr_path = Path(__file__).resolve().parents[1] / "backtest" / "libs" / "security_code_rules.py"
            try:
                scr_src = scr_path.read_text(encoding="utf-8")
                scr_tree = ast.parse(scr_src)
                for node in ast.walk(scr_tree):
                    if isinstance(node, ast.FunctionDef) and node.name in collected:
                        seg = ast.get_source_segment(scr_src, node) or ""
                        parts.append(seg)
            except Exception:
                self.errors.append(f"security_code_rules 提取失败: {scr_path}")
        header = f"{INJECTED_MARKER}\n# 注入自 {lib_path.name}（{prefix}前缀，仅本策略用到的函数）\n"
        return header + "\n\n".join(parts) + "\n"

    def _insert_before_first_def(self, code: str, block: str) -> str:
        """最后一个 import 之后、第一个 def 之前插入（02 规格 §2 步骤 7 细化）。"""
        lines = code.splitlines(keepends=True)
        last_import = -1
        first_def = -1
        for i, ln in enumerate(lines):
            stripped = ln.lstrip()
            if stripped.startswith("import ") or stripped.startswith("from "):
                last_import = i
            if stripped.startswith("def ") or stripped.startswith("async def "):
                first_def = i
                break
        if first_def == -1:
            return code + "\n" + block
        insert_at = first_def if last_import < 0 else last_import + 1
        lines.insert(insert_at, block)
        return "".join(lines)

    # ------------------------------------------------------------------
    # 头部
    # ------------------------------------------------------------------
    def _build_header(self, source_path: Optional[str]) -> str:
        src_name = Path(source_path).name if source_path else "unknown"
        sid = self.strategy_id or (
            src_name.replace(".py", "").replace("_quantstudio", "") if source_path else "strategy")
        diffs = []
        for a in self.actions:
            if a.severity in ("WARN", "BLOCK"):
                diffs.append(f"# - {a.api_name}: {a.message}\n")
        fq_note = ""
        if self.coverage["fq_warn_kept"]:
            fq_note = ("\n# 注意：fq 参数存在 WARN_KEEP 项（%s），该策略不满足 1:1 复刻"
                       % ", ".join(self.coverage["fq_warn_kept"]))
        mytt_note = ""
        if self.coverage["inject_libs"]:
            mytt_note = ("\n# 注意：已注入本地库（%s），该策略不在 1:1 复刻承诺内"
                         % ", ".join(self.coverage["inject_libs"]))
        return (
            f"# {sid}_ptrade.py - 由 QuantStudio source_import 转换生成\n"
            f"# 来源: {src_name}\n"
            f"# profile: {PTRADE_PROFILE_MARKER} (ptrade_profile_version 1.1.0-source-import)\n"
            f"# 已知差异:\n"
            + ("".join(diffs) if diffs else "#   (无)\n")
            + f"# PTRADE_RUNTIME_UNVERIFIED: 真实券商平台行为未验证，部署前须人工冒烟。\n"
            + fq_note + mytt_note + "\n\n"
        )

    # ------------------------------------------------------------------
    # Python 3.5 语法降级（Item172 e6294 C3-FOLLOWUP）
    # ------------------------------------------------------------------
    def _py35_downgrade(self, code: str) -> str:
        """转换产物 Python 3.5 语法降级（改写/注入/头部之后、最终 ast.parse 自检前）。

        数字下划线 / f-string 由 py35_syntax 以 tokenize + AST 确定性降级为 3.5
        合法等价表达式；无目标语法时逐字节返回原串；词法或 AST 异常 fail-closed
        记 error（编排层据此 BLOCK，不静默产出错误代码）。方法定义置于文件尾部，
        避免改动既有行号锚点（如 source_import.py:5611/5637）。
        """
        from .py35_syntax import Py35SyntaxDowngradeError, downgrade_py35_syntax
        try:
            new_code, stats = downgrade_py35_syntax(code)
        except Py35SyntaxDowngradeError as e:
            self.errors.append(f"Python 3.5 语法降级失败（fail-closed）: {e}")
            return code
        if stats.changed:
            self.coverage["py35_syntax_downgrade"] = {
                "rules": list(stats.rules),
                "numeric_underscores": stats.numeric_literals,
                "fstrings": stats.fstrings,
                "adjacent_string_groups": stats.adjacent_string_groups,
            }
        return new_code


# ============================================================================
# 公开 API
# ============================================================================


def convert_source(
    source_path: str | Path,
    *,
    strategy_id: str | None = None,
    inject_helpers: bool = True,
    verbose: bool = True,
    etf_pool_start_date: str | None = None,   # 07 规格：ETF 静态池固化起始日 "YYYY-MM-DD"
    db_path: str | Path | None = None,        # 07 规格：查 etf_basic 的库路径（默认 data/quantstudio.db）
    etf_type: str = "equity",
    active_only: bool = True,
    exclude_bse: bool = False,                # P-D13 C1b：北交所过滤（对齐平台口径）
    engine_profile: str | None = None,        # 2026-09-09 转换门禁：get_index_day_bar 生命周期/profile 判定输入
) -> SourceImportResult:
    """把本地策略 .py 转换为 PTrade 代码。不写盘（写盘由编排层负责）。

    etf_pool_start_date：策略含 get_etf_list_local 时必须提供，否则 BLOCK
    （07-ETF动态池固化补充规格.md §2）。
    """
    path = Path(source_path)
    # N1：统一 utf-8-sig（BOM 文件兼容，小市值策略ptrade.py 实锤）
    try:
        source_code = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        try:
            source_code = path.read_text(encoding="gbk")
        except UnicodeDecodeError as e:
            result = SourceImportResult(converted_code="", errors=[f"文件编码无法识别: {e}"])
            return result
    if strategy_id is None:
        strategy_id = path.stem.replace("_quantstudio", "")
    # 2026-09-09 design_metadata 可信解析（docs/design-metadata-auto-profile-design.md v4）：
    # 按消费者条件执法——仅当源码使用 profile-sensitive API（get_index_day_bar）时 engine_profile 才须可信；
    # 不使用则 metadata 缺失/legacy 不阻断（纯增益 + 6 策略字节级一致的必要条件）。
    # 可信 design 命中时 profile 为权威（显式冲突 -> BLOCK 由门禁报 ENGINE_PROFILE_METADATA_CONFLICT）；
    # NOT_FOUND_LEGACY + 显式 profile 可用；其余异常状态记录进 resolution（不阻断无 API 策略）。
    design_resolution = None
    resolved_profile = engine_profile
    try:
        from quantstudio.strategy_compiler.design_metadata import find_design_for_strategy
        design_resolution = find_design_for_strategy(path).to_dict()
    except Exception:
        design_resolution = {"status": "SCHEMA_UNAVAILABLE",
                            "reason": "design_metadata resolution error (non-blocking)"}
    if design_resolution is not None and design_resolution.get("status") == "RESOLVED":
        resolved_profile = design_resolution.get("engine_profile")
        if engine_profile is not None and engine_profile != resolved_profile:
            design_resolution["status"] = "ENGINE_PROFILE_METADATA_CONFLICT"
            design_resolution["reason"] = (f"explicit engine_profile={engine_profile!r} conflicts "
                                           f"with trusted design {resolved_profile!r}")
            resolved_profile = None  # 冲突 -> 门禁 BLOCK（可信 design 权威，防门禁绕过）
    conv = SourceConverter(
        strategy_id=strategy_id, inject_helpers=inject_helpers, verbose=verbose,
        etf_pool_start_date=etf_pool_start_date,
        db_path=str(db_path) if db_path else None,
        etf_type=etf_type, active_only=active_only,
        exclude_bse=exclude_bse,
        engine_profile=resolved_profile,
    )
    conv.design_metadata_resolution = design_resolution
    return conv.convert(source_code, source_path=str(path))


def _qs_inject_lifecycle_ctx(converter, injected_code, source_code=None):
    """D4-S7 #5 泛化实现：生命周期/回调入口 ctx 捕获注入（幂等、fail-open）。

    注入目标（顶层 def 且首参位为 context）：
      - before_trading_start / handle_data / after_trading_end；
      - run_daily(context, <fn>, ...) 与 run_daily(<fn>, ...) 注册的回调。
    不注入 initialize；保留 handle_data_capture_ctx 覆盖键，新增
    before_trading_start_capture_ctx / after_trading_end_capture_ctx /
    run_daily_callback_capture_ctx（列表内去重）。函数体已含 _qs_capture_ctx(
    首行则跳过（幂等）；无匹配/签名不符不破坏策略，仅告警（fail-open）。
    """
    import re as _re

    src_scan = source_code if source_code is not None else injected_code

    def _append_cov(key):
        _helpers = converter.coverage.get("injected_helpers")
        if isinstance(_helpers, list) and key not in _helpers:
            _helpers.append(key)

    def _inject_one(text, func_name):
        pat = r'^def ' + _re.escape(func_name) + r'\(\s*context\s*[,)]'
        matches = list(_re.finditer(pat, text, _re.MULTILINE))
        if not matches:
            return text, False, False
        changed = False
        for m in reversed(matches):
            def_end = text.index('\n', m.start())
            body = text[def_end + 1:]
            m2 = _re.match(r'(\s+)\S', body)
            if not m2:
                converter.warnings.append(
                    "D4-S7 #5: %s 函数体为空/异常——不注入（fail-open）" % func_name)
                continue
            first_line = body.split('\n', 1)[0]
            if '_qs_capture_ctx(' in first_line:
                continue
            indent = m2.group(1)
            text = text[:def_end + 1] + indent + '_qs_capture_ctx(context)\n' + body
            changed = True
        return text, changed, True

    out = injected_code
    target_seen = False
    handled = set()
    lifecycle_keys = (
        ('before_trading_start', 'before_trading_start_capture_ctx'),
        ('handle_data', 'handle_data_capture_ctx'),
        ('after_trading_end', 'after_trading_end_capture_ctx'),
    )
    for name, key in lifecycle_keys:
        out, changed, matched = _inject_one(out, name)
        handled.add(name)
        if matched:
            target_seen = True
        if changed:
            _append_cov(key)

    callbacks = []
    for m in _re.finditer(r'run_daily\(\s*context\s*,\s*([A-Za-z_]\w*)', src_scan):
        cb = m.group(1)
        if cb not in ('context', 'data') and cb not in callbacks:
            callbacks.append(cb)
    for m in _re.finditer(r'run_daily\(\s*([A-Za-z_]\w*)\s*[,)]', src_scan):
        cb = m.group(1)
        if cb in ('context', 'data', 'time', 'security_list', 'stock_list'):
            continue
        if cb not in callbacks:
            callbacks.append(cb)
    for cb in callbacks:
        if cb in handled or cb == 'initialize':
            continue
        handled.add(cb)
        out, changed, matched = _inject_one(out, cb)
        if not matched:
            converter.warnings.append(
                "D4-S7 #5: run_daily 回调 %s 未找到首参 context 的 def——跳过（fail-open）"
                % cb)
            continue
        target_seen = True
        if changed:
            _append_cov('run_daily_callback_capture_ctx')

    if not target_seen:
        converter.warnings.append(
            "D4-S7 #5: 生命周期/回调入口捕获未注入（无可注入的 context 首参目标）"
            "——钳制沿用 fail-open，QS_CASH_AVAIL_UNAVAILABLE 一次性告警不变")
    return out
