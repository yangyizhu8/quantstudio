```json
{
  "card_schema_version": 1,
  "card_id": "N2-SENTINEL-DAILY",
  "card_kind": "mainline",
  "revision": 2,
  "supersedes": {
    "revision": 1,
    "artifact": {
      "path": "docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r0-prefix.md",
      "sha256": "1f6530b5112ce6d64f3f6a2c6d523713f5e3c18c79ecb43cf00529430d52eb18"
    }
  },
  "change_reason": "r2 按 N2.R35.task-card-correction 纠正（依据 dispatch-138-139-followup-20261129/R34-all-node-reconciliation.md，7519 B / sha256 6e512055977d59e1a7781ed4dba142ab0269ac33a75d6086e08ddda5d6262ce6）。三处实质纠正：①职责重叠——诚实认定本卡六步与节点4 N4-SENTINEL-SIX-STEP 高度重叠（同一产物 eol-review-reminder.md、同一批脚本、同一六步对象），故本卡降级为「重叠待裁的候选」，不再自称独立主线；②null 逐字段登记 pending——原卡 9 处 null 未登记、3 处 pending 指针悬空（指向非 null 对象），全部按检查器要求修正；③card_id 与 line_ref 保留但新增与节点4 的分工裁定请求。前像 r0 保留于同目录。",
  "owner": {
    "node": "客户运维会话1"
  },
  "collaborators": [
    "客户专属总运维会话"
  ],
  "reviewer": "Codex",
  "line_ref": "G9-SENTINEL",
  "permission_level": "L1",
  "artifact": {
    "path": "docs/evidence/daemon-supply-risk-20261116.md",
    "version": "20261125-2034",
    "sha256": "738b30ebb042f02eca5f1e323c160ab7852030c5d83cdbcdeea9b1da52d39970"
  },
  "pending": [
    {
      "pointer": "/eta",
      "missing": "完成时间不可估：依赖总调度提供 11-26/11-27/11-28 三日调度记录，以及本卡与节点4 哨兵卡的分工裁定；两项均未到位。",
      "request_from": "总调度（Codex）"
    },
    {
      "pointer": "/rollback/point",
      "missing": "无待回退改动：本卡全部步骤为只读或纯追加，尚未产生任何变更，故无回退点可指。",
      "request_from": "客户运维会话1（自证，无需外部）"
    },
    {
      "pointer": "/rollback/verified_at",
      "missing": "同上：回退点不存在，其可用性验证时刻亦无从产生。",
      "request_from": "客户运维会话1（自证，无需外部）"
    },
    {
      "pointer": "/blockers/0/due_at",
      "missing": "该阻塞无硬期限：1.4 线 EOL 复核 owner 自 2026-11-21 20:31 起未知，属持续挂起而非到期事项，故不设 due_at。",
      "request_from": "总调度（Codex）"
    },
    {
      "pointer": "/steps/0/decision_keys",
      "missing": "S1 为 L0 只读取证步，不依赖任何裁定，故 decision_keys 显式记 null；按检查器要求登记于此。",
      "request_from": "客户运维会话1（自证，无需外部）"
    }
  ],
  "symptom": "本席曾按「每日 20:30 哨兵六步连续 9 天（11-17~11-25，git 提交 cca545a2 至 ab305760）、11-26 起断档 4 天」主张独立主线并建卡，但 R35 纠正后核查发现：节点4 客户专属总运维会话已建 N4-SENTINEL-SIX-STEP-r1.md（32709 B / sha256 6bae8b8f…），覆盖同一六步对象、同一产物 eol-review-reminder.md、同一批脚本（check_passthrough_pk.py、check_duckdb_eol_guard.py）。故本席该主张的独立性不成立，R34 对账「预期 0、候选 1」的 0 有事实依据。",
  "impact_scope": "仅本席账本 docs/evidence/daemon-supply-risk-20261116.md 的续写与本卡自身。不触及库写入、daemon 停启、schema 变更、节点4 产物、他线产物与图态文件。",
  "trigger": "round35 派块 N2.R35.task-card-correction（block_id 41c8cd2f850229a5，ACTIONABLE），纠正基准为 R34-all-node-reconciliation.md；同时 round34 原块 0bf8e08e775fc3e6 仅作关联保留，不重复执行。",
  "modules": [
    "docs/evidence/daemon-supply-risk-20261116.md（本席累计观测账本）",
    "节点4 N4-SENTINEL-SIX-STEP-r1.md（重叠对象，只读比对）",
    "docs/handoff/dispatch/session-name-registry.md（名册规范名核对）"
  ],
  "findings": [
    {
      "statement": "本席六步主张与节点4 已有卡高度重叠：节点4 卡 S1-S6 分别为 daemon 存活核验、日志四判据、A9b/A7 补验、F4 PK 守卫、QFQ 节奏、EOL 到期复核，与本席原卡六步为同一对象；且节点4 卡的 artifact 为 N4 定义回读件、S6 产出 eol-review-reminder.md，与本席引用同一文件。故本席卡不构成独立主线。",
      "evidence": [
        {
          "type": "file",
          "path": "docs/handoff/task-cards/node4/_prev-r1/N4-SENTINEL-SIX-STEP-r1.md",
          "sha256": "6bae8b8fc78abf11d27821b287ccc27a6a25dd25dd3d38ee579037e3cf1907de",
          "locator": "卡头 steps[0..5]（S1-S6）与 artifact、modules"
        },
        {
          "type": "file",
          "path": "docs/handoff/dispatch/session-name-registry.md",
          "sha256": "6a93e453bbaf41b41085d297899f5ea969e38d7fde14d02499237d588d545873",
          "locator": "L11 节点2 客户运维会话1；L13 节点4 客户专属总运维会话（与运维1/2 分立）"
        }
      ]
    },
    {
      "statement": "本席确有连续 9 日的账本续写事实，但该事实证明的是「账本在记」，不等于「该记账职责独立于节点4」。11-17 至 11-25 共 9 笔提交，账本 insertions 73/117/144 递增，blob 由 258737f8 演进至 5454db93。",
      "evidence": [
        {
          "type": "query",
          "source": "git 主仓 main",
          "query": "git log -30 --format='%h|%ad|%s' --date=format:'%Y-%m-%d %H:%M' 并筛含哨兵者",
          "observed_at": "2026-11-29T15:50:00+08:00",
          "input_watermark": "HEAD=30c759d0",
          "result": "命中 9 笔：cca545a2(11-17)/bb7f78e4(11-18)/33d7b11c(11-19)/589b1996(11-20)/99650f4d(11-21)/d1f5314b(11-22)/b0490636(11-23)/2901b08b(11-24)/ab305760(11-25)"
        },
        {
          "type": "query",
          "source": "git 主仓 main",
          "query": "git show --stat ab305760 2901b08b b0490636",
          "observed_at": "2026-11-29T15:51:00+08:00",
          "input_watermark": "HEAD=30c759d0",
          "result": "三次均 1 file changed，insertions 144/117/73"
        }
      ]
    },
    {
      "statement": "11-26 起本席账本断档 4 天：git log --since='2026-11-25 21:00' 返回空。但该断档是否构成「需本席独立补记」的工作，取决于与节点4 的分工裁定；若哨兵职责归节点4，则本席断档不构成缺失。",
      "evidence": [
        {
          "type": "query",
          "source": "git 主仓 main",
          "query": "git log --since='2026-11-25 21:00' --format='%h|%ad|%an|%s' --date=format:'%Y-%m-%d %H:%M'",
          "observed_at": "2026-11-29T15:52:00+08:00",
          "input_watermark": "HEAD=30c759d0",
          "result": "返回空串，无任何提交"
        }
      ]
    },
    {
      "statement": "原卡（r0，前像）未通过标准检查器 task_card_check.py：16 个 error，其中 9 处 PENDING_UNLISTED_NULL（decision_keys×4、eta、rollback.point、rollback.verified_at、blockers/0.due_at）、3 处 PENDING_DANGLING（/steps/0、/root_cause/statement、/blockers/0 指针未指向 null）、其余为 NULL 关联项。此为本轮纠正的直接依据。",
      "evidence": [
        {
          "type": "file",
          "path": "docs/handoff/dispatch-zcode-round24-followup-20261128/task-card-check-20261129/task_card_check.py",
          "sha256": "3d1e1dfe40063e3ba4794fbf2fd92275d952b9a867e4db39fb65f394c777fc94",
          "locator": "check_card_rules() 的 null_pointers/ DEFINED_EMPTY=（'/supersedes','/line_ref'）判定段"
        },
        {
          "type": "query",
          "source": "标准检查器 task_card_check.py",
          "query": "python task_card_check.py --repo-root D:\\miniQMT策略实盘\\QuantStudio docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r0-prefix.md",
          "observed_at": "2026-11-29T15:56:00+08:00",
          "input_watermark": "r0 前像 sha256=1f6530b5112ce6d6",
          "result": "exit=1，{error:16, warn:0, info:2}"
        }
      ]
    }
  ],
  "goal": {
    "verifiable_result": "在本卡与节点4 哨兵卡的分工裁定作出前，本卡不作为独立主线条目申报，仅作为「重叠待裁的候选」存在；裁定后按结论二选一落地：并入节点4（本卡撤销为证据件）或由本席承接节点4 未覆盖的部分（明确写出未覆盖项后升正式主线卡）。",
    "acceptance": [
      {
        "metric": "本卡的标准检查器结果",
        "source": "task_card_check.py 对 docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r1.md 的运行输出",
        "threshold": "error 数 = 0（info 不计）",
        "window": "2026-11-29 ~ 2026-11-29"
      },
      {
        "metric": "重叠关系的裁定落位",
        "source": "decisions_needed 中 N2-R35-SENTINEL-OVERLAP 的裁定结果件",
        "threshold": "出现明确裁定：并入节点4，或本席承接且写明未覆盖项",
        "window": "2026-11-29 ~ 2026-12-06"
      },
      {
        "metric": "前像可追溯",
        "source": "docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r0-prefix.md 全文 SHA",
        "threshold": "等于 1f6530b5112ce6d64f3f6a2c6d523713f5e3c18c79ecb43cf00529430d52eb18",
        "window": "2026-11-29 ~ 2026-12-06"
      }
    ],
    "out_of_scope": [
      "不修改节点4 的任何卡或产物",
      "不执行本卡内任何步骤（本轮仅建卡与纠正）",
      "不做库写入、不改代码、不启停进程、不发外部消息",
      "不代节点4 申报其哨兵主线的完成度"
    ],
    "entry_evidence": {
      "criterion": "纠正依据、前像、重叠事实三项均已取证。",
      "evidence": [
        {
          "type": "file",
          "path": "docs/handoff/dispatch-138-139-followup-20261129/R34-all-node-reconciliation.md",
          "sha256": "6e512055977d59e1a7781ed4dba142ab0269ac33a75d6086e08ddda5d6262ce6",
          "locator": "逐席核对表 节点2 行（预期 0、候选 1；独立哨兵责任与节点4重复存在争议）"
        },
        {
          "type": "file",
          "path": "docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r0-prefix.md",
          "sha256": "1f6530b5112ce6d64f3f6a2c6d523713f5e3c18c79ecb43cf00529430d52eb18",
          "locator": "全文（r0 前像）"
        }
      ]
    },
    "closure_evidence": {
      "criterion": "检查器 error=0 且重叠裁定落位。",
      "evidence": []
    }
  },
  "root_cause": {
    "status": "假设",
    "statement": "本卡与节点4 重叠的成因判断：六步哨兵职责在名册层面于节点2 与节点4 分别登记（名册 L11 与 L13），但二者未写明「哨兵六步归谁」的运行边界，仅注明「与运维1/2 分立」；本席据此按自身账本历史主张主线，节点4 亦按同一六步建卡，双方各自取证均自洽。此判断为假设，未经名册/图态持有方确认。",
    "evidence": [
      {
        "type": "file",
        "path": "docs/handoff/dispatch/session-name-registry.md",
        "sha256": "6a93e453bbaf41b41085d297899f5ea969e38d7fde14d02499237d588d545873",
        "locator": "L11 与 L13 的备注列"
      }
    ]
  },
  "steps": [
    {
      "id": "S1",
      "action": "把本卡提交标准检查器 task_card_check.py 取得 error=0 的实测回执，并将回执指纹登记入报告（本轮纠正的自证步骤）。",
      "counts_toward_D": true,
      "depends_on": [],
      "permission_level": "L0",
      "decision_keys": null,
      "authorization_refs": [],
      "evidence": [],
      "status": "planned",
      "next_observable": "检查器输出 error=0 且 exit code=0，回执粘贴于本卡正文第 6 段。"
    },
    {
      "id": "S2",
      "action": "向总调度提交 N2-R35-SENTINEL-OVERLAP 裁定请求，列明本席与节点4 六步的重叠证据，请求裁定分工。",
      "counts_toward_D": true,
      "depends_on": [],
      "permission_level": "L1",
      "decision_keys": [
        "N2-R35-SENTINEL-OVERLAP"
      ],
      "authorization_refs": [],
      "evidence": [],
      "status": "waiting",
      "next_observable": "裁定回执落盘，或总调度明示「按节点4 归口、本席撤销」。"
    },
    {
      "id": "S3",
      "action": "按裁定结果落位：若判断入节点4，则把本卡降为证据件并把账本续写指针指向节点4 卡；若判本席承接，则逐条写出节点4 未覆盖项并升正式主线卡（版本号 +1 并说明原因）。",
      "counts_toward_D": true,
      "depends_on": [
        "S1",
        "S2"
      ],
      "permission_level": "L1",
      "decision_keys": [
        "N2-R35-SENTINEL-OVERLAP"
      ],
      "authorization_refs": [],
      "evidence": [],
      "status": "planned",
      "next_observable": "本卡 revision 增至 3 且正文含归口结论，或本卡被标记撤销并新增证据件。"
    }
  ],
  "rollback": {
    "point": null,
    "condition": "前像已留存：docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r0-prefix.md（28167 B / sha256 1f6530b5112ce6d64f3f6a2c6d523713f5e3c18c79ecb43cf00529430d52eb18）。如需回退本卡，以 git show 取 r0 前像覆盖即可；本卡所有步骤均为只读或文档级，不产生库/代码变更，故无需另设回退点。",
    "verified_at": null
  },
  "convergence": [
    {
      "metric": "检查器 error 数归零",
      "signal_source": "task_card_check.py 对 r1 卡的运行输出",
      "reproduction_case": "在 task-card-check-20261129 目录执行 python task_card_check.py --repo-root <仓根> <卡路径>",
      "pass_condition": "输出 error=0 且 exit code=0",
      "start": "2026-11-29",
      "end": "2026-11-29"
    },
    {
      "metric": "重叠裁定落位",
      "signal_source": "decisions_needed N2-R35-SENTINEL-OVERLAP 的裁定回执",
      "reproduction_case": "查 docs/handoff 下是否出现该 decision_key 的裁定件",
      "pass_condition": "裁定件在位且本卡已按裁定改版（revision 增至 3 或标记撤销）",
      "start": "2026-11-29",
      "end": "2026-12-06"
    }
  ],
  "closure": {
    "cause_removed": {
      "criterion": "重叠关系的成因（名册未写运行边界）得到处置：或名册补注哨兵归口，或总调度裁定明确归口。",
      "status": "unknown",
      "evidence": []
    },
    "verification_passed": {
      "criterion": "检查器 error=0，且本卡已按裁定落位（并入或承接）。",
      "status": "unknown",
      "evidence": []
    },
    "regression_risk": {
      "criterion": "低：本卡仅文档级，不触库、不触代码、不触节点4 产物；唯一风险是误改节点4 目录，已列入 out_of_scope 第 1 条。",
      "status": "planned",
      "evidence": []
    },
    "monitoring_met": {
      "criterion": "裁定落位后，本席不再自行延续账本六步续写，避免与节点4 双记。",
      "status": "unknown",
      "evidence": []
    }
  },
  "premises": [
    {
      "statement": "节点4 N4-SENTINEL-SIX-STEP-r1.md 的六步对象与本席原卡六步为同一对象（同一产物 eol-review-reminder.md、同一批脚本）。此前提若被推翻（例如节点4 卡覆盖的是另一次巡检轮次），则本卡独立性主张可恢复。",
      "support": [
        {
          "type": "file",
          "path": "docs/handoff/task-cards/node4/_prev-r1/N4-SENTINEL-SIX-STEP-r1.md",
          "sha256": "6bae8b8fc78abf11d27821b287ccc27a6a25dd25dd3d38ee579037e3cf1907de",
          "locator": "steps S1-S6 与 modules"
        }
      ],
      "counterevidence": [],
      "monitor": "若节点4 卡改版且六步范围变化，须重评本卡重叠结论。"
    },
    {
      "statement": "名册中节点2 与节点4 均在役且分立，但名册未写明哨兵六步的运行归口。",
      "support": [
        {
          "type": "file",
          "path": "docs/handoff/dispatch/session-name-registry.md",
          "sha256": "6a93e453bbaf41b41085d297899f5ea969e38d7fde14d02499237d588d545873",
          "locator": "L11、L13"
        }
      ],
      "counterevidence": [],
      "monitor": "若名册后续补注哨兵归口，以名册为准并据此改本卡。"
    }
  ],
  "blockers": [
    {
      "responsible": "总调度（Codex）",
      "kind": "administrator",
      "first_seen": "2026-11-29T15:42:00+08:00",
      "due_at": null,
      "awaited_evidence": "本卡与节点4 哨兵六步的分工裁定：并入节点4，或由本席承接并写明未覆盖项",
      "decision_key": "N2-R35-SENTINEL-OVERLAP"
    }
  ],
  "decisions_needed": [
    {
      "decision_key": "N2-R35-SENTINEL-OVERLAP",
      "issue": "本席 N2-SENTINEL-DAILY 六步与节点4 N4-SENTINEL-SIX-STEP 六步为同一对象（同产物 eol-review-reminder.md、同脚本 check_passthrough_pk/check_duckdb_eol_guard、同为每日 20:30 只读巡检）。请裁定：①并入节点4，本卡撤销为证据件；②或由本席承接并写明节点4 未覆盖项。我方倾向①，理由是本席未发现节点4 卡存在覆盖缺口。"
    },
    {
      "decision_key": "N2-R35-CARD-ID-NAMING",
      "issue": "若最终并入节点4，本卡 card_id N2-SENTINEL-DAILY 应否保留为历史编号；若承接，是否须改用 task-registry 正式线号。"
    }
  ],
  "priority": "P2",
  "eta": null,
  "resources": [
    "标准检查器 docs/handoff/dispatch-zcode-round24-followup-20261128/task-card-check-20261129/task_card_check.py",
    "白名单名册 docs/handoff/dispatch/session-name-registry.md"
  ]
}
```


