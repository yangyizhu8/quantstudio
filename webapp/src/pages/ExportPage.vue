<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type ExportJob } from '../api/client'

const codes = ref('600000')
const freqs = ref('daily')
const job = ref<ExportJob | null>(null)
const errorCode = ref('')
const errorMsg = ref('')
const notice = ref('')
let timer: number | undefined

function describe(e: unknown): string {
  const err = e as ApiError
  return `${err.code}（HTTP ${err.status}）`
}

async function refresh() {
  if (!job.value) return
  try { job.value = await api.exportStatus(job.value.job_id) }
  catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `查询失败：${describe(e)}` }
}

function schedule() {
  if (timer !== undefined) window.clearTimeout(timer)
  timer = window.setTimeout(async () => { await refresh(); schedule() }, 1200)
}

async function create() {
  if (!window.confirm('创建 K 线导出任务？产物写入 data/exports/。')) return
  errorCode.value = ''
  notice.value = ''
  try {
    const params = {
      type: 'kline' as const,
      codes: codes.value.split(',').map(s => s.trim()).filter(Boolean),
      freqs: freqs.value.split(',').map(s => s.trim()).filter(Boolean)
    }
    const r = await api.createExport(params)
    job.value = await api.exportStatus(r.job_id)
    schedule()
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `创建失败：${describe(e)}`
  }
}

async function cancel() {
  if (!job.value || !window.confirm('取消导出任务？')) return
  try { job.value = await api.cancelExport(job.value.job_id) }
  catch (e) { errorCode.value = (e as ApiError).code || 'KERNEL_ERR'; errorMsg.value = `取消失败：${describe(e)}` }
}

async function download(name: string) {
  if (!job.value) return
  try {
    const { blob, sha256 } = await api.downloadExport(job.value.job_id, name)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url; a.download = name.split('/').pop() || name; a.click()
    URL.revokeObjectURL(url)
    notice.value = `已下载 ${name}；sha256=${sha256}`
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `下载失败：${describe(e)}`
  }
}

onMounted(() => { schedule() })
onBeforeUnmount(() => { if (timer !== undefined) window.clearTimeout(timer) })
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="EXPORT" title="导出"
                description="固定目录 data/exports/ · 仅 K 线 · 产物哈希与下载" />

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong><span>{{ errorMsg }}</span>
    </div>
    <div v-if="notice" class="qs-banner"><strong>OK</strong><span>{{ notice }}</span></div>

    <div class="qs-toolbar">
      <label class="qs-inline">代码（逗号）：<input v-model="codes" class="qs-select" /></label>
      <label class="qs-inline">频率（逗号）：<input v-model="freqs" class="qs-select" /></label>
      <button class="qs-btn qs-btn--primary" type="button" @click="create">创建 K 线导出</button>
      <button class="qs-btn" type="button" :disabled="!job || job.state !== 'running'" @click="cancel">取消</button>
    </div>

    <div v-if="job" class="qs-card qs-card--table">
      <div class="qs-card-title">任务 {{ job.job_id }} · {{ job.state }}</div>
      <p class="qs-meta">类型：{{ job.type }} · 错误：{{ job.error || '-' }}</p>
      <table class="qs-table">
        <thead><tr><th>产物</th><th>字节</th><th>SHA-256</th><th>下载</th></tr></thead>
        <tbody>
          <tr v-for="a in job.artifacts" :key="a.name">
            <td>{{ a.name }}</td><td>{{ a.bytes }}</td><td class="qs-detail">{{ a.sha256 }}</td>
            <td><button class="qs-btn" type="button" @click="download(a.name)">下载</button></td>
          </tr>
        </tbody>
      </table>
      <p v-if="!job.artifacts.length" class="qs-empty-hint">暂无产物</p>
    </div>
  </section>
</template>
