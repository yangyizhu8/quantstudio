<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError } from '../api/client'

const route = useRoute()
const jobId = ref(String(route.query.job || ''))
const start = ref('')
const end = ref('')
const code = ref('')
const series = ref<Array<Record<string, unknown>>>([])
const trades = ref<Array<Record<string, unknown>>>([])
const errorCode = ref('')
const errorMsg = ref('')

function describe(e: unknown): string {
  const err = e as ApiError
  return `${err.code}（HTTP ${err.status}）`
}

async function load() {
  if (!jobId.value) return
  errorCode.value = ''
  try {
    const r = await api.backtestKline(jobId.value, { start: start.value || undefined,
                                                     end: end.value || undefined,
                                                     code: code.value || undefined })
    series.value = r.series
    trades.value = r.trades
  } catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `读取失败：${describe(e)}` }
}

const points = computed(() => {
  const vals = series.value.map(r => Number(r.close)).filter(v => Number.isFinite(v))
  if (!vals.length) return ''
  const min = Math.min(...vals), max = Math.max(...vals)
  const span = max - min || 1
  return vals.map((v, i) => `${(i / Math.max(vals.length - 1, 1)) * 900},${180 - ((v - min) / span) * 160}`).join(' ')
})

onMounted(load)
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="KLINE" title="K 线 / 净值"
                description="复用回测结果 CSV（benchmark/trades），不新增行情数据源" />

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong><span>{{ errorMsg }}</span>
    </div>

    <div class="qs-toolbar">
      <label class="qs-inline">Job：<input v-model="jobId" class="qs-select" /></label>
      <label class="qs-inline">开始：<input v-model="start" class="qs-select" placeholder="YYYY-MM-DD" /></label>
      <label class="qs-inline">结束：<input v-model="end" class="qs-select" placeholder="YYYY-MM-DD" /></label>
      <label class="qs-inline">代码：<input v-model="code" class="qs-select" placeholder="选填" /></label>
      <button class="qs-btn qs-btn--primary" type="button" @click="load">读取</button>
      <span class="qs-meta">{{ series.length }} 点 · {{ trades.length }} 笔</span>
    </div>

    <div class="qs-card">
      <div class="qs-card-title">基准收盘序列（来自 benchmark.csv）</div>
      <svg viewBox="0 0 900 200" width="100%" height="220" role="img">
        <polyline :points="points" fill="none" stroke="#2f81f7" stroke-width="2" />
      </svg>
      <p v-if="!points" class="qs-empty-hint">空结果</p>
    </div>

    <div class="qs-card qs-card--table">
      <div class="qs-card-title">交易点（来自 trades.csv）</div>
      <table class="qs-table">
        <thead><tr><th>日期</th><th>代码</th><th>动作</th><th>价格</th><th>数量</th></tr></thead>
        <tbody>
          <tr v-for="(t, i) in trades" :key="i">
            <td>{{ t.datetime || t.date }}</td><td>{{ t.code }}</td>
            <td>{{ t.action }}</td><td>{{ t.price }}</td><td>{{ t.volume }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!trades.length" class="qs-empty-hint">空结果</p>
    </div>
  </section>
</template>
