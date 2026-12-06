<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type BacktestJob, type StrategyInfo } from '../api/client'

const strategies = ref<StrategyInfo[]>([])
const strategy = ref('')
const start = ref('2026-01-01')
const end = ref('2026-04-29')
const capital = ref(100000)
const job = ref<BacktestJob | null>(null)
const errorCode = ref('')
const errorMsg = ref('')
const showConfirm = ref(false)
const ackStop = ref(false)
const ackNoRestart = ref(false)
let timer: number | undefined

function describe(e: unknown): string {
  const err = e as ApiError
  return `${err.code}（HTTP ${err.status}）`
}

async function loadStrategies() {
  try {
    const r = await api.strategies()
    strategies.value = r.strategies
    if (!strategy.value && r.strategies.length) strategy.value = r.strategies[0].path
  } catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `策略列表失败：${describe(e)}` }
}

function openConfirm() {
  if (!strategy.value) { errorCode.value = 'VALIDATION'; errorMsg.value = '请选择策略'; return }
  ackStop.value = false; ackNoRestart.value = false; showConfirm.value = true
}

async function confirmRun() {
  if (!ackStop.value || !ackNoRestart.value) return
  showConfirm.value = false
  errorCode.value = ''
  try {
    const r = await api.createBacktest({ strategy: strategy.value, start: start.value,
                                         end: end.value, capital: Number(capital.value) })
    job.value = await api.backtestStatus(r.job_id)
    schedule()
  } catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `创建失败：${describe(e)}` }
}

async function refresh() {
  if (!job.value) return
  try { job.value = await api.backtestStatus(job.value.job_id) }
  catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `查询失败：${describe(e)}` }
}

function schedule() {
  if (timer !== undefined) window.clearTimeout(timer)
  timer = window.setTimeout(async () => { await refresh(); schedule() }, 1200)
}

async function cancel() {
  if (!job.value || !window.confirm('取消回测？')) return
  try { job.value = await api.cancelBacktest(job.value.job_id) }
  catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `取消失败：${describe(e)}` }
}

onMounted(async () => { await loadStrategies(); schedule() })
onBeforeUnmount(() => { if (timer !== undefined) window.clearTimeout(timer) })
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="BACKTEST" title="回测"
                description="仅 coexistence=True · 回测前停止采集 · 结束后不自动恢复" />

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong><span>{{ errorMsg }}</span>
    </div>

    <div class="qs-toolbar">
      <label class="qs-inline">策略：
        <select v-model="strategy" class="qs-select">
          <option v-for="s in strategies" :key="s.path" :value="s.path">{{ s.name }}</option>
        </select>
      </label>
      <label class="qs-inline">开始：<input v-model="start" class="qs-select" /></label>
      <label class="qs-inline">结束：<input v-model="end" class="qs-select" /></label>
      <label class="qs-inline">资金：<input v-model="capital" class="qs-select" type="number" /></label>
      <button class="qs-btn qs-btn--primary" type="button" @click="openConfirm">开始回测</button>
      <button class="qs-btn" type="button" :disabled="!job || job.state !== 'running'" @click="cancel">取消</button>
    </div>

    <div v-if="showConfirm" class="qs-card">
      <div class="qs-card-title">L2 危险操作确认（不可跳过）</div>
      <p>本次回测将：</p>
      <ul>
        <li><strong>停止采集</strong>（写入 stop.request 并等待退出）；</li>
        <li><strong>回测结束后不会自动恢复采集</strong>，需手动启动；</li>
        <li>取消/超时/失败：进程按确认窗口终止；若未确认则标记 unconfirmed；恢复由用户手动完成。</li>
      </ul>
      <label><input v-model="ackStop" type="checkbox" /> 我已了解将停止采集</label><br />
      <label><input v-model="ackNoRestart" type="checkbox" /> 我已了解结束后不会自动恢复</label><br /><br />
      <button class="qs-btn qs-btn--primary" type="button"
              :disabled="!ackStop || !ackNoRestart" @click="confirmRun">确认并开始</button>
      <button class="qs-btn" type="button" @click="showConfirm = false">取消</button>
    </div>

    <div v-if="job" class="qs-card qs-card--table">
      <div class="qs-card-title">任务 {{ job.job_id }} · {{ job.state }}</div>
      <p class="qs-meta">错误：{{ job.error || '-' }} · 源 SHA：{{ job.source_sha256 || '-' }}</p>
      <p v-if="job.progress" class="qs-meta">进度：{{ job.progress.current }}/{{ job.progress.total }} · {{ job.progress.date }}</p>
      <p class="qs-meta">产物：{{ job.artifacts.length }} · 指标：{{ job.metrics ? '已生成' : '无' }}</p>
    </div>
  </section>
</template>
