```json
{
  "card_schema_version": 1,
  "card_id": "N2-SENTINEL-DAILY",
  "card_kind": "mainline",
  "revision": 1,
  "supersedes": null,
  "change_reason": "首版候选卡。依据 round34 统一原文（uniform-instruction.md，2329 B / sha256 759c5ae8c8a58abf8348fe2842a527c37e3376619c5089e55c755288414ffa1a）建卡。本席经实测确认有独立主线：每日 20:30 哨兵六步巡检自 11-17 起连续 9 天，每次以 docs/evidence/daemon-supply-risk-20261116.md 增量续写（73/117/144 insertions，blob 由 258737f8 演进至 5454db93）；11-26 起 git 零提交、断档 4 天；11-25 件内三项框架级缺陷与 1.4 线 EOL expired 均未闭环。卡在总调度审核登记前为候选，不改变现行任何指示、权限或图态。",
  "owner": {
    "node": "节点2｜客户运维会话1"
  },
  "collaborators": [],
  "reviewer": "ZCode 独立复核；Codex 总调度采纳",
  "line_ref": "G9-SENTINEL",
  "permission_level": "L1",
  "artifact": {
    "path": "docs/evidence/daemon-supply-risk-20261116.md",
    "version": "20261125-2034",
    "sha256": "738b30ebb042f02eca5f1e323c160ab7852030c5d83cdbcdeea9b1da52d39970"
  },
  "pending": [
    {
      "pointer": "/steps/0",
      "missing": "11-26/11-27/11-28 三日哨兵六步缺失原因未知：是守护未触发、会话未调度、还是执行但未落盘。daemon 侧到 11-25 仍常驻（rc=0x800710E0 实例已在运行），故非 daemon 停止所致。需三日调度记录与守护触发回执。",
      "request_from": "总调度（Codex）"
    },
    {
      "pointer": "/root_cause/statement",
      "missing": "分钟表 success_count=74 假绿灯的代码级根因未定位：写入路径为何把 0 rows (skip) 计为 success。建卡轮禁止改码与代码检索，故 root_cause.status 记为假设。",
      "request_from": "本席下轮自查（无需外部）"
    },
    {
      "pointer": "/blockers/0",
      "missing": "duckdb 1.4 线 EOL 复核的 owner 已连续 8 天未知；提醒件 docs/evidence/eol-review-reminder.md（872 B / sha256 1d4296fbf2803532e31ae93e4dd82a6acff39aaac3e7a10d37fddf564c314f63）status 仍为 open。按 specs/002-duckdb-1.5-upgrade/spec.md#FR-010 须由总调度指定 owner。",
      "request_from": "总调度（Codex）"
    },
    {
      "pointer": "/card_id",
      "missing": "card_id 取 N2-SENTINEL-DAILY 系自拟语义名，是否须改用 task-registry 中的正式线号（如 M4.T041 形式）未裁。",
      "request_from": "总调度（Codex）"
    },
    {
      "pointer": "/steps/4",
      "missing": "F-1 若确认为代码缺陷，修复属 L2（改框架层写入器 success 判定），须另立子卡并取用户⑤明示授权；本卡 permission_level 仅 L1，不含改码。",
      "request_from": "用户（经总调度呈裁）"
    }
  ],
  "symptom": "每日 20:30 哨兵六步巡检线自 11-17 起连续运行 9 天，11-26 起中断 4 天（截至 2026-11-29 03:26+08:00 无 git 提交，亦无哨兵落盘件）；中断前最后一份（11-25）自报三项框架级缺陷未闭环，其中 F-1「分钟表任务计为 success 但实际写入 0 rows (skip)」致 success_count=74 为假绿灯——stock_minutes 11-25 批次 658/658 全 skip、etf_minutes 288/288 全 skip；同时 duckdb 1.4 线已 expired 第 11 天、复核 owner 未知第 8 天、gate 未解除。",
  "impact_scope": "仅本席巡检线与只读观测面：账本续写、哨兵六步读数采集、只读库查询。不触及库写入（无 DML/回填）、daemon 停启接管、schema 变更、生产链路、他线产物、图态文件。F-1 代码修复不在本卡执行范围。",
  "trigger": "round34 派块 N2.R34.task-card-draft（block_id 0bf8e08e775fc3e6，ACTIONABLE，basis = uniform-instruction.md）；同时 11-26 起 4 日断档本身构成该主线异常信号，须在卡内登记为待归因项。",
  "modules": [
    "哨兵六步巡检流程（每日 20:30 固定轮）",
    "docs/evidence/daemon-supply-risk-20261116.md（累计观测账本）",
    "scripts/check_duckdb_eol_guard.py（EOL 守护，提醒件产出方）",
    "scripts/check_daemon_alive.ps1（daemon 存活观测）",
    "data/quantstudio.db 只读（分钟表 skip 计数、qfq_aux blocked 计数）",
    "data/logs/daemon.log 与 daemon stderr 日件（日志观测面）",
    "Windows 计划任务 QS_DaemonForever（调度器 rc 观测）"
  ],
  "findings": [
    {
      "statement": "哨兵主线确实存在且连续运行 9 天：11-17 至 11-25 共 9 笔哨兵提交，账本为增量续写而非空提交（每次 --stat 显示 73/117/144 insertions，blob 由 258737f8 演进至 5454db93）。",
      "evidence": [
        {
          "type": "query",
          "source": "git 主仓 main",
          "query": "git log -30 --format='%h|%ad|%s' --date=format:'%Y-%m-%d %H:%M' | grep 哨兵",
          "observed_at": "2026-11-29T03:26:00+08:00",
          "input_watermark": "HEAD=ab305760",
          "result": "命中 9 笔：cca545a2(11-17 20:32)/bb7f78e4(11-18 20:31)/33d7b11c(11-19 20:34)/589b1996(11-20 20:31)/99650f4d(11-21 20:31)/d1f5314b(11-22 20:33)/b0490636(11-23 20:33)/2901b08b(11-24 20:32)/ab305760(11-25 20:34)"
        },
        {
          "type": "query",
          "source": "git 主仓 main",
          "query": "git rev-parse '589b1996:docs/evidence/daemon-supply-risk-20261116.md' 与 'ab305760:...' 对比",
          "observed_at": "2026-11-29T03:30:00+08:00",
          "input_watermark": "HEAD=ab305760",
          "result": "11-20 blob=258737f8a286f9578ed65b71e90368ec71dcf2be；11-25 blob=5454db937f7f58b7dd1a8861b9c294a605d84e7d；两者不同 ⇒ 非重复提交"
        }
      ]
    },
    {
      "statement": "11-26 起断档 4 天：git log --since='2026-11-25 21:00' 返回空，且 docs/evidence 下 11-26 起无任何哨兵类新文件。",
      "evidence": [
        {
          "type": "query",
          "source": "git 主仓 main",
          "query": "git log --since='2026-11-25 21:00' --format='%h|%ad|%an|%s' --date=format:'%Y-%m-%d %H:%M'",
          "observed_at": "2026-11-29T03:26:00+08:00",
          "input_watermark": "HEAD=ab305760",
          "result": "返回空 ⇒ 11-26 至 11-29 无任何提交"
        },
        {
          "type": "query",
          "source": "文件系统 docs/evidence",
          "query": "Get-ChildItem docs/evidence -File | Where-Object LastWriteTime -ge 2026-11-26",
          "observed_at": "2026-11-29T03:28:00+08:00",
          "input_watermark": "目录 mtime=2026-11-28 20:31",
          "result": "仅 3 件与哨兵无关：eol-review-reminder.md(11-28 20:31)、ops-warn-log-20261113.md(11-27 23:46)、a4-freeze-receipt-node1-20261122.json(11-27 21:30)"
        }
      ]
    },
    {
      "statement": "断档不是 daemon 停止所致：11-25 读数显示 QS_DaemonForever NextRun=11/26 00:30、LastRun=11/25 18:30:02、rc=2147946720(0x800710E0 REQUEST_REFUSED 实例已在运行)，符合常驻预期。",
      "evidence": [
        {
          "type": "file",
          "path": "docs/evidence/daemon-supply-risk-20261116.md",
          "sha256": "738b30ebb042f02eca5f1e323c160ab7852030c5d83cdbcdeea9b1da52d39970",
          "locator": "§39.7 调度器表"
        }
      ]
    },
    {
      "statement": "F-1 假绿灯未闭环：stock_minutes 11-25 批次 658/658 全为 0 rows (skip)、etf_minutes 288/288 全 skip，而 success_count=74。",
      "evidence": [
        {
          "type": "file",
          "path": "docs/evidence/daemon-supply-risk-20261116.md",
          "sha256": "738b30ebb042f02eca5f1e323c160ab7852030c5d83cdbcdeea9b1da52d39970",
          "locator": "§39.8 表 F-1 行"
        }
      ]
    },
    {
      "statement": "duckdb 1.4 线 EOL 已过期未复核：提醒件 status=open，EOL 2026-11-17，owner 未知第 8 天，gate 未解除。",
      "evidence": [
        {
          "type": "file",
          "path": "docs/evidence/eol-review-reminder.md",
          "sha256": "1d4296fbf2803532e31ae93e4dd82a6acff39aaac3e7a10d37fddf564c314f63",
          "locator": "front-matter status: open 与版本线表 1.4 行"
        }
      ]
    }
  ],
  "goal": {
    "verifiable_result": "恢复哨兵六步每日 20:30 连续运行，并对 F-1 假绿灯与 1.4 线 EOL 两项未闭环各自给出可核结论或明确交接，使本线巡检账本重回每日一记、逐日可追溯状态。",
    "acceptance": [
      {
        "metric": "哨兵日次连续性",
        "source": "git log（docs/evidence/daemon-supply-risk-20261116.md 的每日提交）",
        "threshold": "连续 5 个自然日均有一次提交且该次 insertions >= 1；缺任一日即未达标",
        "window": "2026-11-29 ~ 2026-12-04"
      },
      {
        "metric": "账本六步齐全度",
        "source": "每个哨兵日次账本段落的六步小标题（daemon/调度器/分钟表/qfq_aux/EOL/日志）",
        "threshold": "六步小标题均出现；缺步记未达标",
        "window": "2026-11-29 ~ 2026-12-04"
      },
      {
        "metric": "F-1 归因完成度",
        "source": "docs/evidence 下 F-1 证据件是否含 文件:行号 或三条以上反证",
        "threshold": "二选一达成（落点明确 / 反证充分）",
        "window": "2026-11-29 ~ 2026-12-06"
      },
      {
        "metric": "EOL 提醒件状态有据变更",
        "source": "docs/evidence/eol-review-reminder.md 的 status 字段与变更依据件",
        "threshold": "status 由 open 变为非 open，且伴随复核结论或书面接受风险记录",
        "window": "2026-11-29 ~ 2026-12-15"
      }
    ],
    "out_of_scope": [
      "不修 F-1 代码本身（须另立 L2 子卡并取用户授权）",
      "不动 daemon 生命周期（停/启/接管一律按其占用纪律另声明）",
      "不做任何库写入、回填、schema 变更",
      "不处理他线产物与图态文件",
      "不承诺恢复 11-26/11-27/11-28 三日缺失数据（无法回溯采集，只做归因）"
    ],
    "entry_evidence": {
      "criterion": "建卡依据与本席主线存在性均已取证：派块文件在位、9 笔哨兵提交与账本 blob 演进已实测。",
      "evidence": [
        {
          "type": "file",
          "path": "docs/handoff/dispatch-rule29-20261129-round34/uniform-instruction.md",
          "sha256": "759c5ae8c8a58abf8348fe2842a527c37e3376619c5089e55c755288414ffa1a",
          "locator": "全文"
        },
        {
          "type": "query",
          "source": "git 主仓 main",
          "query": "git show --stat ab305760 2901b08b b0490636",
          "observed_at": "2026-11-29T03:31:00+08:00",
          "input_watermark": "HEAD=ab305760",
          "result": "三次均为 1 file changed，insertions 分别为 144/117/73，均指向 daemon-supply-risk-20261116.md"
        }
      ]
    },
    "closure_evidence": {
      "criterion": "闭环时须有：连续 5 日账本提交记录；F-1 落点或反证证据件；EOL status 变更件。",
      "evidence": []
    }
  },
  "root_cause": {
    "status": "假设",
    "statement": "一处根因已定位、三处未证。已定位（11-25 件自记）：F-2 采集轮次空转重入（11-24 单日 23 次、每轮 32 秒、scheduled_date 恒不推进），N-1/N-2 与之同源。未证（一）：F-1 假绿灯疑似写入器 success 判定只看任务返回值而非实际写入行数，0 rows (skip) 被归入成功分支——建卡轮未做代码检索，属待证假设。未证（二）：F-3 日志观测面退化（daemon.log 无日期前缀、stderr 文件名日期与内容不一致）。未证（三）：11-26 起 4 日断档原因未知，候选为守护未触发／会话未调度／执行未落盘／被执行方误删，四者均未证；已排除 daemon 停止。另有 N-3：qfq_aux.db 增长 239MB 但 11-25 仍 120 条全 blocked，aux 写入与重锚成功解耦，未闭环。",
    "evidence": [
      {
        "type": "file",
        "path": "docs/evidence/daemon-supply-risk-20261116.md",
        "sha256": "738b30ebb042f02eca5f1e323c160ab7852030c5d83cdbcdeea9b1da52d39970",
        "locator": "§39.8 与 §39.9"
      }
    ]
  },
  "steps": [
    {
      "id": "S1",
      "action": "取证归因：向总调度索取 11-26/11-27/11-28 三日的调度记录与守护触发回执（QS_DaemonForever 计划任务日志、守护脚本输出），判定四日断档属未调度／调度了但失败／执行了但未落盘三者中的哪一种。",
      "counts_toward_D": true,
      "depends_on": [],
      "permission_level": "L0",
      "decision_keys": null,
      "authorization_refs": [],
      "evidence": [],
      "status": "waiting",
      "next_observable": "总调度回执（含三日调度明细）落盘于 docs/handoff/；或明确回复无可提供记录。"
    },
    {
      "id": "S2",
      "action": "恢复哨兵六步：在下一个 20:30 轮按既有六步口径采集读数并增量续写账本（仅尾部追加、不改前文），落盘后以精确文件清单提交。",
      "counts_toward_D": true,
      "depends_on": ["S1"],
      "permission_level": "L1",
      "decision_keys": null,
      "authorization_refs": [],
      "evidence": [],
      "status": "planned",
      "next_observable": "账本新增一日段落且 git 有对应提交；git log --since 该日可见。"
    },
    {
      "id": "S3",
      "action": "F-1 代码级归因（只读）：检索 quantstudio/pipeline 下分钟表写入路径，定位把 0 rows (skip) 计为 success 的判定分支，产出 文件:行号 与反证测试思路；不修改任何代码。",
      "counts_toward_D": true,
      "depends_on": [],
      "permission_level": "L1",
      "decision_keys": null,
      "authorization_refs": [],
      "evidence": [],
      "status": "planned",
      "next_observable": "证据件出现 F-1 落点（文件:行号）条目，或书面判定非代码缺陷并附三条以上反证。"
    },
    {
      "id": "S4",
      "action": "EOL 线跟进：向总调度索取 1.4 线复核 owner 指定结果；若已指定，按 FR-010 推进复核或在书面接受风险后更新提醒件 status；本步不自行改 status。",
      "counts_toward_D": true,
      "depends_on": [],
      "permission_level": "L1",
      "decision_keys": null,
      "authorization_refs": [],
      "evidence": [],
      "status": "waiting",
      "next_observable": "总调度指定 owner 的回执；或 eol-review-reminder.md 的 status 发生有据变更。"
    },
    {
      "id": "S5",
      "action": "F-1 修复（本卡边界外）：若 S3 确认为代码缺陷，须另立 L2 子卡并取用户⑤明示授权后方可改码；本步仅登记为本卡边界外，不计入本卡进度。",
      "counts_toward_D": false,
      "depends_on": ["S3"],
      "permission_level": "L2",
      "decision_keys": null,
      "authorization_refs": [],
      "evidence": [],
      "status": "waiting",
      "next_observable": "出现独立的 L2 子卡，或用户明示暂不修。"
    }
  ],
  "rollback": {
    "point": null,
    "condition": "全部步骤只读或纯追加：账本仅尾部追加不改前文，提交用精确文件清单 add（禁 git add -A）。若某日落盘有误，以 git revert 单笔回退该次提交；若不慎沾染他线文件，按铁律 03 建 stash/patch 回退点后定向处理，不改历史。当前无待回退改动，故 point 记 null。",
    "verified_at": null
  },
  "convergence": [
    {
      "metric": "哨兵日次连续性",
      "signal_source": "git log 账本提交记录",
      "reproduction_case": "每日 20:30 轮后执行 git log --since='<当日>' -- docs/evidence/daemon-supply-risk-20261116.md 应命中 1 笔",
      "pass_condition": "连续 5 日各有 1 笔且 --stat insertions >= 1",
      "start": "2026-11-29",
      "end": "2026-12-04"
    },
    {
      "metric": "F-1 归因完成度",
      "signal_source": "docs/evidence 下 F-1 证据件",
      "reproduction_case": "对同一分钟表批次重跑写入路径，观察 skip 行是否仍被计入 success_count",
      "pass_condition": "证据件含明确 文件:行号，或三条以上反证",
      "start": "2026-11-29",
      "end": "2026-12-06"
    },
    {
      "metric": "EOL 提醒件状态有据变更",
      "signal_source": "docs/evidence/eol-review-reminder.md status 字段与依据件",
      "reproduction_case": "运行 scripts/check_duckdb_eol_guard.py 观察是否仍产出 open 提醒",
      "pass_condition": "status 由 open 变为非 open 且有复核结论或书面接受风险记录",
      "start": "2026-11-29",
      "end": "2026-12-15"
    }
  ],
  "closure": {
    "cause_removed": {
      "criterion": "四日断档归因结论落盘且对应措施生效（守护或调度其一已修正）；F-1 有落点或反证；EOL owner 已定。",
      "status": "unknown",
      "evidence": []
    },
    "verification_passed": {
      "criterion": "连续 5 日哨兵提交 + 账本六步齐全 + F-1 证据件与 EOL 变更件齐备。",
      "status": "unknown",
      "evidence": []
    },
    "regression_risk": {
      "criterion": "本卡全程只读/只追加，不触库、不触 daemon、不触代码；唯一风险为账本续写误改前文，由 rollback.condition 约束。评估为低风险。",
      "status": "planned",
      "evidence": []
    },
    "monitoring_met": {
      "criterion": "观察窗内每日 20:30 轮次均有落盘且无 skip 以外的吞没；再现断档即视为未闭环。",
      "status": "unknown",
      "evidence": []
    }
  },
  "premises": [
    {
      "statement": "哨兵六步的六步口径沿用 11-25 件 §39 的实际结构（daemon 供给／调度器／分钟表／qfq_aux／EOL／日志），不重新定义。",
      "support": [
        {
          "type": "file",
          "path": "docs/evidence/daemon-supply-risk-20261116.md",
          "sha256": "738b30ebb042f02eca5f1e323c160ab7852030c5d83cdbcdeea9b1da52d39970",
          "locator": "§39 各小标题"
        }
      ],
      "counterevidence": [],
      "monitor": "每个日次段落是否仍含六个小标题；若上游调整口径须先记版本变更。"
    },
    {
      "statement": "账本是追加型单一文件，不拆分为每日独立件，沿用 11-17 至 11-25 的既有形态。",
      "support": [
        {
          "type": "query",
          "source": "git 主仓 main",
          "query": "git show --name-only --format='' 589b1996 99650f4d d1f5314b b0490636 2901b08b ab305760",
          "observed_at": "2026-11-29T03:32:00+08:00",
          "input_watermark": "HEAD=ab305760",
          "result": "六次提交均只含 docs/evidence/daemon-supply-risk-20261116.md 一个文件"
        }
      ],
      "counterevidence": [],
      "monitor": "若后续出现按日拆分的新路径，须在本卡 revision+1 说明口径变更原因。"
    },
    {
      "statement": "daemon 截至 11-25 常驻且 rc=0x800710E0 属预期；若 11-26 起 daemon 实际已停，则断档归因须改判，S1 首项即验证此前提。",
      "support": [
        {
          "type": "file",
          "path": "docs/evidence/daemon-supply-risk-20261116.md",
          "sha256": "738b30ebb042f02eca5f1e323c160ab7852030c5d83cdbcdeea9b1da52d39970",
          "locator": "§39.7 调度器表 QS_DaemonForever 行"
        }
      ],
      "counterevidence": [],
      "monitor": "S1 取证时同步核对 11-26 之后 daemon 进程是否存在；若不存在则本前提被推翻，须改判为 daemon 停止致断档。"
    }
  ],
  "blockers": [
    {
      "responsible": "总调度（Codex）",
      "kind": "administrator",
      "first_seen": "2026-11-21T20:31:00+08:00",
      "due_at": null,
      "awaited_evidence": "duckdb 1.4 线 EOL 复核 owner 的指定回执或裁定文本",
      "decision_key": "N2-R34-EOL-OWNER"
    },
    {
      "responsible": "总调度（Codex）",
      "kind": "cross_node",
      "first_seen": "2026-11-29T03:26:00+08:00",
      "due_at": "2026-11-29T09:00:00+08:00",
      "awaited_evidence": "11-26/11-27/11-28 三日计划任务与守护输出明细，或明确无法提供的回复",
      "decision_key": "N2-R34-DISPATCH-RECORDS"
    }
  ],
  "decisions_needed": [
    {
      "decision_key": "N2-R34-MAINLINE-DISPUTE",
      "issue": "审核结论为未发现已证实的独立主线，但本席实测存在连续 9 日的哨兵六步主线（证据：9 笔提交 + 账本 blob 演进 + 11-25 件三项未闭环缺陷）。请裁定：以实测为准建本卡，还是仍按无主线交五行声明。"
    },
    {
      "decision_key": "N2-R34-CARD-ID-NAMING",
      "issue": "card_id 取 N2-SENTINEL-DAILY（自拟语义名）是否可接受，还是须改用 task-registry 中的正式线号（如 M4.T041 形式）。"
    }
  ],
  "priority": "P1",
  "eta": null,
  "resources": [
    "Git 主仓 main（只读提交本卡与账本续写）",
    "Windows 计划任务日志（经总调度索取）",
    "data/quantstudio.db 只读连接（哨兵读数）"
  ]
}
```

