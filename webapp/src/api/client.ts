/** 本机 API 客户端：token 来自 localStorage（或截图注入的 __QS_TOKEN__）。 */
const TOKEN_KEY = 'qs_token'

export type ManagedRequest =
  | { managed_task: string; action: 'inspect' }
  | { managed_task: string; action: 'ack_degraded'; event_id: string }
  | { managed_task: string; action: 'deploy'; confirm_managed: true
      ack: { overwrite: true; archive: true; no_auto_rollback: true } }

export class ApiError extends Error {
  code: string
  status: number
  detail: unknown

  constructor(code: string, status: number, detail: unknown = null) {
    super(code)
    this.code = code
    this.status = status
    this.detail = detail
  }
}

function token(): string {
  return localStorage.getItem(TOKEN_KEY)
    || (window as unknown as { __QS_TOKEN__?: string }).__QS_TOKEN__
    || ''
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const resp = await fetch(path, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      'X-Web-Token': token(),
      ...(init.headers || {})
    }
  })
  if (!resp.ok) {
    let body: { error?: { code?: string } } | null = null
    try { body = await resp.json() } catch { body = null }
    throw new ApiError(body?.error?.code || `HTTP_${resp.status}`, resp.status, body)
  }
  return resp.json() as Promise<T>
}

export interface TableInfo { name: string; columns: string[] }
export interface HealthInfo {
  status: string; version: string; build_present: boolean
  /** 运行模式；fixture 入口为 'fixture'，生产只读入口为 'production-readonly'。缺失即视为未知 */
  mode?: string
}
export interface QueryResult {
  columns: string[]; rows: unknown[][]; row_count: number; truncated: boolean; elapsed_ms: number
}
export interface AuditStatus {
  job_id: string; state: 'running' | 'unconfirmed' | 'done' | 'err'; terminal: boolean
  result: null | { checks_run: number; passed: boolean; table_ok: boolean; global_ok: boolean; issues: Array<Record<string, unknown>> }
  error: null | { code: string; message?: string }
}
export interface QuarantineStats {
  total: number; by_status: Record<string, number>; by_table: Record<string, number>
  by_reason: Record<string, number>; oldest_ts: string | null
}
export interface QuarantineRecord {
  quarantine_id: number; batch_id: string; table_name: string; source: string
  original_payload: string; failed_rules: unknown; status: string; ingested_at: string
  [key: string]: unknown
}

export interface DaemonStatusInfo {
  daemon: null | { pid: number; status: string; instance_token: string; started_at: string; [key: string]: unknown }
  identity: 'alive' | 'stale' | 'denied' | 'unknown'
  holder: { busy: boolean; verdict: string; holder: null | Record<string, unknown> }
  source_path: string
}
export interface TaskInfo { name: string; enabled: boolean; source: string; table: string; freq: string }
export interface TaskJob {
  job_id: string; task: string | null; state: string; pid: number; exit_code: number | null
  started_at: string; finished_at: string | null; error_code: string | null; confirmed: boolean
}
export interface ExportArtifact { name: string; sha256: string; bytes: number }
export interface ExportJob {
  job_id: string; type: string; state: string; params: { codes: string[]; freqs: string[] }
  exit_code: number | null; error: string | null; created_at: string; finished_at: string | null
  artifacts: ExportArtifact[]
}
export interface StrategyInfo { path: string; name: string; sha256: string }
export interface BacktestJob {
  job_id: string; state: string; error: string | null; exit_code: number | null
  params: Record<string, unknown>; source_sha256?: string
  progress: null | { current?: number; total?: number; date?: string }
  artifacts: ExportArtifact[]
  metrics: null | { summary: Record<string, unknown>; round_trips: Array<Record<string, unknown>> }
}
export interface QmtConvertJob {
  job_id: string; kind: string; state: string; error: string | null
  params: Record<string, unknown>; run_card_status: string | null
  progress: null | { stage?: string; percent?: number }
  product: null | { name: string; path: string; sha256: string; bytes: number }
  artifacts: ExportArtifact[]
}
export interface QmtProduct {
  source_kind: 'conversion' | 'legacy'; conversion_job_id: string | null
  strategy_id: string; product: string; path: string; sha256: string
  run_card_status: string | null; created_at: string | null
  legacy?: boolean; source_time?: string
}
export interface PtradeConvertJob {
  job_id: string; kind: string; state: string; error: string | null
  params: Record<string, unknown>; report_status: string | null
  progress: null | { stage?: string; percent?: number }
  smoke: null | { requested: boolean; db_path_used: string | null; status: string | null
    stop_collection: boolean }
  artifacts: ExportArtifact[]
  run_card_status?: string | null
}
export interface PtradeDeployProduct {
  name: string; strategy_id: string; path: string; sha256: string
  mtime: number; gen_sidecar: boolean
}
export interface PtradeStage {
  status: string;
  reason: string | null;
  details?: unknown;
}

