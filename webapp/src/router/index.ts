import { createRouter, createWebHistory } from 'vue-router'
import BrowserPage from '../pages/BrowserPage.vue'
import QualityPage from '../pages/QualityPage.vue'
import QuarantinePage from '../pages/QuarantinePage.vue'
import AgentPage from '../pages/AgentPage.vue'
import TasksPage from '../pages/TasksPage.vue'
import ConfigPage from '../pages/ConfigPage.vue'
import ExportPage from '../pages/ExportPage.vue'
import BacktestPage from '../pages/BacktestPage.vue'
import ResultPage from '../pages/ResultPage.vue'
import KlinePage from '../pages/KlinePage.vue'
import ConvertPage from '../pages/ConvertPage.vue'
import DeployPage from '../pages/DeployPage.vue'
import DeliveryPage from '../pages/DeliveryPage.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/browser' },
    { path: '/browser', name: 'browser', component: BrowserPage },
    { path: '/quality', name: 'quality', component: QualityPage },
    { path: '/quarantine', name: 'quarantine', component: QuarantinePage },
    { path: '/tasks', name: 'tasks', component: TasksPage },
    { path: '/config', name: 'config', component: ConfigPage },
    { path: '/export', name: 'export', component: ExportPage },
    { path: '/backtest', name: 'backtest', component: BacktestPage },
    { path: '/result', name: 'result', component: ResultPage },
    { path: '/kline', name: 'kline', component: KlinePage },
    { path: '/convert', name: 'convert', component: ConvertPage },
    { path: '/deploy', name: 'deploy', component: DeployPage },
    { path: '/delivery', name: 'delivery', component: DeliveryPage },
    { path: '/agent', name: 'agent', component: AgentPage }
  ]
})

export default router
