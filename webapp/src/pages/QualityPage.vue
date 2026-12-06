<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type AuditStatus } from '../api/client'

const status = ref<AuditStatus | null>(null)
const checkJob = ref<AuditStatus | null>(null)
const checksRunning = ref(false)
let checkTimer: number | undefined
const running = ref(false)
const errorCode = ref('')
const errorMsg = ref('')
let timer: number | undefined

// 运行模式：仅当 /api/healthz 明确返回 mode='fixture' 时才放开全量入口；
// 请求失败 / 字段缺失 / 未知模式一律按生产只读处理（fail-closed）。
const readonly = ref(true)

onMounted(async () => {
  try {
    const info = await api.healthz()
    readonly.value = info.mode !== 'fixture'
  } catch {
    readonly.value = true
  }
})

function stopPolling() {
  if (timer !== undefined) { window.clearTimeout(timer); timer = undefined }
  if (checkTimer !== undefined) { window.clearTimeout(checkTimer); checkTimer = undefined }
}

async function pollChecks(jobId: string) {
  try {
    const s = await api.checksStatus(jobId)
    checkJob.value = s
    if (s.state === 'running') {
      checkTimer = window.setTimeout(() => pollChecks(jobId), 300)
    } else {
      checksRunning.value = false
      if (s.state === 'err') {
        errorCode.value = s.error?.code || 'KERNEL_ERR'
        errorMsg.value = s.error?.message || '逐项检查失败'
      }
    }
  } catch (e) {
    checksRunning.value = false
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `轮询失败（HTTP ${(e as ApiError).status}）`
  }
}

async function runChecks(ids?: number[]) {
  stopPolling()
  checkJob.value = null
  errorCode.value = ''
  checksRunning.value = true
  try {
    const job = await api.startChecks(ids)
    await pollChecks(job.job_id)
  } catch (e) {
    checksRunning.value = false
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `启动失败（HTTP ${(e as ApiError).status}）`
  }
}

async function poll(jobId: string) {
  try {
    const s = await api.auditStatus(jobId)
    status.value = s
    if (s.state === 'running') {
      timer = window.setTimeout(() => poll(jobId), 300)
    } else {
      running.value = false
      if (s.state === 'err') {
        errorCode.value = s.error?.code || 'KERNEL_ERR'
        errorMsg.value = s.error?.message || '审计失败'
      }
    }
  } catch (e) {
    running.value = false
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `轮询失败（HTTP ${(e as ApiError).status}）`
  }
}

async function runAudit() {
  stopPolling()
  status.value = null
  errorCode.value = ''
  running.value = true
  try {
    const job = await api.startAudit()
    await poll(job.job_id)
  } catch (e) {
    running.value = false
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `启动失败（HTTP ${(e as ApiError).status}）`
  }
}

onBeforeUnmount(stopPolling)
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="QUALITY CHECK" title="质量检查"
                :description="readonly
                  ? '生产只读 · check 9（isST 缺失）单项检查'
                  : '全库契约审计 · 行情/估值/报表一致性体检'" />

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong>
      <span>{{ errorMsg }}</span>
    </div>

    <div v-if="!readonly" class="qs-toolbar">
      <button class="qs-btn qs-btn--primary" type="button"
              :disabled="running" @click="runAudit">
        {{ running ? '执行中…' : '▶ 执行全部检查' }}
      </button>
      <span class="qs-meta">
        <template v-if="running">审计作业运行中…</template>
        <template v-else-if="status?.state === 'done'">
          执行 {{ status.result?.checks_run }} 项；通过={{ status.result?.passed ? '是' : '否' }}
        </template>
        <template v-else-if="status?.state === 'unconfirmed'">终止未确认，占槽中…</template>
        <template v-else-if="!errorCode">尚未执行</template>
      </span>
    </div>

    <div v-if="status?.state === 'done'" class="qs-card qs-card--table">
      <div class="qs-card-title">审计结论</div>
      <table class="qs-table">
        <thead><tr><th>检查</th><th>表</th><th>计数</th><th>级别</th><th>详情</th></tr></thead>
        <tbody>
          <tr v-for="(issue, i) in status.result?.issues || []" :key="i">
            <td>{{ issue.check }}</td>
            <td>{{ issue.table }}</td>
            <td>{{ issue.count }}</td>
            <td>{{ issue.severity }}</td>
            <td class="qs-detail">{{ issue.detail }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!(status.result?.issues || []).length" class="qs-empty-hint">无告警</p>
    </div>

    <div class="qs-toolbar">
      <button class="qs-btn" type="button" :disabled="checksRunning"
              @click="readonly ? runChecks([9]) : runChecks()">
        {{ checksRunning
          ? (readonly ? 'check 9 检查中…' : '逐项检查中…')
          : (readonly ? '执行 check 9' : '执行 1–9 项检查') }}
      </button>
      <span class="qs-meta">
        <template v-if="checkJob?.state === 'done'">
          已完成 {{ (checkJob.result?.results || []).length }} 项
        </template>
        <template v-else-if="!checksRunning && !checkJob">
          {{ readonly ? '尚未执行 check 9' : '尚未执行逐项检查' }}
        </template>
      </span>
    </div>

    <div v-if="checkJob?.state === 'done'" class="qs-card qs-card--table">
      <div class="qs-card-title">{{ readonly ? '检查结果（check 9）' : '逐项检查结果（1–9）' }}</div>
      <table class="qs-table">
        <thead><tr><th style="width:60px">#</th><th>检查项</th><th style="width:160px">结果</th><th>详情</th></tr></thead>
        <tbody>
          <tr v-for="item in checkJob.result?.results || []" :key="item.id">
            <td>{{ item.id }}</td>
            <td>{{ item.name }}</td>
            <td>{{ item.result }}</td>
            <td class="qs-detail">{{ String(item.detail).split('\n')[0] }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