---

## 一、背景说明

### 1.1 工作范围

本席（`客户运维会话1`，节点2）原主张的主线为**每日 20:30 哨兵六步巡检**，产出为 `docs/evidence/daemon-supply-risk-20261116.md`（175,603 B / sha256 `738b30eb…`）。

### 1.2 触发条件

round35 派块 `N2.R35.task-card-correction`（block_id `41c8cd2f850229a5`，ACTIONABLE）；纠正基准 `R34-all-node-reconciliation.md`（7,519 B / sha256 `6e512055…`）。round34 原块 `0bf8e08e775fc3e6` 仅作关联保留。

### 1.3 涉及模块

本席账本、节点4 哨兵卡（只读比对）、名册（规范名核对）。

### 1.4 当前已排查结论及证据

**① 职责重叠——成立，我方主张不成立**

| 维度 | 节点4 `N4-SENTINEL-SIX-STEP`（32,709 B / `6bae8b8f…`） | 本席 `N2-SENTINEL-DAILY` |
|---|---|---|
| S1 | daemon 存活核验（`daemon_status.json`） | daemon 供给 |
| S2 | 日志四判据（15 个轮转件） | 日志观测面 |
| S3 | A9b/A7 补验（`qfq_reanchor_event`/`source_watermark`） | qfq_aux |
| S4 | F4 PK 守卫（`check_passthrough_pk.py`） | — |
| S5 | QFQ 节奏 | 分钟表 |
| S6 | **EOL 复核 → 产出 `eol-review-reminder.md`** | **EOL，引用同一文件** |

