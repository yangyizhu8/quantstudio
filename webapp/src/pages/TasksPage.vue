<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type DaemonStatusInfo, type TaskInfo, type TaskJob, type SyncView } from '../api/client'

const diagnosis = ref<SyncView | null>(null)
const diagnosisError = ref('')
const diagnosing = ref(false)
let generation = 0

async function refreshDiagnosis() {
  if (diagnosing.value) return
  const current = ++generation
  diagnosis.value = null
  diagnosisError.value = ''
  diagnosing.value = true
  try {
    const view = await api.syncDiagnosis()
    if (current === generation) diagnosis.value = view
  } catch (e) {
    if (current === generation) {
      diagnosisError.value = e instanceof ApiError && e.status === 404
        ? '当前版本不支持只读诊断' : describe(e)
    }
  } finally {
    if (current === generation) diagnosing.value = false
  }
}

const tasks = ref<TaskInfo[]>([])
const jobs = ref<TaskJob[]>([])
const daemon = ref<DaemonStatusInfo | null>(null)
const errorCode = ref('')
const errorMsg = ref('')
const busy = ref('')
let timer: number | undefined

function describe(e: unknown): string {
  const err = e as ApiError
  return `${err.code}（HTTP ${err.status}）`
}

async function load() {
  try {
    const [t, d] = await Promise.all([api.tasks(), api.daemonStatus()])
    tasks.value = t.tasks
    jobs.value = t.jobs
    daemon.value = d
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `加载失败：${describe(e)}`
  }
}

function schedule() {
  if (timer !== undefined) window.clearTimeout(timer)
  timer = window.setTimeout(async () => { await load(); schedule() }, 1500)
}

async function runTask(name: string) {
  if (!window.confirm(`执行任务 ${name}？将写入采集数据。`)) return
  busy.value = name
  errorCode.value = ''
  try {
    await api.runTask(name)
    await load()
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `执行失败：${describe(e)}`
  } finally { busy.value = '' }
}

async function cancelJob(id: string) {
  if (!window.confirm('取消该任务？')) return
  try { await api.cancelTask(id); await load() }
  catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `取消失败：${describe(e)}` }
}

async function confirmJob(id: string) {
  try { await api.confirmTask(id); await load() }
  catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `确认失败：${describe(e)}` }
}

async function daemonAction(kind: 'start' | 'stop' | 'once') {
  if (!window.confirm(`daemon ${kind}？该操作需要 X-Confirm。`)) return
  errorCode.value = ''
  try {
    if (kind === 'start') await api.daemonStart()
    else if (kind === 'stop') await api.daemonStop()
    else await api.daemonOnce()
    await load()
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `daemon ${kind} 失败：${describe(e)}`
  }
}

