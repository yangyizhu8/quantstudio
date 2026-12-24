<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
// P3-4：展示派生与渲染分离——状态/阶段/产物的展示规则由 deployFollow 统一决定，
// 页面只负责渲染，避免同一规则在模板里再写一遍而漂移。
import { deriveDiagnostic, deriveArtifacts, deriveStageRows, deriveStatusView } from './deployFollow'

const ptradeView = computed(() =>
  deriveStatusView((ptradeJob.value || {}) as unknown as Record<string, unknown>))
const stageRows = computed(() =>
  deriveStageRows((ptradeJob.value || {}) as unknown as Record<string, unknown>))
const artifactRows = computed(() =>
  deriveArtifacts((ptradeJob.value || {}) as unknown as Record<string, unknown>))

// 丙项：人工检查解除。不追认成功（服务端落 err），前端只负责收集 by／basis。
// before_snapshot_sha256 取自服务端只读字段 snapshot_sha256，前端不自己算。
async function doResolve() {
  const job = ptradeJob.value
  if (!job || !job.snapshot_sha256) { window.alert('缺少快照哈希，请刷新后重试'); return }
  const by = window.prompt('执行人（声明，非认证）') || ''
  if (!by.trim()) return
  const basis = window.prompt('处置依据（至少 8 个字符）') || ''
  if (basis.trim().length < 8) { window.alert('处置依据至少 8 个字符'); return }
  if (!window.confirm('确认解除？解除后状态为 err，不追认成功。')) return
  try {
    ptradeJob.value = await api.resolvePtradeDeploy(job.job_id, {
      disposition: 'keep_and_fix', by: by.trim(), basis: basis.trim(),
      before_snapshot_sha256: job.snapshot_sha256, confirm: true
    })
  } catch (e) {
    window.alert('解除失败：' + (e instanceof ApiError ? e.message : String(e)))
  }
}
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type PtradeDeployJob, type PtradeDeployProduct,
  type QmtDeployJob, type QmtProduct } from '../api/client'

type Mode = 'qmt' | 'ptrade'
const mode = ref<Mode>('qmt')
const products = ref<QmtProduct[]>([])
const selected = ref('')
const target = ref<{ configured: boolean; target: string | null; count: number } | null>(null)
const job = ref<QmtDeployJob | null>(null)
const ptradeProducts = ref<PtradeDeployProduct[]>([])
const ptradeSelected = ref('')
const ptradeJob = ref<PtradeDeployJob | null>(null)
const profile = ref('daily_eod_1450')
const keepVersions = ref<number | null>(null)
const errorCode = ref('')
const errorMsg = ref('')
const showConfirm = ref(false)
const ackOverwrite = ref(false)
const ackNoRollback = ref(false)
const ackLegacy = ref(false)
const ackArchive = ref(false)
let timer: number | undefined

function describe(e: unknown): string {
  const err = e as ApiError
  return `${err.code}（HTTP ${err.status}）`
}
function productKey(p: QmtProduct): string { return p.conversion_job_id || p.path }
const selectedProduct = computed(() => products.value.find(p => productKey(p) === selected.value) || null)
const selectedPtrade = computed(() => ptradeProducts.value.find(p => p.path === ptradeSelected.value) || null)

async function load() {
  try {
    if (mode.value === 'qmt') {
      target.value = await api.qmtTarget()
      const r = await api.qmtProducts()
      products.value = r.products
      if (!selected.value && r.products.length) selected.value = productKey(r.products[0])
    } else {
      const r = await api.ptradeDeployProducts()
      ptradeProducts.value = r.products
      if (!ptradeSelected.value && r.products.length) ptradeSelected.value = r.products[0].path
    }
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `加载失败：${describe(e)}`
  }
}