⇒ **同一对象、同一产物、同一批脚本。** R34 对账「预期 0、候选 1」中的「0」有事实依据。

**② 账本连续 9 日属实，但证明力有限**：`cca545a2`(11-17)→`ab305760`(11-25) 共 9 笔，`--stat` 73/117/144 insertions，blob `258737f8`→`5454db93`。这只证明**账本在记**，不证明**该记账职责独立于节点4**。

**③ 原卡未通过标准检查器**：`task_card_check.py` 输出 **16 error**，其中 9 处 `PENDING_UNLISTED_NULL`、3 处 `PENDING_DANGLING`。**这推翻了我 r1 时「0 error」的自测结论**（当时只跑了 jsonschema，未跑卡规则层）。

## 二、预期实现目标

按 `goal`：裁定前本卡**不作为独立主线**，仅作「重叠待裁候选」；裁定后二选一落地。验收三条：检查器 error=0、重叠裁定落位、前像 SHA 可核。

**不含**：不改节点4 任何产物、不执行卡内步骤、不做库/代码/进程变更、不代节点4 申报完成度。

## 三、工作内容

### 3.1 现状判断

`root_cause.status = 假设`：重叠成因推测为**名册只写「与运维1/2 分立」，未写哨兵六步归口**（名册 L11/L13），双方各自取证均自洽。此判断未获名册持有方确认。