const identity = computed(() => daemon.value?.identity || 'unknown')
onMounted(async () => { void refreshDiagnosis(); await load(); schedule() })
onBeforeUnmount(() => { ++generation; if (timer !== undefined) window.clearTimeout(timer) })
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="TASKS" title="采集任务"
                description="daemon 生命周期 · 任务执行/取消 · 终态确认" />

    <section class="qs-card qs-card--table" aria-label="只读诊断">
      <div class="qs-toolbar">
        <h2 class="qs-card-title">同步诊断</h2>
        <span class="qs-spacer" />
        <button class="qs-btn" :disabled="diagnosing" @click="refreshDiagnosis">刷新诊断</button>
      </div>
      <p v-if="diagnosing" role="status">正在核对同步证据…</p>
      <p v-else-if="diagnosisError" role="alert">{{ diagnosisError }}</p>
      <template v-else-if="diagnosis">
        <p role="status">{{ diagnosis.state }} · {{ diagnosis.reason ?? '已读取' }}
          · 观察时间 {{ diagnosis.as_of ?? '待核' }}</p>
        <p class="qs-meta">读取 {{ diagnosis.reads.attempts ?? '待核' }} 次 · 未访问 {{ diagnosis.reads.unvisited ?? '待核' }}
          · 停止原因 {{ diagnosis.reads.stopped ?? '—' }} · 枚举 {{ diagnosis.scope.inventory_status ?? '待核' }}
          · 归属 {{ diagnosis.scope.watermarks?.join('、') || '待核' }}</p>
        <div style="overflow-x:auto" v-if="diagnosis.items.length">
          <table class="qs-table diagnosis-table">
            <thead><tr><th>任务与来源</th><th>正式水位</th><th>本地业务止点</th><th>原始值与采样</th>
              <th>本地比较与时效</th><th>云端比较</th><th>覆盖与质量门</th><th>证据状态</th></tr></thead>
            <tbody>
              <tr v-for="row in diagnosis.items" :key="row.ordinal">
                <td>{{ row.ordinal + 1 }} · {{ row.task }}<br>{{ row.key.join(' · ') }}</td>
                <td>{{ row.committed_watermark ?? '待核' }}</td>
                <td>{{ row.session_max ?? '待核' }}</td>
                <td>{{ row.db_max_raw ?? '待核' }}<br>{{ row.observed_at ?? '待核' }}<br>{{ row.outside_session }}</td>
                <td>本地比较 {{ row.comparison ?? '待核' }}<br>时效 {{ row.freshness ?? '待核' }}</td>
                <td>原值 {{ row.cloud_comparison ?? '待核' }}
                  <template v-if="row.cloud_g2">
                    <br>{{ row.cloud_g2.raw_cloud_comparison }} → {{ row.cloud_g2.display_cloud_comparison }}
                    {{ row.cloud_g2.display_label_zh }}
                    <p>{{ row.cloud_g2.footnote_code }} {{ row.cloud_g2.footnote_zh }}</p>
                  </template>
                </td>
                <td>覆盖 {{ row.coverage ?? '待核' }}<br>质量门 {{ row.quality_gate ?? '待核' }}</td>
                <td>{{ row.evidence_state ?? '待核' }} · {{ row.evidence_id }} {{ row.fact_version }}
                  <br>{{ row.review }} {{ row.reason_codes.join('、') }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </section>

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong><span>{{ errorMsg }}</span>
    </div>

    <div class="qs-toolbar">
      <span class="qs-meta">daemon identity: {{ identity }} · holder: {{ daemon?.holder?.busy ? 'busy' : 'free' }}</span>
      <span class="qs-spacer" />
      <button class="qs-btn" type="button" @click="daemonAction('start')">启动 daemon</button>
      <button class="qs-btn" type="button" @click="daemonAction('stop')">停止 daemon</button>
      <button class="qs-btn" type="button" @click="daemonAction('once')">单次执行（全部）</button>
    </div>

    <div class="qs-card qs-card--table">
      <div class="qs-card-title">任务（{{ tasks.length }}）</div>
      <table class="qs-table">
        <thead><tr><th>名称</th><th>表</th><th>源</th><th>频率</th><th>启用</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="t in tasks" :key="t.name">
            <td>{{ t.name }}</td><td>{{ t.table }}</td><td>{{ t.source }}</td>
            <td>{{ t.freq }}</td><td>{{ t.enabled ? '是' : '否' }}</td>
            <td>
              <button class="qs-btn" type="button" :disabled="busy === t.name"
                      @click="runTask(t.name)">执行</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="qs-card qs-card--table">
      <div class="qs-card-title">任务作业（{{ jobs.length }}）</div>
      <table class="qs-table">
        <thead><tr><th>Job</th><th>任务</th><th>状态</th><th>退出码</th><th>错误</th><th>已确认</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="j in jobs" :key="j.job_id">
            <td>{{ j.job_id }}</td><td>{{ j.task || 'ALL' }}</td><td>{{ j.state }}</td>
            <td>{{ j.exit_code ?? '-' }}</td><td>{{ j.error_code || '-' }}</td>
            <td>{{ j.confirmed ? '是' : '否' }}</td>
            <td>
              <button class="qs-btn" type="button"
                      :disabled="['done','err','cancelled','recovered_dead'].includes(j.state)"
                      @click="cancelJob(j.job_id)">取消</button>
              <button class="qs-btn" type="button"
                      :disabled="!['done','err','cancelled','recovered_dead'].includes(j.state) || j.confirmed"
                      @click="confirmJob(j.job_id)">确认</button>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!jobs.length" class="qs-empty-hint">尚未执行任务</p>
    </div>
  </section>
</template>

<style scoped>
.diagnosis-table { table-layout: fixed; width: 100%; min-width: 1080px; }
.diagnosis-table :is(th, td) { white-space: normal; overflow-wrap: anywhere; vertical-align: top; line-height: 1.65; }
.diagnosis-table th:first-child { width: 15%; }
.diagnosis-table th:nth-child(6) { width: 22%; }
.diagnosis-table p { margin: 4px 0 0; }
</style>
