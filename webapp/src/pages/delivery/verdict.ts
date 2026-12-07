/**
 * 交付校验判定纯函数（无 Vue 依赖）。
 *
 * 分支次序（P4-IMPL-PLAN v2 §7 / PREFLIGHT §3.5）：
 *   1. cancelled 先于通用失败（取消不是失败）
 *   2. error 码
 *   3. 未终态
 *   4. 报告的 ok
 *
 * 只做「展示判定」，不计算业务结论；结论一律来自服务端报告。
 */

export type VerdictTone = 'ok' | 'warn' | 'err' | 'idle'

export interface VerdictView {
  state: string
  label: string
  tone: VerdictTone
  showSuccess: boolean
  reason: string
}

const STATE_LABEL: Record<string, [string, VerdictTone]> = {
  running: ['校验中', 'idle'],
  done: ['已完成', 'ok'],
  err: ['失败', 'err'],
  cancelled: ['已取消', 'warn']
}

export function formatUnknown(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string' && value.trim() === '') return '—'
  return String(value)
}

export function deriveVerdict(job: Record<string, unknown> | null | undefined): VerdictView {
  const j = job || {}
  const state = typeof j.state === 'string' ? j.state : 'unknown'
  const err = (j.error || null) as { code?: string; message?: string } | null

  // 1) cancelled 先于通用失败
  if (state === 'cancelled') {
    const confirmed = j.exit_confirmed === true
    return {
      state,
      label: '已取消',
      tone: 'warn',
      showSuccess: false,
      reason: confirmed ? '作业已取消' : '作业已取消，但进程退出未确认'
    }
  }

  // 2) 显式错误
  if (err && err.code) {
    return {
      state,
      label: '失败',
      tone: 'err',
      showSuccess: false,
      reason: `${err.code}${err.message ? '：' + err.message : ''}`
    }
  }

  // 3) 未终态
  if (state === 'running' || state === 'unknown') {
    return {
      state,
      label: STATE_LABEL[state]?.[0] ?? '校验中',
      tone: 'idle',
      showSuccess: false,
      reason: '等待校验结果'
    }
  }

  // 4) 终态按结果
  if (state === 'done') {
    return { state, label: '已完成', tone: 'ok', showSuccess: true, reason: '' }
  }
  if (state === 'err') {
    return { state, label: '失败', tone: 'err', showSuccess: false, reason: '校验未通过' }
  }

  return {
    state,
    label: STATE_LABEL[state]?.[0] ?? formatUnknown(state),
    tone: STATE_LABEL[state]?.[1] ?? 'idle',
    showSuccess: false,
    reason: ''
  }
}

export interface ReadingRow {
  key: string
  label: string
  value: string
}

/** 报告读数行：只展示结构化的四类读数，不展示原始 JSON。 */
export function deriveReadings(report: Record<string, unknown> | null | undefined): ReadingRow[] {
  const r = report || {}
  const rows: ReadingRow[] = []
  const push = (key: string, label: string, v: unknown) => {
    rows.push({ key, label, value: formatUnknown(v) })
  }
  const db = (r.db || {}) as Record<string, unknown>
  push('db.tables', '数据库表数', db.tables)
  push('db.readings', '数据库读数', db.readings)
  const schema = (r.schema || {}) as Record<string, unknown>
  push('schema.state', 'schema 状态', schema.state)
  push('manifest.version', 'manifest 版本', (r.manifest as Record<string, unknown>)?.version)
  push('integrity.ok', '完整性', (r.integrity as Record<string, unknown>)?.ok)
  return rows
}