---

## 1. 背景说明

### 1.1 工作范围

本席（节点2｜客户运维会话1）的独立主线为**每日 20:30 哨兵六步巡检**，产出为单一追加型观测账本 `docs/evidence/daemon-supply-risk-20261116.md`（175,603 B / sha256 `738b30eb…`）。

### 1.2 触发条件

- 常规：每日 20:30 固定轮。
- 本次：round34 派块 `N2.R34.task-card-draft`，block_id `0bf8e08e775fc3e6`，`status=未发`，`receipt_due_at=2026-11-29T09:00:00+08:00`，动作基准 `uniform-instruction.md`（2,329 B / sha256 `759c5ae8…`）。

### 1.3 涉及模块或系统

哨兵六步六面：daemon 供给 / 调度器 / 分钟表 / qfq_aux / EOL 守护 / 日志观测面。配套：只读库 `data/quantstudio.db`、计划任务 `QS_DaemonForever`、`scripts/check_duckdb_eol_guard.py`、`scripts/check_daemon_alive.ps1`。

### 1.4 当前已排查结论及证据

| 结论 | 证据（详见卡头 findings） |
|---|---|
| 主线确实存在且连续 9 天 | `git log` 命中 9 笔（`cca545a2`→`ab305760`） |
| 账本为增量续写、非重复提交 | `--stat` 73/117/144 insertions；blob `258737f8`→`5454db93` |
| **11-26 起断档 4 天** | `git log --since='2026-11-25 21:00'` 返回空（查询 2026-11-29 03:26） |
| 断档非 daemon 停止 | 11-25 件 §39.7：`rc=0x800710E0`（实例已在运行）、`NextRun=11/26 00:30` |
| F-1 假绿灯未闭环 | `stock_minutes` 658/658 全 skip、`etf_minutes` 288/288，而 `success_count=74` |
| 1.4 线 EOL 过期未复核 | `eol-review-reminder.md` `status: open`、EOL 2026-11-17、owner 未知第 8 天 |

