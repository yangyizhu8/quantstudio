/**
 * P3-4 部署结果展示派生（纯函数，无 DOM 依赖）。
 *
 * 设计要点：
 *  1. **派生与渲染分离**——本模块只做「作业数据 → 展示模型」，页面负责渲染，
 *     因此可用 `node --test` 直接验证，无需浏览器。
 *  2. **未知一律显式**：字段恒存在；未知用 `null`／占位符，禁止出现字面
 *     `undefined`／`null`（这是 P3-6 显示缺陷的根因之一）。
 *  3. **人工检查要求优先于成功**：`manual_check=required` 时即使 `state=done`
 *     也不得展示成功（解除权在人工，不在派生层）。
 *  4. 阶段顺序以 `STAGE_ORDER` 为准，**不依赖对象键序**（JSON 键序不可靠）。
 */

import type { PtradeDeployJob } from '../api/client'

/** 阶段固定顺序（与后端 §2.7.2 六阶段一致，P0–P6 共 7 段） */
export const STAGE_ORDER = [
  'P0_preflight',
  'P1_plan',
  'P2_transform',
  'P3_validate',
  'P4_simulate',
  'P5_gates',
  'P6_deliver',
] as const

export type StageKey = (typeof STAGE_ORDER)[number]
export type StatusTone = 'ok' | 'warn' | 'error' | 'unknown'

const UNKNOWN_TEXT = '—'

/** 未知值统一占位；绝不返回 `undefined`/`null` 字面量给视图层 */
export function formatUnknown(value: unknown): string {
  if (value === null || value === undefined) return UNKNOWN_TEXT
  if (typeof value === 'string') return value.trim() === '' ? UNKNOWN_TEXT : value
  return String(value)
}

function basename(p: unknown): string {
  if (typeof p !== 'string' || p === '') return UNKNOWN_TEXT
  const parts = p.split(/[\\/]/)
  return parts[parts.length - 1] || UNKNOWN_TEXT
}

function shaOrNull(v: unknown): string | null {
  return typeof v === 'string' && v.length > 0 ? v : null
}

function asObject(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' ? (v as Record<string, unknown>) : {}
}

// ---------------------------------------------------------------------------
// 阶段行
// ---------------------------------------------------------------------------

export interface StageRow {
  key: string
  status: string
  reason: string | null
}

/**
 * 阶段行派生：
 *  - 顺序恒按 `STAGE_ORDER`；
 *  - 缺失阶段在「前序已失败」时补 `SKIPPED`（不得留白、不得当作 PASS）；
 *  - 失败原因透传给视图层。
 */
export function deriveStageRows(job: Record<string, unknown>): StageRow[] {
  const raw = asObject(job.stages)
  let failed = false
  return STAGE_ORDER.map((key) => {
    const has = Object.prototype.hasOwnProperty.call(raw, key)
    const value = has ? raw[key] : undefined
    if (!has || value === undefined) {
      return { key, status: failed ? 'SKIPPED' : 'SKIPPED', reason: null }
    }
    let status: string
    let reason: string | null
    if (typeof value === 'string') {
      // 兼容旧式字符串阶段：仅作展示，不视为对象契约
      status = value
      reason = null
    } else {
      const o = asObject(value)
      status = typeof o.status === 'string' ? o.status : 'UNKNOWN'
      reason = o.reason === null || o.reason === undefined ? null : String(o.reason)
    }
    if (status === 'FAIL') failed = true
    return { key, status, reason }
  })
}

// ---------------------------------------------------------------------------
// 状态视图
// ---------------------------------------------------------------------------

export interface StatusView {
  state: string
  label: string
  tone: StatusTone
  showSuccess: boolean
  targetLabel: string
  reason: string | null
}

function errorReason(job: Record<string, unknown>): string | null {
  const err = job.error
  if (err === null || err === undefined) return null
  if (typeof err === 'string') return err
  const o = asObject(err)
  const msg = o.message ?? o.code
  return msg === null || msg === undefined ? null : String(msg)
}

