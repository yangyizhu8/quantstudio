<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type DaemonStatusInfo, type TaskInfo, type TaskJob } from '../api/client'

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
onMounted(async () => { await load(); schedule() })
onBeforeUnmount(() => { if (timer !== undefined) window.clearTimeout(timer) })
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="TASKS" title="采集任务"
                description="daemon 生命周期 · 任务执行/取消 · 终态确认" />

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