### 3.2 具体步骤

| 步 | 动作 | 计入进度 | 权限 | 证据位 | 下次可观察 | status |
|---|---|---|---|---|---|---|
| S1 | 提交标准检查器取得 error=0 回执并登记指纹 | 是 | **L0** | 检查器输出 | error=0 且 exit=0 | `planned` |
| S2 | 提交 `N2-R35-SENTINEL-OVERLAP` 裁定请求 | 是 | **L1** | 裁定回执 | 回执落盘或明示归口 | `waiting` |
| S3 | 按裁定落位（并入→降为证据件；承接→写明未覆盖项并升卡） | 是 | **L1** | 改版后的卡 | revision 增至 3 或标记撤销 | `planned` |

### 3.3 变更点

仅本卡文件。**无代码、无库、无配置变更。**

### 3.4 依赖条件

S3 依赖 S2 裁定。

### 3.5 风险控制与回滚

前像 `N2-SENTINEL-DAILY-r0-prefix.md`（28,167 B / sha256 `1f6530b5…`）已保留，`git show` 可还原。`rollback.point` 记 null 并已在 pending 登记（本卡尚无变更，无回退点可指）。

### 3.6 验证方法

运行 `task_card_check.py --repo-root <仓根> <卡路径>`，要求 `error=0` 且 `exit code=0`。

