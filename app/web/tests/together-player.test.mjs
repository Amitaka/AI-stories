import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

// Exercise the real Player without an HTTP server, audio hardware, or real user files.
const source = await readFile(new URL('../src/player.ts', import.meta.url), 'utf8')
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText
const { Player } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`)
globalThis.window = globalThis

function setup(events = {}) {
  class Voice extends EventTarget {
    currentTime = 0
    duration = 1
    pause() {}
    async play() {}
  }
  const mix = { voice: new Voice(), setSpeaking() {} }
  const positions = []
  const progress = []
  const story = { id: 'temp-book', title: '暫存測試', parts: [{ part: 1, start: 0 }, { part: 2, start: 1 }],
    items: [0, 1].map(index => ({ index, part: index + 1, emotion: 'smile', pause: 0, ja: '物語を聞いてください。', zh: '一起聽故事。' })) }
  globalThis.fetch = async (url, init) => {
    if (url.endsWith('/progress')) progress.push(JSON.parse(init.body))
    return { ok: true, json: async () => structuredClone(story) }
  }
  const player = new Player(mix, { setEmotion() {} }, {
    line: () => {}, state: () => {}, ended: () => {}, reloaded: () => {}, error: assert.fail,
    position: (_story, index) => positions.push(index), ...events,
  })
  player.story = structuredClone(story)
  player.audioUrl = async () => 'data:audio/wav;base64,'
  return { player, mix, positions, progress, story }
}

test('opening a finished book after an update starts at the first new line', async () => {
  const opened = []
  const { player, story, progress } = setup({ opened: (_story, index) => opened.push(index) })
  story.progress = { index: 0, total: 1, finished: true }
  await player.open(story.id)
  assert.deepEqual(opened, [1])
  assert.equal(player.index, 1)
  assert.equal(progress.at(-1).index, 1)
  assert.equal(progress.at(-1).finished, false)
  player.stop()
})

test('opening a book without new lines follows its saved position or starts a reread', async () => {
  const { player, story } = setup()
  story.progress = { index: 1, total: 2, finished: false }
  await player.open(story.id)
  assert.equal(player.index, 1)
  story.progress.finished = true
  await player.open(story.id)
  assert.equal(player.index, 0)
  player.stop()
})

test('an explicit restart overrides a continuation and older saves can resume from their last index', async () => {
  const { player, story } = setup()
  story.progress = { index: 0, finished: true }
  await player.open(story.id)
  assert.equal(player.index, 1)
  await player.open(story.id, 0)
  assert.equal(player.index, 0)
  player.stop()
})

test('natural boundary is awaited before next part and keeps progress on the previous sentence', async () => {
  let release
  const gate = new Promise(resolve => { release = resolve })
  const calls = []
  const { player, progress, positions } = setup({ boundary: async (_s, index, ending) => {
    calls.push([index, ending]); await gate
  } })
  await player.play(0)
  const advancing = player.advance()
  await Promise.resolve()
  assert.equal(player.index, 0)
  assert.equal(progress.at(-1).index, 0)
  assert.equal(player.interlude, true)
  release(); await advancing
  assert.deepEqual(calls, [[0, false]])
  assert.equal(player.index, 1)
  assert.deepEqual(positions, [0, 1])
  player.stop()
})

test('manual next, previous and chapter selection never call the interlude hook', async () => {
  let hooks = 0
  const { player } = setup({ boundary: async () => { hooks++ } })
  await player.play(0)
  player.next(); await Promise.resolve()
  player.prev(); await Promise.resolve()
  await player.play(1)
  assert.equal(hooks, 0)
  player.stop()
})

test('ending discussion completes before the ending card and finished progress', async () => {
  const order = []
  const { player, progress } = setup({
    boundary: async (_s, _i, ending) => { assert.equal(ending, true); order.push('discussion') },
    ended: () => order.push('card'),
  })
  await player.play(1)
  await player.advance()
  assert.deepEqual(order, ['discussion', 'card'])
  assert.equal(progress.at(-1).finished, true)
  player.stop()
})

test('sentence arrival hook runs after audio and before the next part', async () => {
  const order = []
  const { player } = setup({ sentenceEnd: async () => order.push('arrival'), boundary: async () => order.push('break') })
  player.autoplay = false
  await player.play(0)
  await player.onVoiceEnded()
  assert.deepEqual(order, ['arrival'])
  clearTimeout(player.gapTimer)
  await player.advance()
  assert.deepEqual(order, ['arrival', 'arrival', 'break'])
  player.stop()
})

test('interlude voice ended events cannot advance the story', async () => {
  const { player } = setup()
  await player.play(0)
  player.interlude = true
  await player.onVoiceEnded()
  assert.equal(player.state, 'speaking')
  assert.equal(player.index, 0)
  player.stop()
})

test('changing book while awaiting a hook prevents stale continuation', async () => {
  let release
  const gate = new Promise(resolve => { release = resolve })
  const { player } = setup({ boundary: async () => gate })
  await player.play(0)
  const advancing = player.advance()
  await Promise.resolve()
  player.stop()
  release(); await advancing
  assert.equal(player.state, 'idle')
  assert.equal(player.story, undefined)
})

test('newly written part changes the old ending into a break', async () => {
  const calls = []
  const { player } = setup({ boundary: async (_s, i, ending) => calls.push([i, ending]) })
  player.story.items = player.story.items.slice(0, 1)
  await player.play(0)
  await player.advance()
  assert.deepEqual(calls, [[0, false]])
  assert.equal(player.index, 1)
  player.stop()
})

test('manual chapter selection cancels an active discussion before playing story audio', async () => {
  let cancelled = 0
  const { player } = setup({ cancelInterlude: () => cancelled++ })
  player.interlude = true
  await player.play(1)
  assert.equal(cancelled, 1)
  assert.equal(player.interlude, false)
  assert.equal(player.index, 1)
  player.stop()
})

test('an invitation while the first voice is loading enters before that first sentence', async () => {
  const order = []
  const { player } = setup({ beforeVoice: async () => { order.push('greeting'); return true },
    line: () => order.push('story') })
  await player.play(0)
  assert.deepEqual(order, ['story', 'greeting', 'story'])
  assert.equal(player.index, 0)
  assert.equal(player.state, 'speaking')
  player.stop()
})
