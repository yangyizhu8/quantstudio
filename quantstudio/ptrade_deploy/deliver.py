# -*- coding: utf-8 -*-
"""P6 交付段（对应设计文档 docs/ptrade-deploy-pipeline-design.md §5.2 P6 / §2 / §14）。

职责：
- 产物写入 `<输出根>/<策略目录名>/<strategy_id>_trade.py`（PD-0008：输出根缺省
  仓库根 `Demo_account_Real_account`，目录名可中文；旧 `output/deploy` 保留为
  显式可选值）；
- 转换报告 report.md（改写清单逐条 + 保真差异声明（按 execution.profile 生成对应
  声明文案）+ 门禁结果汇总）；
- runbook.md 模板（占位符化：模拟盘部署步骤 / 验收清单 / 实盘迁移清单 / 状态重建流程；
  券商/环境细节一律 {{占位符}}，公开仓不含实盘操作细节——批复修订①）；
- 敏感词扫描（可配置模式列表常量：常见券商名后缀 / 账号模式；命中 → 报告标注
  ROUTE-TO-TRADING，路由 trading 侧处置——§2.2 边界执行机制）。

确定性：产物文件内容禁止时间戳/绝对路径/随机数——报告与 runbook 同样不注入
时间戳，保证同一输入两次转换全部输出 SHA256 逐位一致（双端 parity 门禁基础，§7.3）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

#: 仓库根（deliver.py 位于 <repo>/quantstudio/ptrade_deploy/ → parents[2]）
REPO_ROOT = Path(__file__).resolve().parents[2]

#: 缺省输出根目录名（PD-0008 D3：仓库根下统一输出根，尊重用户口径）
DEFAULT_OUTPUT_ROOT_NAME = "Demo_account_Real_account"

#: 旧缺省（output/deploy）——保留为**显式可选值**（既有固件钉此值保零回归）
LEGACY_OUTPUT_ROOT = Path("output") / "deploy"

#: 兼容旧引用名（外部若 import OUTPUT_ROOT 仍可用）
OUTPUT_ROOT = LEGACY_OUTPUT_ROOT

#: 子目录名过滤（Windows 非法字符 + 控制符）；长度上限 40（PD-0008 条件②，防 MAX_PATH 260）
_UNSAFE_DIR_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_DIR_NAME_LEN = 40


def safe_dir_name(name: str, fallback: str = "strategy") -> str:
    """策略子目录名过滤：保留中文，剔除非法字符/控制符，长度 ≤ 40。"""
    cleaned = _UNSAFE_DIR_CHARS.sub("_", str(name or "")).strip().strip(".").strip()
    if not cleaned:
        cleaned = str(fallback or "strategy")
    return cleaned[:MAX_DIR_NAME_LEN]


def resolve_out_root(cfg, out_root=None) -> Path:
    """输出根解析：显式参数 > cfg.output.root > 缺省（仓库根 / Demo_account_Real_account）。

    相对路径一律按**仓库根**解析（与 cwd 无关，保证跨入口确定性）。
    """
    raw = out_root
    if raw is None:
        raw = getattr(getattr(cfg, "output", None), "root", "") or None
    base = Path(raw) if raw else (REPO_ROOT / DEFAULT_OUTPUT_ROOT_NAME)
    if not base.is_absolute():
        base = REPO_ROOT / base
    return base


def _archive_previous(out_dir: Path, keep_versions) -> None:
    """重转归档（PD-0008 D4）：``None``/缺省=不限份数；``0``=关闭归档；``N>0``=保留最近 N 份。

    归档目录用 ``vNNN`` 序号（不用时间戳）——保证同输入多次转换的目录结构可复跑、
    不污染产物/报告文本的确定性（§7.3 parity 基础）。

    序号与裁剪规则（老师第 39 轮裁定）：
      · 新序号 = **现存最大数字编号 + 1**（禁「第一个空号」——回填已删号码会
        使最新版落入最小名目录，随即被当最旧删除，致归档冻结）
      · 裁剪按**数字序**（``int(name[1:])``）而非字典序（``v1000`` 字典序小于 ``v999``）
      · 编号与裁剪**只识别合法版本目录** ``v\\d{3,}``；``_archive`` 缺失按空集合处理
    """
    if keep_versions == 0 or not out_dir.is_dir():
        return
    files = sorted(p for p in out_dir.iterdir() if p.is_file())
    if not files:
        return
    arch_root = out_dir / "_archive"

    # ---- 合法版本目录集合（缺失 ⇒ 空集合）----
    def _version_dirs() -> List[Path]:
        if not arch_root.is_dir():
            return []
        return [p for p in arch_root.iterdir()
                if p.is_dir() and re.fullmatch(r"v\d{3,}", p.name)]

    existing = _version_dirs()
    seq = max((int(p.name[1:]) for p in existing), default=0) + 1
    dest = arch_root / f"v{seq:03d}"
    dest.mkdir(parents=True, exist_ok=True)
    for path in files:
        path.replace(dest / path.name)
    if keep_versions is not None and keep_versions > 0:
        versions = sorted(_version_dirs(), key=lambda p: int(p.name[1:]))
        for old in versions[:-keep_versions]:
            for f in old.iterdir():
                f.unlink()
            old.rmdir()

#: 敏感词模式（§2.2：命中 → ROUTE-TO-TRADING 标注；列表常量便于扩展）
SENSITIVE_PATTERNS: Dict[str, str] = {
    "broker_names": (
        r"(国金|国泰君安|中信|华泰|招商|银河|广发|兴业|东方|光大|安信|方正|平安|"
        r"中泰|华鑫|恒泰|东兴|申万|海通|浙商|财通|长江|国盛|西南|东北|首创|渤海)"
        r"(证券|期货)"),
    "account_number": r"(资金账号|交易账号|股东账号|账号|账户)[:：=\s]*\d{6,}",
    "phone": r"\b1[3-9]\d{9}\b",
    "ip_addr": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
}

#: 保真差异声明（§6.2 映射表 + §14 风险声明；按 execution.profile 取用）
FIDELITY_BY_PROFILE: Dict[str, List[str]] = {
    "daily_eod_1450": [
        "信号仍取 D-1（E1 铁律：get_history(..., include=False)），信号口径与回测一致",
        "成交价由回测收盘价变为尾盘 14:50 实时价（执行时点差，§14.2）",
        "日线回测盘后运行+收盘撮合若直接映射交易盘后会变隔夜单——本档位以 14:50 执行规避（F8）",
    ],
    "daily_open_0931": [
        "信号仍取 D-1（E1 铁律：get_history(..., include=False)），信号口径与回测一致",
        "成交价由回测收盘价变为次日 09:31 开盘价（执行时点差，§14.2）",
        "隔夜跳空风险显式声明（F8：15:00 后下单成隔夜单次日 9:15 报送）",
    ],
    "minute_keep": [
        "频率语义一致（分钟档保持原 handle_data 生命周期，§6.2）",
        "撮合差仍声明：模拟撮合 vs 真实柜台盘口（不消除，声明式管理）",
    ],
}

#: 通用保真声明（所有档位附加，§14.1）
COMMON_FIDELITY = [
    "撮合语义差（回测撮合模型 vs 真实柜台盘口）与滑点模型差不因转换消除，按声明式管理（§14.1）",
    "PBOX 版本差异：契约表版本列注记（如 check_limit ≥ PBOXQT1.0V202202.01.038，§14.3）",
    "模拟盘与实盘同引擎同代码仅撮合不同，两端分开部署、文件空间独立（F9）",
]

_ROUTE_FLAG = "**ROUTE-TO-TRADING**"


@dataclass
class DeliverResult:
    """P6 输出：交付目录 + 工件路径 + 报告文本 + 敏感词命中。"""

    out_dir: str
    artifacts: Dict[str, str] = field(default_factory=dict)
    report_text: str = ""
    runbook_text: str = ""
    sensitive_hits: List[str] = field(default_factory=list)


# ---------------------------------------------------------------- 敏感词扫描 --

def scan_sensitive(text: str) -> List[str]:
    """按 SENSITIVE_PATTERNS 扫描文本；返回命中标注清单（含 ROUTE-TO-TRADING 路由标记）。"""
    hits: List[str] = []
    for kind, pattern in SENSITIVE_PATTERNS.items():
        for m in re.finditer(pattern, text):
            line_no = text.count("\n", 0, m.start()) + 1
            excerpt = text[m.start():m.end()]
            hits.append(f"{_ROUTE_FLAG} [{kind}] 行 {line_no}: {excerpt}")
            break  # 每类首个命中即标注（避免刷屏；完整定位由人工复查）
    return hits


# ---------------------------------------------------------------- 报告生成 --

def _edits_table(edits: List[Dict[str, str]]) -> List[str]:
    lines = ["| # | 类型 | 位置 | 说明 |", "|---|---|---|---|"]
    for i, e in enumerate(edits, start=1):
        detail = str(e.get("detail", "")).replace("|", "\\|")
        lines.append(f"| {i} | {e.get('kind', '')} | {e.get('location', '')} | {detail} |")
    if len(lines) == 2:
        lines.append("| - | - | - | 无改写 |")
    return lines


def build_report(cfg, profile: Dict[str, object], edits: List[Dict[str, str]],
                 equiv_result, gate_result, sensitive_hits: List[str]) -> str:
    """转换报告（改写清单逐条 + 保真差异声明 + 门禁结果汇总）。"""
    lines: List[str] = []
    lines.append(f"# PTrade 部署转换报告 —— {cfg.strategy_id}")
    lines.append("")
    lines.append("## 一、转换概况")
    lines.append("")
    lines.append(f"- 源策略: `{cfg.source}`")
    lines.append(f"- 执行档位: `{cfg.execution.profile}`（设计文档 §6.2 唯一语义决策点）")
    lines.append(f"- 频率画像: `{profile.get('frequency', 'unknown')}`"
                 f"（证据: {profile.get('frequency_evidence') or '无'}）")
    lines.append(f"- 生命周期函数: {', '.join(profile.get('lifecycle', [])) or '无'}")
    lines.append(f"- 股票池来源: {profile.get('universe', {}).get('source', 'none')}"
                 f"（{profile.get('universe', {}).get('detail', '')}）")
    lines.append(f"- 订单 API 家族: {', '.join(profile.get('order_apis', [])) or '无'}")
    lines.append(f"- 持久化: enabled={cfg.persistence.enabled}, "
                 f"state_file=`{cfg.persistence.state_file}`, "
                 f"save_points={list(cfg.persistence.save_points)}")
    lines.append(f"- 护栏: limit_price_explicit={cfg.guards.limit_price_explicit}, "
                 f"limit_up_down_block={cfg.guards.limit_up_down_block}, "
                 f"suspension_block={cfg.guards.suspension_block}, "
                 f"order_idempotency={cfg.guards.order_idempotency}, "
                 f"fundamentals_retry={cfg.guards.fundamentals_retry}")
    lines.append("")
    lines.append("## 二、改写清单（逐条，全部带机器可识别标记，设计文档 §5.4）")
    lines.append("")
    lines.extend(_edits_table(edits))
    lines.append("")
    lines.append("## 三、保真差异声明（声明式管理，不消除）")
    lines.append("")
    for note in FIDELITY_BY_PROFILE.get(cfg.execution.profile, []) + COMMON_FIDELITY:
        lines.append(f"- {note}")
    for note in cfg.report.fidelity_notes:
        lines.append(f"- （用户附加）{note}")
    lines.append("")
    lines.append("## 四、门禁结果汇总（P5，设计文档 §5.2）")
    lines.append("")
    lines.append("| 门禁 | 结果 | 说明 | 违规明细 |")
    lines.append("|---|---|---|---|")
    for c in gate_result.checks:
        detail = c.detail.replace("|", "\\|")
        findings = "<br>".join(f.replace("|", "\\|") for f in c.findings) or "-"
        lines.append(f"| {c.name} | {c.status} | {detail} | {findings} |")
    if gate_result.version_notes:
        lines.append("")
        lines.append("PBOX 版本注记（§14.3）：")
        for v in gate_result.version_notes:
            lines.append(f"- {v}")
    if gate_result.unknown_apis:
        lines.append("")
        lines.append("契约表外未知 API（需人工确认）：")
        for u in gate_result.unknown_apis:
            lines.append(f"- {u}")
    lines.append("")
    lines.append(f"等价验证（P4）: {'PASS（白名单外 diff=0）' if equiv_result.passed else 'FAIL'}")
    lines.append("")
    lines.append("## 五、敏感词扫描（§2.2 边界执行机制）")
    lines.append("")
    if sensitive_hits:
        for h in sensitive_hits:
            lines.append(f"- {h}")
        lines.append("")
        lines.append("⚠ 命中敏感词：本报告与相关材料 **路由 QuantStudio-trading 侧处置**，"
                     "不得进入公开仓。")
    else:
        lines.append("- 未命中（券商名/账号/手机号/IP 模式均无）")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- runbook 模板 --

def build_runbook(cfg) -> str:
    """runbook 模板：策略级事实直填，环境级细节一律 {{占位符}}（批复修订①）。"""
    product_file = f"{cfg.strategy_id}_trade.py"
    return f"""# 部署 runbook —— {cfg.strategy_id}（占位符模板）

