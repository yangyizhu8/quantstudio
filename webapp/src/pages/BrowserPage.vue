<script setup lang="ts">
import { onMounted, ref } from 'vue'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError, type QueryResult, type TableInfo } from '../api/client'

const tables = ref<TableInfo[]>([])
const selected = ref('')
const sql = ref('')
const result = ref<QueryResult | null>(null)
const loading = ref(true)
const running = ref(false)
const errorCode = ref('')
const errorMsg = ref('')

function describe(e: unknown): string {
  const err = e as ApiError
  return `${err.code}（HTTP ${err.status}）`
}

async function loadTables() {
  loading.value = true
  errorCode.value = ''
  try {
    const data = await api.tables()
    tables.value = data.tables
    if (tables.value.length) {
      selected.value = tables.value[0].name
      sql.value = `SELECT * FROM ${selected.value} LIMIT 100`
      await runQuery()
    }
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = describe(e)
  } finally {
    loading.value = false
  }
}

async function runQuery() {
  if (!sql.value.trim()) return
  running.value = true
  errorCode.value = ''
  try {
    result.value = await api.query(sql.value)
  } catch (e) {
    result.value = null
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = describe(e)
  } finally {
    running.value = false
  }
}

function csvCell(value: unknown): string {
  const text = value === null || value === undefined ? '' : String(value)
  const needsQuote = text.includes(',') || text.includes('"') || text.includes('\n')
  return needsQuote ? `"${text.replace(/"/g, '""')}"` : text
}

function exportCsv() {
  if (!result.value) return
  const lines = [result.value.columns.join(',')]
  for (const row of result.value.rows) lines.push(row.map(csvCell).join(','))
  const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = 'query_result.csv'
  link.click()
  URL.revokeObjectURL(url)
}

function pickTable(name: string) {
  selected.value = name
  sql.value = `SELECT * FROM ${name} LIMIT 100`
  runQuery()
}

onMounted(loadTables)
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="DATA BROWSER" title="数据浏览"
                description="DuckDB SQL 查询 · 表结构浏览 · 结果导出 CSV" />

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong>
      <span>{{ errorMsg }} —— 本次操作未执行或已失败。</span>
    </div>

    <div class="qs-browser">
      <aside class="qs-tablelist">
        <div class="qs-tablelist-head">表（{{ tables.length }}）</div>
        <ul v-if="tables.length">
          <li v-for="t in tables" :key="t.name" :class="{ 'is-active': t.name === selected }"
              @click="pickTable(t.name)">{{ t.name }}</li>
        </ul>
        <p v-else class="qs-empty-hint">{{ loading ? '加载中…' : '无可用表' }}</p>
      </aside>

      <div class="qs-browser-main">
        <label class="qs-label">SQL 查询：</label>
        <textarea v-model="sql" class="qs-sql" rows="3" :disabled="running" />
        <div class="qs-toolbar">
          <button class="qs-btn qs-btn--primary" type="button"
                  :disabled="running || loading" @click="runQuery">
            {{ running ? '执行中…' : '执行' }}
          </button>
          <button class="qs-btn" type="button" :disabled="!result || running"
                  @click="exportCsv">导出 CSV</button>
          <span v-if="result" class="qs-meta">
            {{ result.row_count }} 行 · {{ result.elapsed_ms }} ms
            <template v-if="result.truncated"> · 已截断至 5000 行</template>
          </span>
          <span v-else-if="running" class="qs-meta">查询进行中…</span>
        </div>

        <div class="qs-result">
          <table v-if="result && result.columns.length" class="qs-table">
            <thead><tr><th v-for="c in result.columns" :key="c">{{ c }}</th></tr></thead>
            <tbody>
              <tr v-for="(row, i) in result.rows" :key="i">
                <td v-for="(cell, j) in row" :key="j">{{ cell }}</td>
              </tr>
            </tbody>
          </table>
          <p v-else class="qs-empty-hint">
            {{ running ? '正在执行查询…' : errorCode ? '查询失败' : '空结果（0 行）' }}
          </p>
        </div>
      </div>
    </div>
  </section>
</template>