### 1.5 一处自我更正（如实记录）

本轮初判曾写「11-20 至 11-25 六次提交只含同一文件、sha256 完全相同，疑为空提交」。经 `--stat` 与 `rev-parse` 复核，**该判断错误**——我当时读的是工作区当前文件哈希，而非各提交时的 blob。实际每次均为新增行且 blob 各异。**已更正，不作结论引用。**

---

## 2. 预期实现目标

### 2.1 闭环后可验证结果

哨兵六步恢复每日 20:30 连续运行；F-1 假绿灯有代码级落点或书面反证；1.4 线 EOL 复核 owner 明确且提醒件状态有据变更。

### 2.2 验收口径

见卡头 `goal.acceptance` 四条（连续性 / 六步齐全 / F-1 归因 / EOL 状态），窗口 11-29 起，分别至 12-04、12-04、12-06、12-15。

### 2.3 明确不包含

见卡头 `goal.out_of_scope` 五条：不修 F-1 代码、不动 daemon 生命周期、不做库写入、不触他线产物、不回溯补齐缺失数据。

---

## 3. 工作内容

### 3.1 根因或现状判断

`root_cause.status = 假设`：仅 F-2 已定位（11-25 件自记，N-1/N-2 同源）；F-1 为**待证假设**（未做代码检索）；F-3 为现象描述；**11-26 起断档四因均未证**；N-3 未闭环。