> 策略级事实直填；`{{{{占位符}}}}` 为环境细节，由部署人在 trading 侧填写，
> 公开仓不含实盘操作细节（设计文档 §2）。

## 一、模拟盘部署步骤

1. 将产物 `{product_file}` 上传至 PTrade 模拟盘策略区（{{{{券商客户端入口}}}}）。
2. 确认运行环境 PBOX 版本满足契约表注记（{{{{实际版本}}}}）。
3. 首启前确认研究根目录可写（状态文件 `{cfg.persistence.state_file}` 落在研究根目录下，
   由产物运行时 `get_research_path()` 取根目录拼接；部分券商禁止代码内出现目录字面量，PD-0015）
   （首启无状态文件将自动回退默认状态并告警，属预期行为）。
4. 选择执行档位对应的运行时段核对（档位 `{cfg.execution.profile}`）。
5. 启动策略并观察首日日志（护栏拦截/持久化告警均在 log 输出）。

## 二、模拟盘验收清单

- [ ] initialize 正常完成（无异常日志）
- [ ] 定时任务按档位触发（{cfg.execution.profile}）
- [ ] 下单前护栏检查生效（停牌/涨跌停/幂等日志可见）
- [ ] after_trading_end 后状态文件存在且可 pickle.load
- [ ] 重启策略：g 状态经框架自动持久化 + 显式落盘双层恢复（版本校验日志）
- [ ] 连续 {{{{验收交易日数}}}} 个交易日无未解释的差异

