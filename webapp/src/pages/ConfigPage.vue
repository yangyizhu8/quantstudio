<script setup lang="ts">
import { onMounted, ref } from 'vue'
import PageHeader from '../components/PageHeader.vue'
import { api, ApiError } from '../api/client'

const CONFIGS = ['collector_tasks.json', 'sources_config.json']
const name = ref(CONFIGS[0])
const text = ref('')
const errorCode = ref('')
const errorMsg = ref('')
const notice = ref('')
const loading = ref(false)

function describe(e: unknown): string {
  const err = e as ApiError
  return `${err.code}（HTTP ${err.status}）`
}

async function load() {
  loading.value = true
  errorCode.value = ''
  notice.value = ''
  try {
    const doc = await api.getConfig(name.value)
    text.value = JSON.stringify(doc.data, null, 2)
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `读取失败：${describe(e)}`
  } finally { loading.value = false }
}

async function save() {
  if (!window.confirm(`写入 ${name.value}？系统将先备份再原子替换。`)) return
  errorCode.value = ''
  notice.value = ''
  let data: Record<string, unknown>
  try { data = JSON.parse(text.value) }
  catch { errorCode.value = 'CONFIG_INVALID'; errorMsg.value = 'JSON 语法错误'; return }
  try {
    const r = await api.saveConfig(name.value, data)
    notice.value = `已保存${r.backup ? `；备份 ${r.backup}` : ''}`
    await load()
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `保存失败：${describe(e)}`
  }
}

async function rollback() {
  if (!window.confirm(`从最近备份恢复 ${name.value}？`)) return
  errorCode.value = ''
  notice.value = ''
  try {
    const r = await api.rollbackConfig(name.value)
    notice.value = `已恢复自 ${r.from}`
    await load()
  } catch (e) {
    errorCode.value = (e as ApiError).code || 'KERNEL_ERR'
    errorMsg.value = `恢复失败：${describe(e)}`
  }
}

onMounted(load)
</script>

<template>
  <section class="qs-page">
    <PageHeader eyebrow="CONFIG" title="配置编辑"
                description="白名单配置 · schema 校验 · 备份/原子替换/恢复 · 凭据脱敏" />

    <div v-if="errorCode" class="qs-banner qs-banner--error">
      <strong>{{ errorCode }}</strong><span>{{ errorMsg }}</span>
    </div>
    <div v-if="notice" class="qs-banner"><strong>OK</strong><span>{{ notice }}</span></div>

    <div class="qs-toolbar">
      <label class="qs-inline">配置：
        <select v-model="name" class="qs-select" @change="load">
          <option v-for="c in CONFIGS" :key="c" :value="c">{{ c }}</option>
        </select>
      </label>
      <span class="qs-spacer" />
      <button class="qs-btn qs-btn--primary" type="button" :disabled="loading" @click="save">保存</button>
      <button class="qs-btn" type="button" :disabled="loading" @click="rollback">从备份恢复</button>
    </div>

    <div class="qs-card">
      <div class="qs-card-title">{{ name }}（凭据字段显示为 ***，保存时保留原值）</div>
      <textarea v-model="text" class="qs-sql" rows="26" spellcheck="false" />
    </div>
  </section>
</template>
