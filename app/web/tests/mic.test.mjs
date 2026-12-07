import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const { outputText } = ts.transpileModule(await readFile(new URL('../src/mic.ts', import.meta.url), 'utf8'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } })
const exports = {}
vm.runInNewContext(outputText, { exports })
const { encodeWav, insertTranscript, resampleMono } = exports

test('WAV has a mono 16 kHz PCM header and clipped little-endian 16-bit samples', () => {
  const wav = Buffer.from(encodeWav(Float32Array.of(-2, -0.5, 0, 0.5, 2)))
  assert.equal(wav.toString('ascii', 0, 4), 'RIFF')
  assert.equal(wav.readUInt32LE(4), wav.length - 8)
  assert.equal(wav.toString('ascii', 8, 16), 'WAVEfmt ')
  assert.equal(wav.readUInt32LE(16), 16)
  assert.equal(wav.readUInt16LE(20), 1)
  assert.equal(wav.readUInt16LE(22), 1)
  assert.equal(wav.readUInt32LE(24), 16000)
  assert.equal(wav.readUInt32LE(28), 32000)
  assert.equal(wav.readUInt16LE(32), 2)
  assert.equal(wav.readUInt16LE(34), 16)
  assert.equal(wav.toString('ascii', 36, 40), 'data')
  assert.equal(wav.readUInt32LE(40), 10)
  assert.equal(wav.length, 54)
  assert.deepEqual([44, 46, 48, 50, 52].map(i => wav.readInt16LE(i)), [-32768, -16384, 0, 16384, 32767])
})

test('downmixes and averages 48 kHz sample intervals', () => {
  const left = Float32Array.of(1, -1, 1, 0, 0, 0)
  const right = Float32Array.of(-1, 1, -1, 0.75, 0.25, 0.5)
  assert.deepEqual(Array.from(resampleMono([left, right], 48000)), [0, 0.25])
})

test('resamples a non-integer ratio, interpolates when upsampling and handles empty audio', () => {
  const dc = new Float32Array(441).fill(0.5)
  assert.deepEqual(Array.from(resampleMono([dc], 44100)), new Array(160).fill(0.5))
  assert.deepEqual(Array.from(resampleMono([Float32Array.of(0, 1)], 8000)), [0, 0.5, 1, 1])
  assert.equal(resampleMono([], 48000).length, 0)
})

test('inserts at the caret or replaces the selection with language-appropriate spacing', () => {
  const check = (value, start, end, text, expected, caret) => {
    const result = insertTranscript(value, start, end, text)
    assert.equal(result.value, expected)
    assert.equal(result.caret, caret)
  }
  check('我想散步。', 2, 4, ' 喝茶 ', '我想喝茶。', 4)
  check('今日はです。', 3, 3, '雨', '今日は雨です。', 4)
  check('Hello,friend!', 6, 6, ' my ', 'Hello, my friend!', 10)
  check('Hello there', 6, 6, 'my', 'Hello my there', 9)
  check('甲乙', 1, 1, '一\r\n二', '甲一\n二乙', 4)
  check('原本的字', 0, 2, '  ', '原本的字', 0)
})

test('limits transcript length without dropping the surrounding draft or splitting a surrogate pair', () => {
  const limited = insertTranscript('我想散步。', 2, 4, '喝一杯茶', 5)
  assert.equal(limited.value, '我想喝一。')
  assert.equal(limited.caret, 4)
  assert.equal(insertTranscript('甲乙', 1, 1, '丙', 2).value, '甲乙')
  assert.equal(insertTranscript('來', 1, 1, '𠮷', 2).value, '來')
  assert.equal(insertTranscript('來', 1, 1, '𠮷', 3).value, '來𠮷')
  assert.equal(insertTranscript('Hello!', 5, 5, 'friend', 10).value, 'Hello fri!')
})
