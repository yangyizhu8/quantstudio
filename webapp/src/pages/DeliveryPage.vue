<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api/client'
import { deriveReadings, deriveVerdict } from './delivery/verdict'

const info = ref<Record<string, unknown> | null>(null)
const packageDir = ref('')
const job = ref<Record<string, unknown> | null>(null)
const report = ref<Record<string, unknown> | null>(null)
const busy = ref(false)
const message = ref('')

const view = computed(() => deriveVerdict(job.value))
const readings = computed(() => deriveReadings(report.value))
const available = computed(() => info.value?.verify_available === true)

async function loadInfo() {
  try {
    info.value = await api.deliveryInfo()
  } catch (e) {
    message.value = '读取状态失败：' + String(e)
  }
}

async function startVerify() {
  if (!packageDir.value.trim()) { message.value = '请填写交付包目录'; return }
  busy.value = true
  message.value = ''
  report.value = null
  try {
    job.value = await api.deliveryVerify(packageDir.value.trim())
  } catch (e) {
    message.value = '提交失败：' + String(e)
  } finally {
    busy.value = false
  }
}

async function refresh() {
  if (!job.value) return
  const id = String(job.value.job_id)
  job.value = await api.deliveryJob(id)
  if (['done', 'err', 'cancelled'].includes(String(job.value.state))) {
    try { report.value = await api.deliveryReport(id) } catch { report.value = null }
  }
}

onMounted(loadInfo)
</script>

<template>
  <div class="qs-page">
    <h1 class="qs-title">交付校验</h1>

    <div class="qs-card">
      <div class="qs-card-title">只读状态</div>
      <p class="qs-meta" data-testid="verify-available">
        校验可用：{{ available ? '是' : '否' }}
        <span v-if="!available" data-testid="roots-hint">
          —— 未配置可信根，需管理员设置 QS_DELIVERY_VERIFY_ROOTS
        </span>
      </p>
      <p class="qs-meta">可信根数量：{{ info?.trusted_root_count ?? '—' }}</p>
    </div>

    <div class="qs-card">
      <div class="qs-card-title">发起校验</div>
      <input v-model="packageDir" class="qs-input" data-testid="package-dir"
             placeholder="交付包目录绝对路径" :disabled="!available || busy" />
      <button class="qs-btn" data-testid="verify-btn"
              :disabled="!available || busy" @click="startVerify">开始校验</button>
      <p v-if="message" class="qs-meta" data-testid="message">{{ message }}</p>
      <!-- 明确无导出/导入入口（P4 verify-only） -->
    </div>

    <div v-if="job" class="qs-card qs-card--table">
      <div class="qs-card-title" data-testid="job-title">
        作业 <span data-testid="job-id">{{ job.job_id }}</span> ·
        <span data-testid="job-state" :data-tone="view.tone">{{ view.label }}</span>
      </div>
      <p class="qs-meta" data-testid="job-reason">{{ view.reason || '—' }}</p>
      <button class="qs-btn" data-testid="refresh-btn" @click="refresh">刷新</button>
      <button class="qs-btn" data-testid="cancel-btn" @click="api.deliveryCancel(String(job.job_id))">
        取消
      </button>
    </div>

    <div v-if="report" class="qs-card qs-card--table">
      <div class="qs-card-title">报告读数</div>
      <table class="qs-table" data-testid="reading-table">
        <thead><tr><th>项</th><th>值</th></tr></thead>
        <tbody>
          <tr v-for="row in readings" :key="row.key" :data-reading="row.key">
            <td>{{ row.label }}</td><td>{{ row.value }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