const taskId = ref('')
const managedReady = ref(false)
const busy = ref(false)
const diagnostic = ref<ReturnType<typeof deriveDiagnostic>>(null)
watch(taskId, () => { diagnostic.value = null; managedReady.value = false; showConfirm.value = false })
async function manage(action: 'inspect' | 'ack_degraded' | 'deploy') {
  if (busy.value || !taskId.value) return
  const managed_task = taskId.value
  const event = diagnostic.value?.event
  if (action === 'ack_degraded' && (!event || !window.confirm('仅知悉本次差异，禁止部署。确认知悉？'))) return
  if (action === 'deploy' && (!managedReady.value || !ackOverwrite.value || !ackArchive.value || !ackNoRollback.value)) return
  busy.value = true
  errorCode.value = errorMsg.value = ''
  managedReady.value = false
  diagnostic.value = null
  ptradeJob.value = null
  try {
    const result = await api.managedPtrade(action === 'deploy'
      ? { managed_task, action, confirm_managed: true, ack: { overwrite: true, archive: true, no_auto_rollback: true } }
      : action === 'ack_degraded' ? { managed_task, action, event_id: event! } : { managed_task, action })
    if ('job_id' in result) {
      ptradeJob.value = await api.ptradeDeployStatus(result.job_id)
      schedule()
    } else managedReady.value = result.status === 'VALID_PASS'
  } catch (e) {
    diagnostic.value = deriveDiagnostic(e)
    errorCode.value = (e as ApiError).code || 'UNKNOWN'
    errorMsg.value = describe(e)
  } finally { busy.value = false }
}

function openConfirm() {
  if (mode.value === 'qmt') {
    if (!selected.value || !selectedProduct.value) {
      errorCode.value = 'VALIDATION'; errorMsg.value = '请选择转换产物'; return
    }
    if (!target.value?.configured) {
      errorCode.value = 'DEPLOY_TARGET_NOT_CONFIGURED'; errorMsg.value = 'QMT 部署目录未配置'; return
    }
    ackLegacy.value = false
  } else {
    if (taskId.value) {
      if (!managedReady.value) return
    } else if (!selectedPtrade.value) {
      errorCode.value = 'VALIDATION'; errorMsg.value = '请选择 PTrade 产物'; return
    }
    if (!taskId.value && !selectedPtrade.value?.gen_sidecar) {
      errorCode.value = 'LEGACY_ACK_REQUIRED'; errorMsg.value = '无 GEN sidecar，默认拒绝'; return
    }
    ackArchive.value = false
  }
  ackOverwrite.value = false
  ackNoRollback.value = false
  showConfirm.value = true
}

async function confirmRun() {
  if (!ackOverwrite.value || !ackNoRollback.value) return
  showConfirm.value = false
  errorCode.value = ''
  try {
    if (mode.value === 'qmt') {
      const p = selectedProduct.value
      if (!p || (p.source_kind === 'legacy' && !ackLegacy.value)) return
      const r = await api.createQmtDeploy({
        ...(p.source_kind === 'legacy'
          ? { legacy_product: p.path, ack_legacy: true }
          : { conversion_job_id: p.conversion_job_id || '' }),
        ack_overwrite: true, ack_no_auto_rollback: true
      })
      job.value = await api.qmtDeployStatus(r.job_id)
    } else {
      if (taskId.value) return await manage('deploy')
      const p = selectedPtrade.value
      if (!p || !ackArchive.value) return
      const r = await api.createPtradeDeploy({
        product_path: p.path, profile: profile.value, keep_versions: keepVersions.value,
        ack: { overwrite: true, archive: true, no_auto_rollback: true }
      })
      ptradeJob.value = await api.ptradeDeployStatus(r.job_id)
    }
    schedule()
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `创建失败：${describe(e)}`
  }
}

