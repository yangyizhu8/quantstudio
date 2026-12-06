<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type QuarantineRecord, type QuarantineStats } from '../api/client'

const stats = ref<QuarantineStats | null>(null)
const records = ref<QuarantineRecord[]>([])
const statusFilter = ref('')
const tableFilter = ref('')
const selected = ref(0)
const checkedIds = ref<number[]>([])
const targetStatus = ref('fixed')
const lastBackup = ref('')
const loading = ref(true)
const errorCode = ref('')
const errorMsg = ref('')

const payload = computed(() => {
  const row = records.value[selected.value]
  return row ? String(row.original_payload ?? '') : ''
})

async function load() {
  loading.value = true
  errorCode.value = ''
  try {
    const [s, r] = await Promise.all([
      api.quarantineStats(),
      api.quarantineRecords({ status: statusFilter.value || undefined,
                             table: tableFilter.value || undefined })
    ])
    stats.value = s
    records.value = r.records
    selected.value = 0
  } catch (e) {
    const err = e as ApiError
    errorCode.value = err.code || 'KERNEL_ERR'
    errorMsg.value = `加载失败（HTTP ${err.status}）`
    stats.value = null
    records.value = []
  } finally {
    loading.value = false
  }
}

const statsText = computed(() => {
  if (loading.value) return '加载中…'
  if (!stats.value) return '无数据'
  const parts = Object.entries(stats.value.by_status).map(([k, v]) => `${k}: ${v}`)
  return parts.length ? parts.join(' | ') : '无数据'
})

onMounted(load)

function toggleChecked(id: number) {
  const i = checkedIds.value.indexOf(id)
  if (i >= 0) checkedIds.value.splice(i, 1)
  else checkedIds.value.push(id)
}

async function applyStatus() {
  if (!checkedIds.value.length) return
  if (!window.confirm(`将 ${checkedIds.value.length} 条记录标记为 ${targetStatus.value}？`)) return
  errorCode.value = ''
  try {
    const r = await api.quarantineStatus(checkedIds.value, targetStatus.value)
    lastBackup.value = r.backup
    checkedIds.value = []
    await load()
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `状态写入失败（HTTP ${(e as ApiError).status}）`
  }
}

async function rollbackStatus() {
  if (!lastBackup.value) return
  if (!window.confirm(`从备份 ${lastBackup.value} 回滚？`)) return
  errorCode.value = ''
  try {
    await api.quarantineRollback(lastBackup.value)
    lastBackup.value = ''
    await load()
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `回滚失败（HTTP ${(e as ApiError).status}）`
  }
}
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="QUARANTINE" title="隔离区"
                description="脏数据隔离 · 修复标记 · 归档管理" />

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong>
      <span>{{ errorMsg }}</span>
    </div>

    <div class="qs-stats">统计: {{ statsText }}</div>

    <div class="qs-toolbar">
      <label class="qs-inline">表：
        <select v-model="tableFilter" class="qs-select" @change="load">
          <option value="">全部</option>
          <option v-for="(count, name) in stats?.by_table || {}" :key="name"
                  :value="name">{{ name }}（{{ count }}）</option>
        </select>
      </label>
      <label class="qs-inline">状态：
        <select v-model="statusFilter" class="qs-select" @change="load">
          <option value="">全部</option>
          <option value="pending_repair">pending_repair</option>
          <option value="fixed">fixed</option>
          <option value="replayed">replayed</option>
          <option value="dropped">dropped</option>
          <option value="archived">archived</option>
        </select>
      </label>
      <span class="qs-spacer" />
    </div>

    <div class="qs-toolbar">
      <label class="qs-inline">状态操作：
        <select v-model="targetStatus" class="qs-select">
          <option value="fixed">fixed</option>
          <option value="replayed">replayed</option>
          <option value="archived">archived</option>
        </select>
      </label>
      <button class="qs-btn qs-btn--primary" type="button"
              :disabled="!checkedIds.length" @click="applyStatus">
        应用到选中（{{ checkedIds.length }}）
      </button>
      <button class="qs-btn" type="button" :disabled="!lastBackup" @click="rollbackStatus">回滚上次写入</button>
      <span class="qs-meta" v-if="lastBackup">备份：{{ lastBackup }}</span>
      <span class="qs-spacer" />
    </div>

    <div class="qs-card qs-card--table">
      <table class="qs-table">
        <thead>
          <tr>
            <th style="width:44px">选</th>
            <th style="width:70px">ID</th><th>批次ID</th><th>表</th><th>源</th>
            <th>失败规则</th><th>状态</th><th>入隔时间</th>
          </tr>
        </thead>
        <tbody v-if="records.length">
          <tr v-for="(row, i) in records" :key="row.quarantine_id"
              :class="{ 'is-selected': i === selected }" @click="selected = i">
            <td @click.stop><input type="checkbox" :checked="checkedIds.includes(row.quarantine_id)"
                                   @change="toggleChecked(row.quarantine_id)" /></td>
            <td>{{ row.quarantine_id }}</td>
            <td>{{ row.batch_id }}</td>
            <td>{{ row.table_name }}</td>
            <td>{{ row.source }}</td>
            <td>{{ JSON.stringify(row.failed_rules) }}</td>
            <td>{{ row.status }}</td>
            <td>{{ String(row.ingested_at).slice(0, 19) }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!records.length" class="qs-empty-hint">
        {{ loading ? '加载中…' : errorCode ? '加载失败' : '无隔离记录' }}
      </p>
    </div>

    <div class="qs-payload">
      <div class="qs-card-title">原始数据 (original payload)：</div>
      <pre>{{ payload || '（未选中记录）' }}</pre>
    </div>

    <div class="qs-toolbar">
      <button class="qs-btn" type="button" disabled>标记已修复（M1）</button>
      <button class="qs-btn" type="button" disabled>归档过期(&gt;30 天)（M1）</button>
      <button class="qs-btn" type="button" :disabled="loading" @click="load">刷新</button>
    </div>
  </section>
</template>
