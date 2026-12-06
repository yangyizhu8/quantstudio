<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type PtradeConvertJob, type QmtConvertJob, type StrategyInfo } from '../api/client'

type Target = 'qmt' | 'ptrade'
const target = ref<Target>('qmt')
const strategies = ref<StrategyInfo[]>([])
const strategy = ref('')
const job = ref<QmtConvertJob | PtradeConvertJob | null>(null)
const errorCode = ref('')
const errorMsg = ref('')
const showConfirm = ref(false)
const ackWrite = ref(false)
const ackStop = ref(false)
const start = ref('2026-01-01')
const end = ref('2026-04-29')
const smoke = ref(false)
const dbPath = ref('')
const excludeBse = ref(false)
const etfStart = ref('')
const engineProfile = ref('')
let timer: number | undefined

const product = computed(() => (job.value as QmtConvertJob | null)?.product || null)
const reportStatus = computed(() => {
  const j = job.value as (QmtConvertJob & PtradeConvertJob) | null
  return j?.run_card_status || j?.report_status || null
})

function describe(e: unknown): string {
  const err = e as ApiError
  return `${err.code}（HTTP ${err.status}）`
}

async function loadStrategies() {
  try {
    const r = target.value === 'qmt' ? await api.qmtStrategies() : await api.ptradeStrategies()
    strategies.value = r.strategies
    strategy.value = r.strategies.length ? r.strategies[0].path : ''
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `策略列表失败：${describe(e)}`
  }
}

function openConfirm() {
  if (!strategy.value) {
    errorCode.value = 'VALIDATION'
    errorMsg.value = '请选择策略'
    return
  }
  ackWrite.value = false
  ackStop.value = false
  showConfirm.value = true
}

async function confirmRun() {
  if (!ackWrite.value) return
  if (target.value === 'ptrade' && smoke.value && !ackStop.value) return
  showConfirm.value = false
  errorCode.value = ''
  try {
    if (target.value === 'qmt') {
      const r = await api.createQmtConvert({ strategy: strategy.value, ack_write_output: true })
      job.value = await api.qmtConvertStatus(r.job_id)
    } else {
      const r = await api.createPtradeConvert({
        strategy: strategy.value, start: start.value, end: end.value,
        smoke: smoke.value, db_path: dbPath.value || null,
        exclude_bse: excludeBse.value,
        etf_pool_start_date: etfStart.value || null,
        engine_profile: engineProfile.value || null,
        ack: { write_output: true, stop_collection: smoke.value ? ackStop.value : false }
      })
      job.value = await api.ptradeConvertStatus(r.job_id)
    }
    schedule()
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `创建失败：${describe(e)}`
  }
}

async function refresh() {
  if (!job.value) return
  try {
    job.value = target.value === 'qmt'
      ? await api.qmtConvertStatus(job.value.job_id)
      : await api.ptradeConvertStatus(job.value.job_id)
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
  if (!job.value || !window.confirm('取消转换？')) return
  try {
    job.value = target.value === 'qmt'
      ? await api.cancelQmtConvert(job.value.job_id)
      : await api.cancelPtradeConvert(job.value.job_id)
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `取消失败：${describe(e)}`
  }
}

watch(target, async () => { job.value = null; await loadStrategies() })
onMounted(async () => { await loadStrategies(); schedule() })
onBeforeUnmount(() => { if (timer !== undefined) window.clearTimeout(timer) })
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="CONVERT" title="策略转换"
                :description="target === 'qmt'
                  ? '源码 → QMT 产物（GBK）· 不运行回测 · 不自动部署'
                  : '源码 → PTrade 产物 · 默认不跑 smoke · 显式开启才停采'" />

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong><span>{{ errorMsg }}</span>
    </div>

    <div class="qs-toolbar">
      <label class="qs-inline">目标：
        <select v-model="target" class="qs-select">
          <option value="qmt">QMT</option>
          <option value="ptrade">PTrade</option>
        </select>
      </label>
      <label class="qs-inline">策略：
        <select v-model="strategy" class="qs-select">
          <option v-for="s in strategies" :key="s.path" :value="s.path">{{ s.name }}</option>
        </select>
      </label>
      <button class="qs-btn qs-btn--primary" type="button" @click="openConfirm">开始转换</button>
      <button class="qs-btn" type="button" :disabled="!job || job.state !== 'running'" @click="cancel">取消</button>
    </div>

    <div v-if="target === 'ptrade'" class="qs-toolbar">
      <label class="qs-inline">开始：<input v-model="start" class="qs-select" /></label>
      <label class="qs-inline">结束：<input v-model="end" class="qs-select" /></label>
      <label class="qs-inline"><input v-model="smoke" type="checkbox" /> smoke（显式开启）</label>
      <label class="qs-inline">DB：<input v-model="dbPath" class="qs-select" placeholder="默认库" /></label>
      <label class="qs-inline"><input v-model="excludeBse" type="checkbox" /> 北交所过滤</label>
      <label class="qs-inline">ETF 起始：<input v-model="etfStart" class="qs-select" placeholder="YYYY-MM-DD" /></label>
      <label class="qs-inline">引擎：<input v-model="engineProfile" class="qs-select" placeholder="daily-bar-v1 / 未指定" /></label>
    </div>

    <div v-if="showConfirm" class="qs-card">
      <div class="qs-card-title">L2 危险操作确认（不可跳过）</div>
      <p>本次转换将：</p>
      <ul v-if="target === 'qmt'">
        <li>写入 <code>output/ptrade_export/&lt;strategy_id&gt;/</code>；</li>
        <li>以 GBK 编码生成 QMT 产物（不可编码即失败，不静默替换）；</li>
        <li><strong>不运行回测、不自动部署</strong>。</li>
      </ul>
      <ul v-else>
        <li>写入 <code>output/ptrade_export/&lt;strategy_id&gt;/</code>；</li>
        <li>默认<strong>不运行 smoke</strong>；勾选 smoke 才执行；</li>
        <li v-if="smoke">smoke 会<strong>停止采集且结束后不自动恢复</strong>。</li>
      </ul>
      <label><input v-model="ackWrite" type="checkbox" /> 我已了解将写入转换输出目录</label><br />
      <label v-if="target === 'ptrade' && smoke">
        <input v-model="ackStop" type="checkbox" /> 我已了解 smoke 将停止采集且不会自动恢复
      </label><br /><br />
      <button class="qs-btn qs-btn--primary" type="button"
              :disabled="!ackWrite || (target === 'ptrade' && smoke && !ackStop)"
              @click="confirmRun">确认并开始</button>
      <button class="qs-btn" type="button" @click="showConfirm = false">取消</button>
    </div>

    <div v-if="job" class="qs-card qs-card--table">
      <div class="qs-card-title">任务 {{ job.job_id }} · {{ job.state }}</div>
      <p class="qs-meta">错误：{{ job.error || '-' }} · 报告状态：{{ reportStatus || '-' }}</p>
      <p v-if="job.progress" class="qs-meta">进度：{{ job.progress.stage }} · {{ job.progress.percent }}%</p>
      <p v-if="product" class="qs-meta">产物：{{ product.name }} · {{ product.sha256 }}</p>
      <p v-if="reportStatus === 'PARTIAL'" class="qs-meta">
        PARTIAL 是报告状态，不是失败；QMT 需客户端核验，PTrade 需后续验证。
      </p>
    </div>
  </section>
</template>