async function refresh() {
  try {
    if (mode.value === 'qmt' && job.value) job.value = await api.qmtDeployStatus(job.value.job_id)
    if (mode.value === 'ptrade' && ptradeJob.value) ptradeJob.value = await api.ptradeDeployStatus(ptradeJob.value.job_id)
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `查询失败：${describe(e)}`
  }
}
function schedule() {
  if (timer !== undefined) window.clearTimeout(timer)
  timer = window.setTimeout(async () => { await refresh(); schedule() }, 1200)
}
async function cancel() {
  if (!window.confirm('取消部署？P6 写入中断将标记 unconfirmed，需人工检查。')) return
  try {
    if (mode.value === 'qmt' && job.value) job.value = await api.cancelQmtDeploy(job.value.job_id)
    if (mode.value === 'ptrade' && ptradeJob.value) ptradeJob.value = await api.cancelPtradeDeploy(ptradeJob.value.job_id)
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `取消失败：${describe(e)}`
  }
}
watch(mode, async () => { job.value = null; ptradeJob.value = null; await load() })
onMounted(async () => { await load(); schedule() })
onBeforeUnmount(() => { if (timer !== undefined) window.clearTimeout(timer) })
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="DEPLOY" title="策略部署"
                description="QMT 目标只读配置 · PTrade 固定 Demo_account_Real_account · 覆盖前备份" />
    <div v-if="errorCode" class="qs-banner qs-banner--error"><strong>{{ errorCode }}</strong><span>{{ errorMsg }}</span></div>

    <div class="qs-toolbar">
      <label class="qs-inline">目标：
        <select v-model="mode" class="qs-select">
          <option value="qmt">QMT</option>
          <option value="ptrade">PTrade</option>
        </select>
      </label>
    </div>

    <template v-if="mode === 'qmt'">
      <div class="qs-card">
        <div class="qs-card-title">部署目标（config/qmt_deploy.json）</div>
        <p class="qs-meta">{{ target?.configured ? target.target : '未配置（拒绝任意目标）' }}</p>
      </div>
      <div class="qs-toolbar">
        <label class="qs-inline">转换产物：
          <select v-model="selected" class="qs-select">
            <option v-for="p in products" :key="productKey(p)" :value="productKey(p)">
              [{{ p.source_kind === 'legacy' ? 'legacy qmt_import' : 'Web 转换' }}]
              {{ p.strategy_id }} · {{ p.product }}（{{ p.sha256.slice(0, 12) }}）
            </option>
          </select>
        </label>
        <button class="qs-btn qs-btn--primary" type="button" @click="openConfirm">部署</button>
        <button class="qs-btn" type="button" :disabled="!job || job.state !== 'running'" @click="cancel">取消</button>
      </div>
    </template>

    <template v-else>
      <div class="qs-card">
        <div class="qs-card-title">PTrade 部署（quickmode · 固定 Demo_account_Real_account）</div>
        <label>受管任务号 <input data-testid="managed-task" v-model="taskId" :disabled="busy" maxlength="64" /></label>
        <button class="qs-btn" :disabled="busy || !taskId" @click="manage('inspect')">核验受管任务</button>
        <p v-if="managedReady">VALID_PASS · 使用登记配置</p>
        <div v-if="diagnostic" role="alert" data-testid="diagnostic">
          HANDOFF_DEGRADED_BLOCKED · VALID_DEGRADED · 限本次双报告诊断，禁止部署。
          {{ diagnostic.days }} 天，{{ diagnostic.differences }} 项差异 · {{ diagnostic.ack }}
          <button class="qs-btn" :disabled="busy" @click="manage('ack_degraded')">仅知悉差异</button>
        </div>
        <p class="qs-meta">历史来源仅 output/ptrade_export 扫描结果；不接受 YAML/source/输出根。</p>
      </div>
      <div class="qs-toolbar">
        <label class="qs-inline">产物：
          <select v-model="ptradeSelected" class="qs-select">
            <option v-for="p in ptradeProducts" :key="p.path" :value="p.path">
              {{ p.name }}（{{ p.sha256.slice(0, 12) }}）{{ p.gen_sidecar ? '' : ' [LEGACY]' }}
            </option>
          </select>
        </label>
        <label class="qs-inline">档位：
          <select v-model="profile" class="qs-select">
            <option value="daily_eod_1450">daily_eod_1450</option>
            <option value="daily_open_0931">daily_open_0931</option>
            <option value="minute_keep">minute_keep</option>
          </select>
        </label>
        <label class="qs-inline">保留版本：
          <select v-model="keepVersions" class="qs-select">
            <option :value="null">不限</option>
            <option :value="10">10</option>
            <option :value="5">5</option>
          </select>
        </label>
        <button class="qs-btn qs-btn--primary" type="button" :disabled="busy || (!!taskId && !managedReady)" @click="openConfirm">部署</button>
        <button class="qs-btn" type="button" :disabled="!ptradeJob || ptradeJob.state !== 'running'" @click="cancel">取消</button>
      </div>
    </template>

    <div v-if="showConfirm" class="qs-card">
      <div class="qs-card-title">L2 危险操作确认（不可跳过）</div>
      <p v-if="mode === 'qmt'">将覆盖目标 QMT 文件；覆盖前备份；SHA 失败尝试恢复；成功后不自动回滚。</p>
      <p v-else>将写入 <code>Demo_account_Real_account/&lt;策略&gt;/</code>；旧版本移动到 <code>_archive/vNNN</code>；
        keep_versions 可选 10/5；成功后不自动回滚；P6 中断标记 unconfirmed。</p>
      <label><input v-model="ackOverwrite" type="checkbox" /> 我已了解将覆盖目标</label><br />
      <label><input v-model="ackNoRollback" type="checkbox" /> 我已了解成功后不自动回滚</label><br />
      <label v-if="mode === 'qmt' && selectedProduct?.source_kind === 'legacy'">
        <input v-model="ackLegacy" type="checkbox" /> 我已确认 legacy 来源
      </label>
      <label v-if="mode === 'ptrade'"><input v-model="ackArchive" type="checkbox" /> 我已了解将归档旧版本</label>
      <br /><br />
      <button class="qs-btn qs-btn--primary" type="button"
              :disabled="!ackOverwrite || !ackNoRollback || (mode === 'qmt' && selectedProduct?.source_kind === 'legacy' && !ackLegacy) || (mode === 'ptrade' && !ackArchive)"
              @click="confirmRun">确认并部署</button>
      <button class="qs-btn" type="button" @click="showConfirm = false">取消</button>
    </div>

    <!-- QMT 路径保持原样，不顺手重构 -->
    <div v-if="job" class="qs-card qs-card--table">
      <div class="qs-card-title">任务 {{ job.job_id }} · {{ job.state }}</div>
      <p class="qs-meta">错误：{{ job.error || '-' }}</p>
    </div>

    <!-- PTrade 路径：展示规则统一由 deployFollow 派生，页面只渲染 -->
    <div v-if="ptradeJob" class="qs-card qs-card--table">
      <div class="qs-card-title" data-testid="job-title">
        任务 <span data-testid="job-id">{{ ptradeJob.job_id }}</span> ·
        <span data-testid="job-status" :data-tone="ptradeView.tone">{{ ptradeView.label }}</span>
      </div>
      <p class="qs-meta" data-testid="job-target">目标：{{ ptradeView.targetLabel }}</p>
      <p class="qs-meta" data-testid="job-error">错误：{{ ptradeView.reason || '-' }}</p>
      <p class="qs-meta" data-testid="job-state">状态码：{{ ptradeView.state }}</p>
      <p v-if="ptradeJob.manual_check === 'required'" class="qs-meta" data-testid="manual-check">
        人工检查：必须先完成人工确认，不得视为成功
        <button class="qs-btn" type="button" data-testid="resolve-btn" @click="doResolve">
          解除人工检查
        </button>
      </p>
      <p v-if="ptradeJob.manual_check_path" class="qs-meta" data-testid="manual-path">
        人工检查入口：{{ ptradeJob.manual_check_path }}
      </p>
      <table v-if="stageRows.length" class="qs-table" data-testid="stage-table">
        <thead><tr><th>阶段</th><th>状态</th><th>原因</th></tr></thead>
        <tbody>
          <tr v-for="row in stageRows" :key="row.key"
              :data-stage="row.key" :data-status="row.status">
            <td>{{ row.key }}</td><td>{{ row.status }}</td><td>{{ row.reason || '—' }}</td>
          </tr>
        </tbody>
      </table>
      <table v-if="artifactRows.length" class="qs-table" data-testid="artifact-table">
        <thead><tr><th>产物</th><th>SHA-256</th></tr></thead>
        <tbody>
          <tr v-for="row in artifactRows" :key="row.key" :data-artifact="row.key">
            <td>{{ row.name }}</td><td>{{ row.display }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="ptradeJob.backup" class="qs-meta" data-testid="backup-dir">备份：{{ ptradeJob.backup.dir }}</p>
      <p v-if="ptradeJob.archive" class="qs-meta" data-testid="archive-dir">
        归档：{{ ptradeJob.archive.dir }}（{{ ptradeJob.archive.versions.length }} 版）
      </p>
    </div>
  </section>
</template>
