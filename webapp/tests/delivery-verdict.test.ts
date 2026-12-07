/**
 * 交付校验判定纯函数测试（node --test，零新依赖）。
 *
 * 注意：本文件**未纳入完整静态类型检查**（webapp 缺 @types/node）。
 * 由 Node 实际执行提供运行证据，不声称 tsc 已检查本文件。
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'

import { deriveReadings, deriveVerdict, formatUnknown } from '../src/pages/delivery/verdict.ts'

test('V-01 cancelled 先于通用失败（有 error 也判已取消）', () => {
  const v = deriveVerdict({
    state: 'cancelled',
    exit_confirmed: true,
    error: { code: 'KERNEL_ERROR', message: '进程被杀' }
  })
  assert.equal(v.label, '已取消')
  assert.equal(v.tone, 'warn')
  assert.equal(v.showSuccess, false)
})

test('V-02 取消未确认退出时不得说已停止', () => {
  const v = deriveVerdict({ state: 'cancelled', exit_confirmed: false })
  assert.match(v.reason, /未确认/)
})

test('V-03 显式错误码优先展示', () => {
  const v = deriveVerdict({ state: 'err', error: { code: 'MANIFEST_VERSION', message: '只收 v1' } })
  assert.equal(v.tone, 'err')
  assert.match(v.reason, /MANIFEST_VERSION/)
  assert.equal(v.showSuccess, false)
})

test('V-04 运行中不显示成功', () => {
  const v = deriveVerdict({ state: 'running' })
  assert.equal(v.tone, 'idle')
  assert.equal(v.showSuccess, false)
})

test('V-05 done 才显示成功', () => {
  const v = deriveVerdict({ state: 'done' })
  assert.equal(v.tone, 'ok')
  assert.equal(v.showSuccess, true)
})

test('V-06 缺字段不塌成 undefined', () => {
  const v = deriveVerdict({})
  assert.ok(!JSON.stringify(v).includes('undefined'))
  assert.equal(v.state, 'unknown')
})

test('V-07 formatUnknown 空值统一占位', () => {
  assert.equal(formatUnknown(null), '—')
  assert.equal(formatUnknown(undefined), '—')
  assert.equal(formatUnknown('  '), '—')
  assert.equal(formatUnknown(0), '0')
})

test('V-08 读数为空时仍是数组且值为占位', () => {
  const rows = deriveReadings(null)
  assert.ok(Array.isArray(rows))
  assert.ok(rows.length >= 5)
  assert.ok(rows.every((r) => r.value === '—'))
})

test('V-09 读数取结构化字段而非原始 JSON', () => {
  const rows = deriveReadings({
    db: { tables: 3, readings: 12 },
    schema: { state: 'ok' },
    manifest: { version: 1 },
    integrity: { ok: true }
  })
  const map = Object.fromEntries(rows.map((r) => [r.key, r.value]))
  assert.equal(map['db.tables'], '3')
  assert.equal(map['schema.state'], 'ok')
  assert.equal(map['manifest.version'], '1')
})

test('V-10 失败夹具：err 状态不得显示成功', () => {
  const v = deriveVerdict({ state: 'err' })
  assert.equal(v.showSuccess, false)
  assert.equal(v.tone, 'err')
})