## 三、实盘迁移清单

- [ ] 模拟盘验收全部通过
- [ ] 实盘端重新部署同一份产物代码（F9：同引擎同代码，仅撮合不同；两端文件空间独立）
- [ ] 实盘账户/费率核对（{{{{实盘账户信息}}}}——不入公开仓）
- [ ] 首日小资金验证成交回报与预期一致

## 四、状态重建流程（§14.4）

> 禁止直接搬用模拟盘状态文件（F9：两端文件空间独立）。

1. 实盘首启以柜台持仓对账重建状态：`get_position`/`get_positions` 与
   `get_orders` 核对，不一致以柜台为准（F8：账户数据 6 秒同步，柜台为真相源）。
2. `g.state` 持久化版本校验失败时自动回退默认状态并 log.warning——按需人工修正。
3. 重建后手动触发一次落盘（等待 after_trading_end 或按 save_points 配置）。

## 五、闸门认证件 `{product_file}.gen.json`（PD-2026-0019 IMPORT-FRESHNESS）

- **是什么**：本策略第一跳转换（`qs-compile import`）的**生成时刻戳认证件**，与产物同名旁挂
  （含 `strategy_id` / `product` / `gen_ts`）。**不参与策略运行，产物代码零依赖**。
- **用途**：`qs-compile deploy` 前置闸门读其 `gen_ts` 与第一跳源码 mtime 比对——若产物早于源码，
  即判「假重转」（产物看似全新、内核陈旧）并**拒绝部署**。随交付包同行＝该产物的闸门认证凭证。