export function deriveStatusView(job: Record<string, unknown>): StatusView {
  const state = typeof job.state === 'string' ? job.state : 'unknown'
  const manual = job.manual_check
  const target = asObject(job.target)
  const targetLabel = formatUnknown(
    target.name_safe !== undefined ? target.name_safe : target.dir,
  )
  const reason = errorReason(job)

  // 人工检查要求优先于一切成功展示
  if (manual === 'required') {
    return { state, label: '待人工确认', tone: 'warn', showSuccess: false, targetLabel, reason }
  }
  switch (state) {
    case 'done':
      return { state, label: '部署成功', tone: 'ok', showSuccess: true, targetLabel, reason }
    case 'err':
      return { state, label: '部署失败', tone: 'error', showSuccess: false, targetLabel, reason }
    case 'unconfirmed':
      return { state, label: '待确认', tone: 'warn', showSuccess: false, targetLabel, reason }
    case 'recovery_pending':
      return { state, label: '待恢复', tone: 'warn', showSuccess: false, targetLabel, reason }
    case 'cancelled':
      return { state, label: '已取消', tone: 'warn', showSuccess: false, targetLabel, reason }
    case 'timeout':
      return { state, label: '已超时', tone: 'warn', showSuccess: false, targetLabel, reason }
    case 'running':
      return { state, label: '部署中', tone: 'ok', showSuccess: false, targetLabel, reason }
    default:
      return { state, label: '状态未知', tone: 'unknown', showSuccess: false, targetLabel, reason }
  }
}

// ---------------------------------------------------------------------------
// 产物行
// ---------------------------------------------------------------------------

export interface ArtifactRow {
  key: string
  name: string
  sha256: string | null
  display: string
}

/**
 * 产物行派生：来源与报告恒有行（缺失时 SHA 为 `null`、显示为占位符），
 * **不得编造 SHA**，也不得把 `undefined`/`null` 直接渲染给用户。
 */
export function deriveArtifacts(job: Record<string, unknown>): ArtifactRow[] {
  const source = asObject(job.source)
  const report = asObject(job.report)
  const rows: ArtifactRow[] = [
    {
      key: 'source',
      name: basename(source.path),
      sha256: shaOrNull(source.sha256),
      display: formatUnknown(source.sha256),
    },
    {
      key: 'report',
      name: basename(report.path),
      sha256: shaOrNull(report.sha256),
      display: formatUnknown(report.sha256),
    },
  ]
  const list = Array.isArray(job.artifacts) ? job.artifacts : []
  for (const item of list) {
    const a = asObject(item)
    rows.push({
      key: `artifact:${String(a.name ?? '')}`,
      name: formatUnknown(a.name),
      sha256: shaOrNull(a.sha256),
      display: formatUnknown(a.sha256),
    })
  }
  return rows
}

// ---------------------------------------------------------------------------
// D6-04 编译期契约样本
// ---------------------------------------------------------------------------
// 该常量**不参与运行时**，只用于让 `tsc --noEmit` 校验「真实响应样本可赋给
// PtradeDeployJob」。命令见 P3-IMPL-RECORD §S1.4（无 tsconfig，用显式参数）。
// 注意：本文件不做 node 运行检查的入口，故此处用**无扩展名**导入（tsc 需要）。
const COMPILE_ONLY_SAMPLE: PtradeDeployJob = {
  job_id: 'sample',
  kind: 'ptrade_deploy',
  state: 'done',
  error: null,
  params: { name: 'demo' },
  stages: {
    P0_preflight: { status: 'PASS', reason: null },
    P5_gates: { status: 'FAIL', reason: '资金矩阵校验未通过' },
  },
  artifacts: [],
  backup: null,
  archive: null,
  manual_check_path: null,
  manual_check: 'none',
  intent: 'none',
  exit_code: 0,
  source: { path: '/p/demo_ptrade.py', sha256: 'a'.repeat(64) },
  report: null,
  target: { dir: '/Demo/demo', name_safe: 'demo' },
  target_key: '/Demo/demo',
}

/** 仅用于避免「声明未使用」告警；运行时无副作用 */
export function __compileOnlySample(): PtradeDeployJob {
  return COMPILE_ONLY_SAMPLE
}

// 受管诊断没有作业，不复用作业终态或产物派生。
export function deriveDiagnostic(error: unknown) {
  const e = error as { status?: number; detail?: { error?: { code?: string; detail?: Record<string, unknown> } } }
  const d = e?.detail?.error?.detail
  if (e?.status !== 409 || e?.detail?.error?.code !== 'HANDOFF_DEGRADED_BLOCKED'
      || d?.status !== 'VALID_DEGRADED' || d.deployment !== 'NOT_RUN'
      || typeof d.event_id !== 'string' || !/^[0-9a-f]{32}$/.test(d.event_id)) return null
  const ack = ['absent', 'recorded', 'write_failed'].find(x => x === d.ack_state) || 'unknown'
  return { event: d.event_id, ack, days: Number.isInteger(d.days) ? d.days : '未知',
    differences: Number.isInteger(d.differences) ? d.differences : '未知' }
}
