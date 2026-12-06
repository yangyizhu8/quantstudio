<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type BacktestJob } from '../api/client'

const route = useRoute()
const jobId = ref(String(route.query.job || ''))
const job = ref<BacktestJob | null>(null)
const data = ref<Record<string, unknown> | null>(null)
const errorCode = ref('')
const errorMsg = ref('')
const notice = ref('')
const tab = ref('summary')

function describe(e: unknown): string {
  const err = e as ApiError
  return `${err.code}（HTTP ${err.status}）`
}

async function load() {
  if (!jobId.value) return
  errorCode.value = ''
  try {
    job.value = await api.backtestStatus(jobId.value)
    data.value = await api.backtestData(jobId.value)
  } catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `读取失败：${describe(e)}` }
}

async function download(name: string) {
  if (!job.value) return
  try {
    const { blob, sha256 } = await api.downloadBacktest(job.value.job_id, name)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url; a.download = name.split('/').pop() || name; a.click()
    URL.revokeObjectURL(url)
    notice.value = `已下载 ${name}；sha256=${sha256}`
  } catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `下载失败：${describe(e)}` }
}

const summaryRows = computed(() => Object.entries((data.value?.summary as Record<string, unknown>) || {}))
const trades = computed(() => (data.value?.trades as Array<Record<string, unknown>>) || [])
const daily = computed(() => (data.value?.daily_stats as Array<Record<string, unknown>>) || [])
const benchmark = computed(() => (data.value?.benchmark as Array<Record<string, unknown>>) || [])

onMounted(load)
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="BACKTEST RESULT" title="回测结果"
                description="summary / metrics / trades / daily_stats / benchmark · 产物 SHA" />

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong><span>{{ errorMsg }}</span>
    </div>
    <div v-if="notice" class="qs-banner"><strong>OK</strong><span>{{ notice }}</span></div>

    <div class="qs-toolbar">
      <label class="qs-inline">Job：<input v-model="jobId" class="qs-select" /></label>
      <button class="qs-btn qs-btn--primary" type="button" @click="load">读取</button>
      <span class="qs-meta" v-if="job">状态：{{ job.state }} · 错误：{{ job.error || '-' }}</span>
    </div>

    <div v-if="job" class="qs-toolbar">
      <button class="qs-btn" type="button" @click="tab = 'summary'">summary</button>
      <button class="qs-btn" type="button" @click="tab = 'metrics'">metrics</button>
      <button class="qs-btn" type="button" @click="tab = 'trades'">trades</button>
      <button class="qs-btn" type="button" @click="tab = 'daily'">daily_stats</button>
      <button class="qs-btn" type="button" @click="tab = 'benchmark'">benchmark</button>
      <button class="qs-btn" type="button" @click="tab = 'artifacts'">产物</button>
    </div>

    <div v-if="job && tab === 'summary'" class="qs-card qs-card--table">
      <div class="qs-card-title">summary</div>
      <table class="qs-table"><tbody>
        <tr v-for="[k, v] in summaryRows" :key="k"><td>{{ k }}</td><td>{{ v }}</td></tr>
      </tbody></table>
      <p v-if="!summaryRows.length" class="qs-empty-hint">空结果</p>
    </div>

    <div v-if="job && tab === 'metrics'" class="qs-card qs-card--table">
      <div class="qs-card-title">round_trips（{{ job.metrics?.round_trips?.length || 0 }}）</div>
      <table class="qs-table"><tbody>
        <tr v-for="(r, i) in job.metrics?.round_trips || []" :key="i"><td>{{ i }}</td><td>{{ r }}</td></tr>
      </tbody></table>
      <p v-if="!job.metrics?.round_trips?.length" class="qs-empty-hint">空结果</p>
    </div>

    <div v-if="job && tab === 'trades'" class="qs-card qs-card--table">
      <div class="qs-card-title">trades（{{ trades.length }}）</div>
      <table class="qs-table"><tbody>
        <tr v-for="(r, i) in trades" :key="i"><td>{{ i }}</td><td>{{ r }}</td></tr>
      </tbody></table>
      <p v-if="!trades.length" class="qs-empty-hint">空结果</p>
    </div>

    <div v-if="job && tab === 'daily'" class="qs-card qs-card--table">
      <div class="qs-card-title">daily_stats（{{ daily.length }}）</div>
      <table class="qs-table"><tbody>
        <tr v-for="(r, i) in daily" :key="i"><td>{{ i }}</td><td>{{ r }}</td></tr>
      </tbody></table>
      <p v-if="!daily.length" class="qs-empty-hint">空结果</p>
    </div>

    <div v-if="job && tab === 'benchmark'" class="qs-card qs-card--table">
      <div class="qs-card-title">benchmark（{{ benchmark.length }}）</div>
      <table class="qs-table"><tbody>
        <tr v-for="(r, i) in benchmark" :key="i"><td>{{ i }}</td><td>{{ r }}</td></tr>
      </tbody></table>
      <p v-if="!benchmark.length" class="qs-empty-hint">空结果</p>
    </div>

    <div v-if="job && tab === 'artifacts'" class="qs-card qs-card--table">
      <div class="qs-card-title">产物（{{ job.artifacts.length }}）</div>
      <table class="qs-table">
        <thead><tr><th>文件</th><th>字节</th><th>SHA-256</th><th>下载</th></tr></thead>
        <tbody>
          <tr v-for="a in job.artifacts" :key="a.name">
            <td>{{ a.name }}</td><td>{{ a.bytes }}</td><td class="qs-detail">{{ a.sha256 }}</td>
            <td><button class="qs-btn" type="button" @click="download(a.name)">下载</button></td>
          </tr>
        </tbody>
      </table>
      <p v-if="!job.artifacts.length" class="qs-empty-hint">无产物</p>
    </div>
  </section>
</template>