- **可删性**：**可安全删除**。删后策略照常运行；仅使该产物退化为 legacy 形态——闸门对其
  只提示、不再认证。**重转 deploy 前请勿删**，否则失去「底材是否新鲜」的把关。
- **确定性边界**：`gen_ts` 随生成时刻变化，故本文件**不参与**交付包确定性比对；
  交付包的逐位确定性以 `{product_file}` 本体为准（产物本体禁时间戳，见 deliver 模块纪律）。
"""


# ---------------------------------------------------------------- 主入口 --

def deliver(product_text: str, edits: List[Dict[str, str]], equiv_result,
            gate_result, cfg, profile: Dict[str, object],
            out_root: Optional[Path] = None) -> DeliverResult:
    """P6 交付：产物/报告/runbook 落盘 + 敏感词扫描路由标注。

    PD-0008：输出根与子目录名由 ``cfg.output`` 决定（缺省「仓库根 /
    Demo_account_Real_account」；``dir_name`` 可中文）；重转按 ``keep_versions``
    归档上一版（D4），主位恒为最新。
    """
    base = resolve_out_root(cfg, out_root)
    output_cfg = getattr(cfg, "output", None)
    dir_name = safe_dir_name(getattr(output_cfg, "dir_name", "") or cfg.strategy_id,
                             fallback=cfg.strategy_id or "strategy")
    out_dir = base / dir_name
    _archive_previous(out_dir, getattr(output_cfg, "keep_versions", None))
    out_dir.mkdir(parents=True, exist_ok=True)

    product_path = out_dir / f"{cfg.strategy_id}_trade.py"
    report_path = out_dir / "report.md"
    runbook_path = out_dir / "runbook.md"

    sensitive_hits = scan_sensitive(product_text)

    report_text = build_report(cfg, profile, edits, equiv_result, gate_result,
                               sensitive_hits)
    runbook_text = build_runbook(cfg)

    product_path.write_text(product_text, encoding="utf-8", newline="\n")
    report_path.write_text(report_text, encoding="utf-8", newline="\n")
    runbook_path.write_text(runbook_text, encoding="utf-8", newline="\n")

    # PD-2026-0019：把第一跳产物的旁挂 GEN 认证件纳入交付包（闸门认证组成部分）。
    # 用途：deploy 前置 IMPORT-FRESHNESS 读其 gen_ts 判「假重转」。
    # 可删：删后策略照常运行，仅使产物退化为 legacy（闸门只提示、不再认证）。
    # 注：**不**写入 artifacts 契约（避免新增产物键造成下游契约漂移），仅随包落盘 + runbook 说明；
    #     含 gen_ts 时间戳 ⇒ 不参与交付包确定性比对（确定性以产物本体为准）。
    _gen_src = Path(str(getattr(cfg, "source", "") or "") + ".gen.json")
    if _gen_src.is_file():
        (out_dir / f"{cfg.strategy_id}_trade.py.gen.json").write_text(
            _gen_src.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")

    return DeliverResult(
        out_dir=str(out_dir),
        artifacts={
            "product": str(product_path),
            "report": str(report_path),
            "runbook": str(runbook_path),
        },
        report_text=report_text,
        runbook_text=runbook_text,
        sensitive_hits=sensitive_hits,
    )
