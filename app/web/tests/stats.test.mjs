import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const { outputText } = ts.transpileModule(await readFile(new URL('../src/stats.ts', import.meta.url), 'utf8'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } })
const exports = {}
vm.runInNewContext(outputText, { exports })
const { formatDuration } = exports

test('durations below one minute include zero and fractional seconds', () => {
  assert.equal(formatDuration(0), '不到 1 分鐘')
  assert.equal(formatDuration(59.9), '不到 1 分鐘')
})

test('durations below one hour show whole minutes', () => {
  assert.equal(formatDuration(60), '1 分鐘')
  assert.equal(formatDuration(119), '1 分鐘')
  assert.equal(formatDuration(3599), '59 分鐘')
})

test('durations of an hour or more omit zero minutes', () => {
  assert.equal(formatDuration(3600), '1 小時')
  assert.equal(formatDuration(3659), '1 小時')
  assert.equal(formatDuration(3660), '1 小時 1 分鐘')
  assert.equal(formatDuration(9000), '2 小時 30 分鐘')
  assert.equal(formatDuration(86400), '24 小時')
})