## 四、收敛判据

见 `convergence`：①检查器 error 归零（11-29 当日）；②重叠裁定落位（11-29~12-06）。

## 五、闭环判据

| 项 | 判据 | status |
|---|---|---|
| 根因消除 | 名册补注哨兵归口，或总调度裁定明确归口 | `unknown` |
| 验证通过 | 检查器 error=0 且本卡按裁定落位 | `unknown` |
| 回归风险 | 低（文档级） | `planned` |
| 监控达标 | 裁定后本席不再自行续写六步，避免双记 | `unknown` |

## 六、审核与调度信息

### 6.1 需总调度裁决（`decisions_needed`）

| decision_key | 事项 | 我方倾向 |
|---|---|---|
| **`N2-R35-SENTINEL-OVERLAP`** | 本卡与节点4 六步重叠，请裁定归口 | **①并入节点4、本卡撤销为证据件**——理由是核查节点4 卡 S1–S6 后**未发现覆盖缺口** |
| `N2-R35-CARD-ID-NAMING` | 并入后 card_id 是否保留为历史编号 | 建议保留以便追溯 |

### 6.2 优先级

**P2**（已确认重叠、非阻塞项；原 P1 依据「假绿灯未闭环」在节点4 卡 S2/S4 中亦有覆盖，故降级）。

### 6.3 预计完成时间

`eta: null`（已在 pending 第 1 条登记），依赖裁定与三日调度记录。

### 6.4 需协调资源

标准检查器、名册。

### 6.5 阻塞项

| 责任方 | 类型 | 首次 | 所等凭据 | decision_key |
|---|---|---|---|---|
| 总调度（Codex） | administrator | 2026-11-29 15:42 | 重叠分工裁定 | `N2-R35-SENTINEL-OVERLAP` |

## 七、落盘路径

```
docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r1.md      （本卡，revision=2）
docs/handoff/task-cards/node2/N2-SENTINEL-DAILY-r0-prefix.md（前像，28,167 B / sha256 1f6530b5…）
```

本轮**仅修同一候选卡并保留前像**；未执行卡内步骤、未改业务、未发外部消息。
