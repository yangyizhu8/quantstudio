/**
 * P3 修复契约测试 · D4 组（前端展示派生，6 例）
 *
 * 性质：**修后契约测试**。被测模块 `src/pages/deployFollow.ts` 尚未实现 ⇒ 修前应红。
 *
 * 运行方式（已实测，Node v24.22.1）：
 *   cd webapp && node --test tests/deploy-follow.test.ts
 *
 * 两条硬约束（2026-12-06 探针结论，不得违反）：
 *   1. ESM 下**必须写显式 `.ts` 扩展名**，无扩展名无法解析（P2 实测 exit 1）；
 *   2. 本文件**不做 tsc 检查**——`@types/node` 未安装，补装属新增依赖、超写域。
 *
 * 断言一律走**公开导出**，不引用模块内的私有实现细节。
 */

import test from "node:test";
import assert from "node:assert/strict";

import {
  STAGE_ORDER,
  deriveStatusView,
  deriveStageRows,
  deriveArtifacts,
  formatUnknown,
} from "../src/pages/deployFollow.ts";

// ---------------------------------------------------------------------------
// 夹具：独立于任何环境，纯对象
// ---------------------------------------------------------------------------

const ALL_PASS_STAGES: Record<string, { status: string; reason: string | null }> = {
  P0_preflight: { status: "PASS", reason: null },
  P1_plan: { status: "PASS", reason: null },
  P2_transform: { status: "PASS", reason: null },
  P3_validate: { status: "PASS", reason: null },
  P4_simulate: { status: "PASS", reason: null },
  P5_gates: { status: "PASS", reason: null },
  P6_deliver: { status: "PASS", reason: null },
};

function job(over: Record<string, unknown> = {}) {
  // 注意：本文件不做 tsc 检查，故**不使用 `as` 强制断言**伪装类型通过。
  return {
    job_id: "job-test-1",
    kind: "ptrade_deploy",
    state: "done",
    manual_check: "none",
    stages: structuredClone(ALL_PASS_STAGES),
    artifacts: [],
    source: { path: "/p/demo_ptrade.py", sha256: "a".repeat(64) },
    report: { path: "/p/report.md", sha256: "b".repeat(64) },
    target: { dir: "/Demo/demo", name_safe: "demo" },
    error: null,
    ...over,
  };
}

// ---------------------------------------------------------------------------
// D4-01 人工检查要求优先于成功：不得显示为「成功」
// ---------------------------------------------------------------------------

test("D4-01 manual_check=required 压制成功展示", () => {
  const v = deriveStatusView(job({ state: "unconfirmed", manual_check: "required" }));
  assert.equal(v.tone, "warn", `应显示为待确认，实际 tone=${v.tone}`);
  assert.equal(v.showSuccess, false, "required 未解除时不得显示成功");
  assert.ok(v.label && v.label.length > 0, "状态文案不得为空");
  assert.ok(
    v.label.includes("确认") || v.label.includes("待"),
    `文案未体现待确认：${v.label}`,
  );
});

// ---------------------------------------------------------------------------
// D4-02 失败阶段之后的阶段补为 SKIPPED（而非留白或 PASS）
// ---------------------------------------------------------------------------

test("D4-02 失败后续阶段补 SKIPPED", () => {
  const stages = structuredClone(ALL_PASS_STAGES);
  stages.P5_gates = { status: "FAIL", reason: "资金矩阵校验未通过" };
  delete (stages as Record<string, unknown>).P6_deliver;

  const rows = deriveStageRows(job({ state: "err", stages }));
  const byKey = new Map(rows.map((r) => [r.key, r]));

  const p5 = byKey.get("P5_gates");
  assert.ok(p5, "缺少 P5 行");
  assert.equal(p5!.status, "FAIL");
  assert.equal(p5!.reason, "资金矩阵校验未通过", "失败原因未透出");

  const p6 = byKey.get("P6_deliver");
  assert.ok(p6, "失败后续阶段必须仍出现在列表（补 SKIPPED）");
  assert.equal(p6!.status, "SKIPPED", `后续阶段应为 SKIPPED，实际 ${p6!.status}`);

  // 顺序必须按 STAGE_ORDER，不得依赖对象键序
  const order = rows.map((r) => r.key);
  const expected = STAGE_ORDER.filter((k) => order.includes(k));
  assert.deepEqual(order, expected, "阶段顺序与 STAGE_ORDER 不一致");
});

// ---------------------------------------------------------------------------
// D4-03 回归：正常 done 仍显示成功
// ---------------------------------------------------------------------------

test("D4-03 正常完成仍显示成功（回归）", () => {
  const v = deriveStatusView(job());
  assert.equal(v.tone, "ok");
  assert.equal(v.showSuccess, true, "正常 done 应显示成功");
});

// ---------------------------------------------------------------------------
// D4-04 缺失报告不得编造 SHA，且不得渲染成 undefined/null
// ---------------------------------------------------------------------------

test("D4-04 报告缺失时展示占位而非编造", () => {
  const arts = deriveArtifacts(job({ report: null }));
  const report = arts.find((a) => a.key === "report");
  assert.ok(report, "应仍列出 report 项");
  assert.equal(report!.sha256, null, "缺失报告的 SHA 必须为 null，不得编造");
  assert.equal(report!.display, formatUnknown(null));
  assert.notEqual(report!.display, "undefined");
  assert.notEqual(report!.display, "null");
});

// ---------------------------------------------------------------------------
// D4-05 目标与来源 SHA 可展示（人工恢复需要定位）
// ---------------------------------------------------------------------------

test("D4-05 目标与来源 SHA 可展示", () => {
  const v = deriveStatusView(job());
  assert.ok(v.targetLabel, "缺少目标标识，人工无法定位");
  assert.ok(v.targetLabel.includes("demo"), `目标标识未含目录名：${v.targetLabel}`);

  const arts = deriveArtifacts(job());
  const src = arts.find((a) => a.key === "source");
  assert.ok(src, "缺少来源项");
  assert.equal(typeof src!.sha256, "string");
  assert.equal(src!.sha256!.length, 64, "来源 SHA 长度异常");
});

// ---------------------------------------------------------------------------
// D4-06 空值分类：字段始终存在，未知用 null，集合用 []，映射用 {}
// ---------------------------------------------------------------------------

test("D4-06 空值形态不塌成 undefined", () => {
  const v = deriveStatusView(job({ stages: {}, artifacts: [], report: null }));
  assert.notEqual(v.state, undefined, "state 字段不得缺失");
  assert.equal(typeof v.state, "string");

  const rows = deriveStageRows(job({ stages: {} }));
  assert.ok(Array.isArray(rows), "阶段列表必须是数组（可为含 SKIPPED 的完整骨架）");
  assert.equal(rows.length, STAGE_ORDER.length, "空阶段时应补齐完整骨架");

  const arts = deriveArtifacts(job({ artifacts: [] }));
  assert.ok(Array.isArray(arts), "产物列表必须是数组");
});