### 3.2 具体步骤

| 步 | 动作 | 计入进度 | 权限 | 证据位 | 下次可观察 | 当前 status |
|---|---|---|---|---|---|---|
| S1 | 向总调度索取三日调度记录，判定断档类型 | 是 | **L0** | 回执件 | 回执落盘或明确无法提供 | `waiting` |
| S2 | 下一 20:30 轮恢复六步采集并追加账本 | 是 | **L1** | 账本新段落 | 该日 git 提交可见 | `planned` |
| S3 | F-1 代码级只读归因（不改码） | 是 | **L1** | 证据件 `文件:行号` | 证据件出现落点或反证 | `planned` |
| S4 | EOL owner 跟进（不自行改 status） | 是 | **L1** | 回执/变更件 | owner 指定回执 | `waiting` |
| S5 | F-1 修复（**卡外**） | **否** | L2 | — | 出现 L2 子卡或明示不修 | `waiting` |

### 3.3 变更点

仅账本尾部追加、本卡文件本身。**无代码变更、无库变更、无配置变更。**

### 3.4 依赖条件

S1 依赖总调度提供三日调度记录；S4 依赖总调度指定 EOL owner；S2 依赖 S1 结论（若断档源于调度缺失，须先修调度）。

### 3.5 风险控制与回滚