export interface PtradeDeployJob {
  job_id: string; kind: string; state: string; error: string | null
  params: Record<string, unknown>
  // P3-6：与后端真实对象形一致（原先误标为 Record<string, string>，会把
  // {status, reason, details} 当成字符串消费，页面因此显示不出失败原因）
  stages: Record<string, PtradeStage>
  artifacts: ExportArtifact[]
  backup: null | { dir: string; files: Array<{ name: string; sha256: string }> }
  archive: null | { dir: string; versions: Array<Record<string, unknown>> }
  manual_check_path: string | null
  manual_check?: 'required' | 'none' | null
  // 服务端计算：当前 job.json 原始字节的 SHA-256，供解除入口回传
  snapshot_sha256?: string | null
  // 丙项：人工检查解除记录（服务端生成，前端只读展示）
  resolution?: null | {
    verdict: 'rebuilt' | 'released'
    disposition?: string
    by: string; at: string; basis: string
    before_snapshot_sha256: string
    request_fingerprint?: string
    exit_confirmed: boolean
    released?: boolean
    target_check?: { checked: boolean; problems: string[] }
  }
  intent?: 'cancel' | 'timeout' | 'none' | 'unknown'
  exit_code?: number | null
  source?: { path: string; sha256: string } | null
  report?: { path: string; sha256: string } | null
  target?: { dir: string; name_safe: string; output_root?: string } | null
  target_key?: string | null
}
export interface QmtDeployJob {
  job_id: string; kind: string; state: string; error: string | null
  params: Record<string, unknown>; target: null | { root: string; path: string; existed: boolean
    preexisting_sha256: string | null }
  backup: null | { path: string; sha256: string }
  artifacts: ExportArtifact[]
}

function danger<T>(path: string, init: RequestInit = {}): Promise<T> {
  return request<T>(path, {
    ...init,
    headers: { 'X-Confirm': 'true', ...(init.headers || {}) }
  })
}

export interface SyncRow {
  ordinal: number
  task: string
  key: string[]
  committed_watermark: string | number | null
  session_max: string | number | null
  db_max_raw: string | number | null
  observed_at: string | null
  evidence_id: string | null
  fact_version: string | null
  outside_session: string | null
  comparison: string | null
  freshness: string | null
  cloud_comparison: string | null
  coverage: string | null
  quality_gate: string | null
  evidence_state: string | null
  reason_codes: string[]
  review: string | null
  cloud_g2: null | {
    raw_cloud_comparison: string
    display_cloud_comparison: string
    display_label_zh: string
    footnote_code: string | null
    footnote_zh: string | null
  }
}
export interface SyncView {
  state: 'OK' | 'PARTIAL' | 'UNAVAILABLE'
  reason: string | null
  as_of: string | null
  items: SyncRow[]
  reads: { attempts?: number; stopped?: string; unvisited?: number }
  scope: { inventory_status?: string; watermarks?: string[] }
}

