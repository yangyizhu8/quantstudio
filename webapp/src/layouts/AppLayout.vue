<script setup lang="ts">
import { ref } from 'vue'
import AgentDrawer from '../components/AgentDrawer.vue'

// 初始抽屉状态直接读 location：布局先于路由解析完成，此时 route.query 可能尚为空
const initialDrawer = new URLSearchParams(window.location.search).get('drawer') === '1'
const drawerOpen = ref(initialDrawer)

const nav = [
  { to: '/browser', label: '数据浏览', eyebrow: 'DATA BROWSER' },
  { to: '/quality', label: '质量检查', eyebrow: 'QUALITY CHECK' },
  { to: '/quarantine', label: '隔离区', eyebrow: 'QUARANTINE' },
  { to: '/tasks', label: '采集任务', eyebrow: 'TASKS' },
  { to: '/config', label: '配置编辑', eyebrow: 'CONFIG' },
  { to: '/export', label: '导出', eyebrow: 'EXPORT' },
  { to: '/backtest', label: '回测', eyebrow: 'BACKTEST' },
  { to: '/result', label: '回测结果', eyebrow: 'RESULT' },
  { to: '/kline', label: 'K 线', eyebrow: 'KLINE' },
  { to: '/convert', label: 'QMT 转换', eyebrow: 'CONVERT' },
  { to: '/deploy', label: 'QMT 部署', eyebrow: 'DEPLOY' },
  { to: '/delivery', label: '交付校验', eyebrow: 'DELIVERY' },
  { to: '/agent', label: '智能体', eyebrow: 'AGENT' }
]
</script>

<template>
  <div class="qs-shell" :class="{ 'qs-shell--drawer': drawerOpen }">
    <aside class="qs-sidebar">
      <div class="qs-brand">
        <span class="qs-brand-mark">QS</span>
        <div class="qs-brand-text">
          <strong>QuantStudio</strong>
          <small>LOCAL CONSOLE</small>
        </div>
      </div>
      <nav class="qs-nav">
        <RouterLink v-for="item in nav" :key="item.to" :to="item.to" class="qs-nav-item">
          <span class="qs-nav-eyebrow">{{ item.eyebrow }}</span>
          <span class="qs-nav-label">{{ item.label }}</span>
        </RouterLink>
      </nav>
      <div class="qs-sidebar-foot">M0 · 批次 4 集成版</div>
    </aside>

    <main class="qs-content">
      <button class="qs-agent-toggle" type="button" @click="drawerOpen = !drawerOpen">
        {{ drawerOpen ? '收起智能体' : '智能体' }}
      </button>
      <RouterView />
    </main>

    <AgentDrawer :open="drawerOpen" @close="drawerOpen = false" />
  </div>
</template>