见卡头 `rollback.condition`：只读/只追加；误提交用单笔 `git revert`；沾染他线按铁律 03 建 stash/patch 回退点。`point` 与 `verified_at` 记 `null`（当前无待回退改动，不虚填）。

### 3.6 验证方法

每日轮次后核 `git log --since=<当日> -- docs/evidence/daemon-supply-risk-20261116.md` 是否命中 1 笔且 `insertions ≥ 1`；段落内检查六步小标题齐全。

---

## 4. 收敛判据

见卡头 `convergence` 三条，各含 metric / signal_source / reproduction_case / pass_condition / start / end：

1. **哨兵日次连续性**（11-29 ~ 12-04）：连续 5 日各有 1 笔提交且 insertions ≥ 1。
2. **F-1 归因完成度**（11-29 ~ 12-06）：证据件含明确 `文件:行号`，或 ≥3 条反证。
3. **EOL 状态有据变更**（11-29 ~ 12-15）：status 由 open 变为非 open 且有复核结论或书面接受风险。

---

## 5. 闭环判据

见卡头 `closure` 四项（`cause_removed` / `verification_passed` / `regression_risk` / `monitoring_met`）：

| 项 | 判据 | 当前 status |
|---|---|---|
| 根因是否消除 | 断档归因落盘且措施生效；F-1 有落点或反证；EOL owner 已定 | `unknown` |
| 验证是否通过 | 连续 5 日提交 + 六步齐全 + 证据件齐备 | `unknown` |
| 回归风险 | 低（只读/只追加） | `planned` |
| 监控是否达标 | 观察窗内每日有落盘且无吞没 | `unknown` |

