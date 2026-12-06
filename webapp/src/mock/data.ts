/** 批次 1 静态保真用的固定 mock（不访问后端；批次 2+ 接入真实端点后移除）。 */
export type PageState = 'ready' | 'empty' | 'busy' | 'error'

export const TABLES = ['etf_daily', 'stock_daily', 'stock_minutes']

export const BROWSER_COLUMNS = ['code', 'trade_date', 'open', 'high', 'low', 'close', 'volume']
export const BROWSER_ROWS: Array<Array<string | number>> = [
  ['000001', '2026-11-14', 10.1, 10.4, 10.0, 10.3, 1200000],
  ['600000', '2026-11-14', 8.2, 8.5, 8.1, 8.4, 900000],
  ['000002', '2026-11-13', 9.8, 9.9, 9.6, 9.7, 760000]
]
export const BROWSER_META = { rowCount: 3, elapsedMs: 18 }

export interface QualityCheck {
  id: string
  name: string
}

export const QUALITY_CHECKS: QualityCheck[] = [
  { id: '0', name: '统一契约审计（全表/复权/频率/水位）' },
  { id: '1', name: '表行数统计' },
  { id: '2', name: 'OHLC 价格逻辑' },
  { id: '3', name: '价格非正数' },
  { id: '4', name: '单位校验（amount/vol）' },
  { id: '5', name: '负值检查（vol/amount）' },
  { id: '6', name: '主键重复' },
  { id: '7', name: '涨跌幅合理性（分板块）' },
  { id: '8', name: '未来函数（time>现在）' },
  { id: '9', name: 'isST 缺失' }
]

export const QUALITY_RESULTS: Record<string, { result: string; detail: string }> = {
  '0': { result: '⚠ 2 类警告', detail: '执行 30 项；error=0，warning=2' },
  '1': { result: '✅ 通过', detail: '4 张表水位与行数一致' },
  '2': { result: '✅ 通过', detail: 'high ≥ low 全部满足' },
  '3': { result: '✅ 通过', detail: '非正价格 0 行' },
  '4': { result: '✅ 通过', detail: 'amount/vol 单位一致' },
  '5': { result: '✅ 通过', detail: '负值 0 行' },
  '6': { result: '✅ 通过', detail: '主键重复 0 行' },
  '7': { result: '⚠ 1 类警告', detail: '板块张跌幅边界 1 行待复核' },
  '8': { result: '✅ 通过', detail: '未来时间 0 行' },
  '9': { result: '✅ 通过', detail: 'isST 缺失 0 行' }
}

export interface QuarantineRow {
  id: number
  batch: string
  table: string
  source: string
  rules: string
  status: string
  ingested: string
  payload: string
}

export const QUARANTINE_STATS = 'pending_repair: 2 | fixed: 1'
export const QUARANTINE_ROWS: QuarantineRow[] = [
  {
    id: 1,
    batch: 'batch_demo_001',
    table: 'stock_daily',
    source: 'baostock',
    rules: "['PricePositive']",
    status: 'pending_repair',
    ingested: '2026-11-17 20:45:00',
    payload: '{"code": "000002", "close": -1.0}'
  },
  {
    id: 2,
    batch: 'batch_demo_002',
    table: 'etf_daily',
    source: 'mcp',
    rules: "['OHLCLogic']",
    status: 'fixed',
    ingested: '2026-11-17 20:12:31',
    payload: '{"code": "510300", "high": 4.01, "low": 4.12}'
  }
]
