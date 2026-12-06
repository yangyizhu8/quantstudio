import { computed } from 'vue'
import { useRoute } from 'vue-router'
import type { PageState } from '../mock/data'

const STATES: PageState[] = ['ready', 'empty', 'busy', 'error']

/** 静态保真期：用 query 参数切换四态（批次 2 接入真实端点后由真实状态取代）。 */
export function usePageState() {
  const route = useRoute()
  const state = computed<PageState>(() => {
    const raw = String(route.query.state ?? 'ready')
    return (STATES.includes(raw as PageState) ? raw : 'ready') as PageState
  })
  return { state }
}

export function isDrawerOpen(query: Record<string, unknown>): boolean {
  return String(query.drawer ?? '0') === '1'
}