async function syncDiagnosis(): Promise<SyncView> {
  try {
    return await request<SyncView>('/api/sync/diagnosis', { cache: 'no-store' })
  } catch (e) {
    if (e instanceof ApiError && e.status === 503) {
      const detail = e.detail as SyncView | null
      if (detail?.state === 'UNAVAILABLE' && Array.isArray(detail.items)) return detail
    }
    throw e
  }
}

export const api = {
  syncDiagnosis,
  healthz: () => request<HealthInfo>('/api/healthz'),
  tables: () => request<{ tables: TableInfo[] }>('/api/browser/tables'),
  query: (sql: string) => request<QueryResult>('/api/browser/query',
    { method: 'POST', body: JSON.stringify({ sql }) }),
  startAudit: () => request<{ job_id: string; state: string }>('/api/quality/audit',
    { method: 'POST', body: '{}' }),
  startChecks: (ids: number[] = [1, 2, 3, 4, 5, 6, 7, 8, 9]) =>
    request<{ job_id: string; state: string }>('/api/quality/checks',
      { method: 'POST', body: JSON.stringify({ check_ids: ids }) }),
  auditStatus: (id: string) => request<AuditStatus>(`/api/quality/audit/${id}`),
  checksStatus: (id: string) => request<AuditStatus>(`/api/quality/checks/${id}`),
  quarantineStats: () => request<QuarantineStats>('/api/quarantine/stats'),
  quarantineRecords: (params: { status?: string; table?: string } = {}) => {
    const q = new URLSearchParams()
    if (params.status) q.set('status', params.status)
    if (params.table) q.set('table', params.table)
    const suffix = q.toString() ? `?${q}` : ''
    return request<{ records: QuarantineRecord[]; total: number }>(`/api/quarantine/records${suffix}`)
  },
  daemonStatus: () => request<DaemonStatusInfo>('/api/daemon/status'),
  daemonStart: () => danger<Record<string, unknown>>('/api/daemon/start', { method: 'POST', body: '{}' }),
  daemonStop: () => danger<Record<string, unknown>>('/api/daemon/stop', { method: 'POST', body: '{}' }),
  daemonOnce: (task?: string) => danger<{ job_id: string; state: string; task: string | null }>(
    '/api/daemon/once', { method: 'POST', body: JSON.stringify({ task }) }),
  tasks: () => request<{ tasks: TaskInfo[] }>('/api/tasks'),
  runTask: (name: string) => danger<{ job_id: string; state: string; task: string }>(
    `/api/tasks/${encodeURIComponent(name)}/run`, { method: 'POST', body: '{}' }),
  taskStatus: (id: string) => request<TaskJob>(`/api/tasks/jobs/${id}`),
  cancelTask: (id: string) => danger<TaskJob>(`/api/tasks/jobs/${id}/cancel`, { method: 'POST', body: '{}' }),
  confirmTask: (id: string) => danger<TaskJob>(`/api/tasks/jobs/${id}/confirm`, { method: 'POST', body: '{}' }),
  getConfig: (name: string) => request<{ name: string; data: Record<string, unknown> }>(
    `/api/config/${encodeURIComponent(name)}`),
  saveConfig: (name: string, data: Record<string, unknown>) => danger<{ ok: boolean; backup: string | null }>(
    `/api/config/${encodeURIComponent(name)}`, { method: 'POST', body: JSON.stringify({ data }) }),
  rollbackConfig: (name: string) => danger<{ ok: boolean; from: string }>(
    `/api/config/${encodeURIComponent(name)}/rollback`, { method: 'POST', body: '{}' }),
  quarantineStatus: (ids: number[], status: string) => danger<{ ok: boolean; updated: number; backup: string }>(
    '/api/quarantine/status', { method: 'POST', body: JSON.stringify({ ids, status }) }),
  quarantineRollback: (backup: string) => danger<{ ok: boolean; restored: number }>(
    '/api/quarantine/status/rollback', { method: 'POST', body: JSON.stringify({ backup }) }),
  createExport: (params: { type: 'kline'; codes: string[]; freqs: string[] }) =>
    danger<{ job_id: string; state: string; type: string }>(
      '/api/exports', { method: 'POST', body: JSON.stringify(params) }),
  exportStatus: (id: string) => request<ExportJob>(`/api/exports/${id}`),
  cancelExport: (id: string) => danger<ExportJob>(`/api/exports/${id}/cancel`,
    { method: 'POST', body: '{}' }),
  async downloadExport(id: string, name: string): Promise<{ blob: Blob; sha256: string }> {
    const resp = await fetch(`/api/exports/${id}/download/${name.split('/').map(encodeURIComponent).join('/')}`,
      { headers: { 'X-Web-Token': token() } })
    if (!resp.ok) {
      let body: { error?: { code?: string } } | null = null
      try { body = await resp.json() } catch { body = null }
      throw new ApiError(body?.error?.code || `HTTP_${resp.status}`, resp.status, body)
    }
    return { blob: await resp.blob(), sha256: resp.headers.get('X-Artifact-Sha256') || '' }
  },
  strategies: () => request<{ strategies: StrategyInfo[] }>('/api/backtests/strategies'),
  createBacktest: (params: { strategy: string; start: string; end: string; capital: number }) =>
    danger<{ job_id: string; state: string }>(
      '/api/backtests', { method: 'POST', body: JSON.stringify({ ...params, coexistence: true }) }),
  backtestStatus: (id: string) => request<BacktestJob>(`/api/backtests/${id}`),
  backtestData: (id: string) => request<Record<string, unknown>>(`/api/backtests/${id}/data`),
  backtestKline: (id: string, params: { start?: string; end?: string; code?: string } = {}) => {
    const q = new URLSearchParams()
    if (params.start) q.set('start', params.start)
    if (params.end) q.set('end', params.end)
    if (params.code) q.set('code', params.code)
    return request<{ series: Array<Record<string, unknown>>; trades: Array<Record<string, unknown>> }>(
      `/api/backtests/${id}/kline${q.toString() ? `?${q}` : ''}`)
  },
  cancelBacktest: (id: string) => danger<BacktestJob>(`/api/backtests/${id}/cancel`,
    { method: 'POST', body: '{}' }),
  async downloadBacktest(id: string, name: string): Promise<{ blob: Blob; sha256: string }> {
    const resp = await fetch(`/api/backtests/${id}/download/${name.split('/').map(encodeURIComponent).join('/')}`,
      { headers: { 'X-Web-Token': token() } })
    if (!resp.ok) {
      let body: { error?: { code?: string } } | null = null
      try { body = await resp.json() } catch { body = null }
      throw new ApiError(body?.error?.code || `HTTP_${resp.status}`, resp.status, body)
    }
    return { blob: await resp.blob(), sha256: resp.headers.get('X-Artifact-Sha256') || '' }
  },
  qmtStrategies: () => request<{ strategies: StrategyInfo[] }>('/api/converts/qmt/strategies'),
  ptradeStrategies: () => request<{ strategies: StrategyInfo[] }>('/api/converts/ptrade/strategies'),
  createPtradeConvert: (params: { strategy: string; start: string; end: string; smoke: boolean
    db_path?: string | null; exclude_bse?: boolean; etf_pool_start_date?: string | null
    engine_profile?: string | null; ack: { write_output: boolean; stop_collection?: boolean } }) =>
    danger<{ job_id: string; kind: string; state: string; report_status: null }>(
      '/api/converts/ptrade', { method: 'POST', body: JSON.stringify(params) }),
  ptradeConvertStatus: (id: string) => request<PtradeConvertJob>(`/api/converts/ptrade/${id}`),
  cancelPtradeConvert: (id: string) => danger<PtradeConvertJob>(
    `/api/converts/ptrade/${id}/cancel`, { method: 'POST', body: '{}' }),
  createQmtConvert: (params: { strategy: string; ack_write_output: boolean }) =>
    danger<{ job_id: string; state: string; kind: string }>(
      '/api/converts/qmt', { method: 'POST', body: JSON.stringify(params) }),
  qmtConvertStatus: (id: string) => request<QmtConvertJob>(`/api/converts/qmt/${id}`),
  cancelQmtConvert: (id: string) => danger<QmtConvertJob>(`/api/converts/qmt/${id}/cancel`,
    { method: 'POST', body: '{}' }),
  qmtTarget: () => request<{ configured: boolean; target: string | null; count: number }>(
    '/api/deploys/qmt/target'),
  qmtProducts: () => request<{ products: QmtProduct[] }>('/api/deploys/qmt/products'),
  createQmtDeploy: (params: { conversion_job_id?: string; legacy_product?: string
    ack_overwrite: boolean; ack_no_auto_rollback: boolean; ack_legacy?: boolean }) =>
    danger<{ job_id: string; state: string; kind: string }>(
      '/api/deploys/qmt', { method: 'POST', body: JSON.stringify(params) }),
  ptradeDeployProducts: () => request<{ products: PtradeDeployProduct[] }>(
    '/api/deploys/ptrade/products'),
  managedPtrade: (params: ManagedRequest) =>
    danger<{ status: 'VALID_PASS' } | { job_id: string }>(
      '/api/deploys/ptrade', { method: 'POST', body: JSON.stringify(params) }),
  createPtradeDeploy: (params: { product_path: string; profile: string
    keep_versions: number | null; ack: { overwrite: boolean; archive: boolean
      no_auto_rollback: boolean } }) => danger<{ job_id: string; kind: string; state: string }>(
      '/api/deploys/ptrade', { method: 'POST', body: JSON.stringify(params) }),
  ptradeDeployStatus: (id: string) => request<PtradeDeployJob>(
    `/api/deploys/ptrade/${id}`),
  cancelPtradeDeploy: (id: string) => danger<PtradeDeployJob>(
    `/api/deploys/ptrade/${id}/cancel`, { method: 'POST', body: '{}' }),
  // P4 verify-only 操作面：只读 + 建作业 + 取消。无 export / import。
  deliveryInfo: () => request<Record<string, unknown>>('/api/deliveries/info'),
  deliveryVerify: (packageDir: string) => danger<Record<string, unknown>>(
    '/api/deliveries/verify',
    { method: 'POST', body: JSON.stringify({ package_dir: packageDir }) }),
  deliveryJob: (id: string) => request<Record<string, unknown>>(`/api/deliveries/${id}`),
  deliveryReport: (id: string) => request<Record<string, unknown>>(
    `/api/deliveries/${id}/report`),
  deliveryCancel: (id: string) => danger<Record<string, unknown>>(
    `/api/deliveries/${id}/cancel`, { method: 'POST', body: '{}' }),
  // 丙项：人工检查解除。只提交 job_id，不传路径；必须带 X-Confirm。
  // before_snapshot_sha256 是修改前 job.json 原始字节的哈希（非目标目录哈希）。
  resolvePtradeDeploy: (id: string, params: {
    disposition: 'keep_and_fix'; by: string; basis: string
    before_snapshot_sha256: string; confirm: true
  }) => danger<PtradeDeployJob>(
    `/api/deploys/ptrade/${id}/resolve`,
    { method: 'POST', body: JSON.stringify(params) }),
  qmtDeployStatus: (id: string) => request<QmtDeployJob>(`/api/deploys/qmt/${id}`),
  cancelQmtDeploy: (id: string) => danger<QmtDeployJob>(`/api/deploys/qmt/${id}/cancel`,
    { method: 'POST', body: '{}' })
}
