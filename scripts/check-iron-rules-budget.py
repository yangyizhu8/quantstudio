#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""铁律预算门。预算、按登记归档及常驻保护、正反向索引四查，失败返回 1。
独立运行 python scripts/check-iron-rules-budget.py --verbose。推送前同样执行。
"""
import re
import sys
from pathlib import Path

from check_iron_rules_archive import inspect_archive, visible_lines

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

REPO = Path(__file__).resolve().parent.parent
AGENTS = REPO / "AGENTS.md"
CLAUDE = REPO / "CLAUDE.md"
IRON_DIR = REPO / "knowledge" / "iron-rules"
GLOBAL = Path.home() / ".dsh" / "AGENTS.md"

LIMIT_AGENTS = 32_000   # 本仓 AGENTS.md 上限（方案 §二；2026-11-22 v2.4 收紧：Codex agents_md.load max_total=32,768 实证截断，尾部铁律不可见=失效，故线内收至 32,000 留 768B 余量）
LIMIT_CHAIN = 60_000    # 链合计 FAIL 线（方案 §四判据 1）
WARN_GLOBAL = 20_000    # 全局告警线（2026-10-25 用户补强条件 2；WARN 不拦截）
FRAMEWORK_OVERHEAD = 500  # 框架自身注入开销（方案 §二账目），仅作展示，不并入 FAIL 判定

# 关键词登记表（每条 ≥3）；初始盘点来源见文件头。
RULES = {
    "01-六步流水线":          ["六步流水线", "双仓库推送", "用户确认", "docs/*-design.md"],
    "02-性能优化纯等价":      ["纯性能优化", "黄金结果", "语义完全等价", "撮合价格"],
    "03-写前快照":            ["写前快照", "回退点", "stash create", "stash store"],
    "04-策略生成默认skill":   ["quantstudio-strategy-compiler", "get_etf_list_local", "ETF_POOL_STATIC"],
    "05-MCP进度报告":         ["实时进度报告.md", "唯一权威进度档案", "待需完成"],
    "06-Rust先查教程":        ["rust教程", "104 个编号", "校准语法"],
    "07-全链路修复限框架层":  ["零改动", "修一送一", "重转", "CANSLIM"],
    "08-框架问题立即解决":    ["登记挂账", "BLOCKED(外部依赖", "关单标准", "立即解决"],
    "09-总调度三件套":        ["三件套", "总日历", "彻底闭环清单", "技术债清单"],
    "10-共享核心文件提交":    ["source_import.py", "check_fund_matrix", "wrapper_hash", "qmt_wrapper_hash"],
    "11-客户密钥对":          ["ssh-keygen", "id_ed25519", "客户密钥对", "Read-only"],
    "12-客户长期运维":        ["修复完成通知", "归因分析", "案例归档", "派单"],
    "13-日历双向同步":        ["日历同步段", "回执", "对账点"],
    "14-主仓同步trading":     ["同步门", "check-drift", "origin/main"],
    "15-审核回复分序":        ["裁定事项", "按会话分块", "回复分序"],
    "16-平台代码先查文档":    ["dict_thinktrader_net", "joinquant_help_api", "ptradeapi"],
    "17-E1日线includeFalse":  ["include=False", "NO-LOOKAHEAD-INCLUDE", "match_price_mode"],
    "18-纯增益审计":          ["三型判定", "纯恢复型", "数据修正型", "新增检测型"],
    "19-daemon占用纪律":      ["受控窗", "声明占用", "daemon", "误杀"],
    "20-三端框架层对齐":      ["QuantStudioHybrid", "逐位一致", "保温"],
    "21-知识反哺留痕":        ["知识反哺检索留痕", "grep-able", "例外亦须留痕", "Plan-Mode"],
    "22-知识反哺R1R4":        ["kb_draft.py", "validate_record", "本轮沉淀", "kb-info.yaml"],
    "23-WAL残留处置":         ["check_wal", "CHECKPOINT", "256MB", "duckdb"],
    "24-schema指纹加列":      ["partial_or_mixed", "verify_fingerprint", "SCHEMA_VERSION", "detect_schema_status"],
    "25-上游可变因子判据":    ["结构化版本差", "fund_adj", "fail-closed", "数据损坏"],
    "26-移植执审两席制":      ["执审两席制", "层 0 前置", "正本锚定", "分歧双呈"],
    "27-逐会话审核同步输出":  ["同步输出", "逐会话独立成块", "继续待命", "四要素"],
    "28-多会话裁定批量呈报":  ["合并裁定包", "批量呈报", "decision_key", "批量下发"],
    "29-审核轮派发零遗漏":    ["派单前核对", "上轮未送达", "AWAITING_USER_GATE", "prev_event_sha"],
    "30-数据管线SDD契约":      ["26-SDD", "数据管线SDD契约", "SPEC-GOV-001", "五步SDD变更流"],
}

# 常驻检查按同一可见行匹配。仅用于发现关键条款缺失，语义变更仍须独立审核。
ROOT_GUARDS = {
    "任务分域": ("治理会话", "干净的操作会话"),
    "审批顺序": ("独立审核", "未过禁实施", "绝不擅自提交/推送", "用户明确确认"),
    "写前保护": ("脏树禁", "git stash create", "禁盲回退"),
    "提交范围": ("必须声明本会话路径白名单", "STAGED_SCOPE_ALLOW", ".session-scope.txt", "禁写", "未声明=必拒"),
    "框架修复": ("具体策略源码", "零改动"),
    "根因": ("根因未证实不得动手",),
    "同步交集": ("入站路径∩在途路径=∅", "清单快照留痕"),
    "裁定": ("先且仅呈现裁定事项", "不随件给任何会话工作指示"),
    "派单": ("未发原号携带", "机检不过不出回复"),
    "进程占用": ("先在会话群/信箱声明占用", "避让不接管"),
    "知识入口": ("## 【铁律】知识反哺 R1/R4",),
    "WAL": ("运行期间禁 CHECKPOINT", "禁手工删除"),
    "指纹": ("reject_extra=True", "六件套同 commit 缺一不得执行"),
    "按需读取": ("行动前逐项读对应全文", "不放宽限制"),
    "数据管线": ("修订 26-SDD", "获用户批准", "再改代码与测试"),
    "日线信号": ("日线信号用 D-1", "禁日线 include=True", "当日快照只限"),
    "三端激活": ("保温态无同步义务", "触发后呈用户裁定"),
    "移植两席": ("移植双登记", "节点 22 唯一上游是审核席", "层闸门必报"),
    "客户保密": ("外发须确认", "私钥禁入仓", "禁在聊天输出"),
}


def main() -> int:
    fails, warns = [], []
    # ---------- ① 预算查 ----------
    agents_b = AGENTS.read_bytes()
    agents_len = len(agents_b)
    if agents_len > LIMIT_AGENTS:
        fails.append(f"① 预算查 FAIL：AGENTS.md = {agents_len:,} B > {LIMIT_AGENTS:,} B")
    claude_len = len(CLAUDE.read_bytes()) if CLAUDE.exists() else 0
    chain_parts = [f"本仓 {agents_len:,}"]
    if GLOBAL.exists():
        g_len = len(GLOBAL.read_bytes())
        chain = g_len + agents_len + claude_len
        chain_parts.insert(0, f"全局 {g_len:,}")
        if g_len > WARN_GLOBAL:
            warns.append(f"① 预算查 WARN：DSH 全局 ~/.dsh/AGENTS.md = {g_len:,} B > 告警线 {WARN_GLOBAL:,} B"
                         f"（补强条件 2：防一头瘦身一头膨胀；本 WARN 不拦截，但须当周期处置）")
    else:
        g_len = None
        chain = agents_len + claude_len
        warns.append("① 预算查 NOTE：DSH 全局 ~/.dsh/AGENTS.md 不存在（客户机/他机），链合计按 本仓+CLAUDE 计")
    if claude_len:
        chain_parts.append(f"CLAUDE {claude_len:,}")
    if chain > LIMIT_CHAIN:
        fails.append(f"① 预算查 FAIL：链合计({'+'.join(chain_parts)}) = {chain:,} B > {LIMIT_CHAIN:,} B")

    # ---------- ② 覆盖查 ----------
    agents_text = agents_b.decode("utf-8-sig")
    lines = [line for line in visible_lines(agents_text) if not line.startswith("|")]
    for label, terms in ROOT_GUARDS.items():
        if not any(all(term in line for term in terms) for line in lines):
            fails.append(f"② 常驻约束缺失或改变：{label}，请核对根文件正文及对应审核记录")
    inspection = inspect_archive(agents_text, IRON_DIR)
    fails.extend("② " + msg for msg in inspection["fails"])
    archive_files = sorted(IRON_DIR.glob("*.md"))
    for rid, kws in RULES.items():
        path = IRON_DIR / (rid + ".md")
        if not path.is_file() or path.is_symlink():
            continue  # 登记对账与归档检查分别报告缺件和非法指针
        body = path.read_text(encoding="utf-8-sig")
        missing = [kw for kw in kws if kw not in body]
        if missing:
            fails.append(f"② {rid} 自身归档缺少：{'、'.join(missing)}")
    # 登记表 ↔ 归档目录 双向对账：登记 id 无归档文件 = FAIL；归档文件未登记 = FAIL（孤儿另见④）
    arc_names = {p.stem for p in archive_files}
    for rid in RULES:
        if rid not in arc_names:
            fails.append(f"② 覆盖查 FAIL：登记规则 {rid} 在 knowledge/iron-rules/ 无归档文件")
    for name in sorted(arc_names - set(RULES)):
        fails.append(f"② 覆盖查 FAIL：归档文件 {name}.md 未在 RULES 登记表登记（先补盘点表关键词再提交）")

    # ---------- ③ 指针查 ----------
    pointers = sorted(set(re.findall(r"knowledge/iron-rules/[^\s`|)）\]]+?\.md", agents_text)))
    bad_ptr = [p for p in pointers if not (REPO / p).is_file()]
    if bad_ptr:
        fails.append("③ 指针查 FAIL（指针目标缺失）：" + "；".join(bad_ptr))
    if not pointers:
        fails.append("③ 指针查 FAIL：AGENTS.md 中未发现任何 knowledge/iron-rules/ 指针（索引表被删？）")

    # ---------- ④ 反向指针查（2026-10-25 补强条件 1）----------
    orphans = [p.name for p in archive_files if p.name not in agents_text]
    if orphans:
        fails.append("④ 反向指针查 FAIL（孤儿归档，未被 AGENTS.md 索引表引用）：" + "；".join(orphans))

    # ---------- 汇总 ----------
    kw_total = sum(len(v) for v in RULES.values())
    detail = [
        f"[iron-rules-budget] ① 预算查：本仓 AGENTS.md {agents_len:,} B（≤{LIMIT_AGENTS:,}）；"
        f"DSH 链合计 {chain:,} B（≤{LIMIT_CHAIN:,}，构成：{'+'.join(chain_parts)}"
        f"；另估框架开销 ~{FRAMEWORK_OVERHEAD} B）",
        f"[iron-rules-budget] ② 覆盖查：{len(RULES)} 条规则 × {kw_total} 个关键词逐件命中，常驻 {len(ROOT_GUARDS)} 项"
        f"；归档 {len(archive_files)} 件与登记表双向对账一致",
        f"[iron-rules-budget] ③ 指针查：AGENTS.md 内 {len(pointers)} 个指针目标全部存在",
        f"[iron-rules-budget] ④ 反向指针查：{len(archive_files)} 件归档全部被 AGENTS.md 引用（孤儿 0）",
    ]
    for w in warns:
        print(f"[iron-rules-budget] {w}")
    if fails:
        print("[iron-rules-budget] ==== FAIL 明细 ====")
        for f_ in fails:
            print(f"[iron-rules-budget] {f_}")
        print("[iron-rules-budget] RESULT: FAIL（修复后再推送；见 docs/agent-rules-b-design.md）")
        return 1
    # 成功：一行摘要（明细可用 --verbose 查看）
    if "--verbose" in sys.argv or "-v" in sys.argv:
        for d in detail:
            print(d)
    chain_desc = f"{chain:,} B"
    print(f"[iron-rules-budget] PASS 四查全绿：AGENTS.md {agents_len:,} B / 链 {chain_desc} / "
          f"{len(RULES)} 条×{kw_total} 词命中 / 指针 {len(pointers)} 双向闭合 / 孤儿 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
