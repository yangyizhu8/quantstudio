<script setup lang="ts">
defineProps<{ open: boolean }>()
defineEmits<{ (e: 'close'): void }>()
</script>

<template>
  <aside class="qs-drawer" :class="{ 'qs-drawer--open': open }" aria-label="智能体抽屉">
    <header class="qs-drawer-head">
      <div>
        <span class="qs-eyebrow">AGENT</span>
        <h2>智能体</h2>
      </div>
      <button class="qs-btn qs-btn--ghost" type="button" @click="$emit('close')">收起</button>
    </header>
    <div class="qs-drawer-body">
      <p class="qs-placeholder">占位：对话与工具面在 M3/M4 开放。</p>
      <div class="qs-drawer-card">
        <strong>可用能力（规划）</strong>
        <ul>
          <li>数据浏览问答</li>
          <li>质量检查解释</li>
          <li>隔离区处置建议</li>
        </ul>
      </div>
      <div class="qs-drawer-input">
        <input type="text" placeholder="占位输入框（未接入）" disabled />
        <button class="qs-btn" type="button" disabled>发送</button>
      </div>
    </div>
  </aside>
</template>