---

## 6. 审核与调度信息

### 6.1 需总调度或用户裁决（对应 `decisions_needed`）

| decision_key | 事项 | 建议 |
|---|---|---|
| `N2-R34-MAINLINE-DISPUTE` | **本席是否有主线**：审核结论「未发现已证实的独立主线」vs 实测「9 日连续哨兵主线」 | **以实测为准**，本卡即主线条目；若调度仍判无主线，请明示，我改交五行声明并把本卡降为证据件 |
| `N2-R34-CARD-ID-NAMING` | card_id 命名 | 建议沿用 `N2-SENTINEL-DAILY`；若与 task-registry 冲突请给正式号 |

### 6.2 优先级

**P1** —— 假绿灯属数据静默缺失，且断档已 4 天。

### 6.3 预计完成时间

`eta: null` —— 依赖外部回执（S1/S4），未获回执前不填日期，避免虚报。

### 6.4 需协调资源

总调度（调度记录、EOL owner）；只读库连接（哨兵读数）。

### 6.5 阻塞项（对应 `blockers`）

| 责任方 | 类型 | 首次观察 | 所等凭据 | decision_key |
|---|---|---|---|---|
| 总调度（Codex） | administrator | 2026-11-21 20:31 | 1.4 线 EOL owner 指定回执 | `N2-R34-EOL-OWNER` |
| 总调度（Codex） | cross_node | 2026-11-29 03:26 | 三日调度记录明细，或明确无法提供 | `N2-R34-DISPATCH-RECORDS` |

---

## 7. 落盘路径

```
docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r1.md
```

- 卡头契约：`docs/handoff/convergence/contracts/task-card-v1/task-card-v1.schema.json`（38,437 B / sha256 `4528e2bc…`）
- 建卡依据：`docs/handoff/dispatch-rule29-20261129-round34/uniform-instruction.md`（2,329 B / sha256 `759c5ae8…`）
- 本轮**未执行**卡内任何步骤；未动库、未改代码、未启停进程、未发外部消息。
