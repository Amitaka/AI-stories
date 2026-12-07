import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const code = Object.fromEntries(await Promise.all(['pairplay', 'autotrpg', 'party', 'trio', 'scenario', 'clips'].map(async name => [name,
  ts.transpileModule(await readFile(new URL(`../src/${name}.ts`, import.meta.url), 'utf8'),
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText])))
const flush = () => new Promise(resolve => setImmediate(resolve))
async function until(check) {
  for (let n = 0; n < 200; n++) {
    if (check()) return
    await new Promise(resolve => setTimeout(resolve, 1))
  }
  assert.fail('playback did not reach the expected state')
}

function setup(initial, { visitor, update, party = false, trio = false, start } = {}) {
  const host = { id: 'host', name: '主人' }, guest = { id: 'guest', name: '客人' }
  const second = { id: 'second', name: '小葵' }
  const calls = [], shown = [], speakers = [], staged = [], stagedSecond = [], finished = [], stopped = [], revoked = []
  class Voice extends EventTarget {
    duration = 10
    currentTime = 0
    plays = 0
    pause() {}
    async play() { this.plays++ }
  }
  const mix = { talk: new Voice(), setSpeaking() {} }
  let gets = 0
  const modules = { './character': { character: host, characters: [host, guest, second] },
    './dom': {}, './dice': { parseRoll: () => null, TUMBLE_MS: 0 } }
  const sandbox = {
    require: name => modules[name], console, Event, URL: {
      createObjectURL: blob => `blob:${blob.url}`, revokeObjectURL: url => revoked.push(url),
    }, document: { querySelector: () => ({ classList: { toggle() {} } }) },
    setInterval() {}, setTimeout: fn => setTimeout(fn, 0),
    fetch: async (url, init) => {
      calls.push({ url, method: init?.method, body: init?.body && JSON.parse(init.body) })
      if (url.includes('/audio/')) return { ok: true, blob: async () => ({ url }) }
      if (url.endsWith('/start')) await start
      const state = gets++ && update ? update : initial
      return { ok: true, json: async () => structuredClone({ state, kept: [], lengths: { short: 12 } }) }
    },
  }
  for (const name of ['clips', 'scenario', 'pairplay', 'autotrpg', 'party', 'trio']) {
    const exports = {}
    vm.runInNewContext(code[name], { ...sandbox, exports })
    modules[`./${name}`] = exports
  }
  const hooks = {
    show: (line, who, note) => shown.push({ line, who, note }),
    present: (who, slot) => (slot === 'second' ? stagedSecond : staged).push(who?.id), speaking: id => speakers.push(id),
    finished: state => finished.push(state.id), stopped: state => stopped.push(state?.id), changed() {},
    visitor: () => visitor, thinking: modules['./autotrpg'].tableThinking,
  }
  const game = trio ? new modules['./trio'].TrioTrpg(mix, hooks)
    : party ? new modules['./party'].PartyTrpg(mix, hooks, '/api/party')
      : new modules['./autotrpg'].AutoTrpg(mix, hooks, '/api/autotrpg')
  return { game, mix, calls, shown, speakers, staged, stagedSecond, finished, stopped, revoked, foesAt: modules['./autotrpg'].foesAt }
}

const line = (speaker, key) => ({ speaker, key, ja: 'こんにちは。', zh: '你好。', emotion: 'smile' })
const state = (heard = 0) => ({ id: 'game', guest: 'guest', status: 'done', heard, next: null,
  turns: [
    { speaker: 'host', kind: 'keeper', place: '第 1 回合', lines: [line('host', 'one')] },
    { speaker: 'guest', kind: 'act', place: '第 1 回合', lines: [line('guest', 'two')] },
    { speaker: 'host', kind: 'keeper', place: '第 2 回合', lines: [line('host', 'three')] },
  ], episodes: [{ episode: 1, line: 0 }, { episode: 2, line: 2 }] })

test('foes inherit the latest snapshot, keep fallen opponents and clear on an empty list', () => {
  const { foesAt } = setup(state())
  assert.equal(foesAt(state().turns, 2).length, 0)

  const turns = [
    {},
    { foes: [{ name: '食屍鬼甲', state: '倒下' }, { name: '食屍鬼乙', state: '重傷' }] },
    {},
    { foes: [{ name: '食屍鬼甲', state: '倒下' }, { name: '食屍鬼乙', state: '倒下' }] },
    { foes: [] },
    {},
  ]
  const snapshot = index => Array.from(foesAt(turns, index), foe => [foe.name, foe.state, foe.fallen])
  assert.deepEqual(snapshot(0), [])
  assert.deepEqual(snapshot(2), [['食屍鬼甲', '倒下', true], ['食屍鬼乙', '重傷', false]])
  assert.deepEqual(snapshot(3), [['食屍鬼甲', '倒下', true], ['食屍鬼乙', '倒下', true]])
  assert.deepEqual(snapshot(4), [])
  assert.deepEqual(snapshot(5), [])

  // Within a turn the dice come last: what is said before them still shows the turn before.
  const said = { zh: '她踢了過去。' }, dice = { zh: '🎲 格鬥（80）→ 35　成功', dice: true }
  const round = [
    { lines: [said], foes: [{ name: '食屍鬼甲', state: '沒受傷' }] },
    { lines: [said, said, dice, dice], foes: [{ name: '食屍鬼甲', state: '重傷' }] },
  ]
  const during = line => foesAt(round, 1, line)[0].state
  assert.deepEqual([during(0), during(1), during(2), during(3)], ['沒受傷', '沒受傷', '重傷', '重傷'])
  assert.equal(foesAt(round, 0, 0).length, 0)
  assert.equal(foesAt(round, 1)[0].state, '重傷')
})

test('automatic TRPG resumes with both voices, highlights speakers and keeps episode headings', async () => {
  const app = setup(state(1), { visitor: 'guest' })
  await flush()
  const playing = app.game.play()
  await until(() => app.mix.talk.plays === 1)
  assert.equal(app.shown.at(-1).line.speaker, 'guest')
  assert.equal(app.speakers.at(-1), 'guest')
  assert.equal(app.shown.at(-1).line.place, '第 1 回合')
  assert.deepEqual(app.staged, [])
  assert.equal(app.mix.talk.src, 'blob:/api/autotrpg/audio/guest/two')
  assert.equal(app.game.heads()[2], '第 2 集')
  app.mix.talk.currentTime = 5
  assert.equal(app.game.spoken(), .56)
  app.mix.talk.dispatchEvent(new Event('ended'))
  await until(() => app.shown.at(-1).line.key === 'three' && app.mix.talk.plays === 2)
  assert.equal(app.speakers.at(-1), 'host')
  assert.equal(app.mix.talk.src, 'blob:/api/autotrpg/audio/host/three')
  app.mix.talk.dispatchEvent(new Event('ended'))
  await playing
  assert.deepEqual(app.finished, ['game'])
  assert.deepEqual(app.calls.filter(c => c.url.endsWith('/heard')).map(c => c.body.heard), [2, 3])
  assert.equal(app.game.active, false)
  assert.equal(app.game.table.heard, 3)
})

test('pause, previous, next and interruption keep the place for resume and release the temporary guest', async () => {
  const app = setup(state())
  await flush()
  const playing = app.game.play()
  await until(() => app.mix.talk.plays === 1)
  assert.deepEqual(app.staged, ['guest'])
  app.game.controls('pause')
  assert.equal(app.game.paused, true)
  app.game.controls('next')
  await until(() => app.shown.at(-1).line.key === 'two')
  assert.equal(app.mix.talk.plays, 1)
  app.game.controls('prev')
  await until(() => app.shown.at(-1).line.key === 'one' && app.game.position === 0)
  app.game.controls('pause')
  await until(() => app.mix.talk.plays === 2)
  app.game.interrupt()
  await playing
  assert.equal(app.game.active, false)
  assert.equal(app.game.table.heard, 1)
  const resumed = app.game.play()
  await until(() => app.shown.at(-1).line.key === 'two' && app.mix.talk.plays === 3)
  await app.game.release()
  await resumed
  assert.equal(app.game.onStage, undefined)
  assert.equal(app.staged.at(-1), undefined)
  assert.ok(app.revoked.length >= 3)
})

test('background turns arrive while listening and use the next speakers own audio', async () => {
  const pending = { ...state(), status: 'writing', turns: [], next: { speaker: 'guest', kind: 'act' } }
  const complete = { ...state(), turns: state().turns.slice(1, 2) }
  const app = setup(pending, { visitor: 'guest', update: complete })
  await flush()
  const playing = app.game.play()
  await until(() => app.mix.talk.plays === 1)
  assert.match(app.shown[0].note, /客人在想探索者/)
  assert.equal(app.shown.at(-1).line.speaker, 'guest')
  app.mix.talk.dispatchEvent(new Event('ended'))
  await playing
  assert.deepEqual(app.finished, ['game'])
  assert.equal(app.game.table.heard, 1)
})

test('trio stages the second player and leaves the arrived visitor in place', async () => {
  const pending = { ...state(), second: 'second', status: 'writing', turns: [], next: { speaker: 'second', kind: 'act' } }
  const done = { ...state(), second: 'second', turns: [
    { speaker: 'host', kind: 'dice', lines: [
      { ...line('second', ''), dice: true },
      { ...line('host', ''), dice: true, zh: '🎲 食屍鬼甲的攻擊（45）→ 23　成功' },
      { ...line('host', ''), dice: true, zh: 'HP −4（10 → 6）（阿澄）' },
    ] },
    { speaker: 'second', kind: 'act', lines: [line('second', 'reply')] },
  ] }
  const app = setup(pending, { trio: true, visitor: 'guest', update: done })
  await flush()
  const playing = app.game.play()
  await until(() => app.mix.talk.plays === 1)
  assert.deepEqual(app.staged, [])
  assert.deepEqual(app.stagedSecond, ['second'])
  assert.equal(app.game.secondOnStage?.id, 'second')
  assert.match(app.shown[0].note, /小葵在想探索者/)
  assert.equal(app.shown[1].who.id, 'second', 'the dice result belongs to the investigator who rolled')
  assert.deepEqual(app.shown.slice(2, 4).map(({ line, who }) => [who.id, line.turnIndex]), [['host', 0], ['host', 0]])
  assert.equal(app.speakers.at(-1), 'second')
  assert.equal(app.mix.talk.src, 'blob:/api/trio/audio/second/reply')
  assert.equal(app.calls.filter(c => c.url.includes('/audio/')).length, 1)
  await app.game.release()
  await playing
  assert.deepEqual(app.staged, [])
  assert.deepEqual(app.stagedSecond, ['second', undefined])
  assert.equal(app.game.secondOnStage, undefined)
})

test('trio replay stages and releases both players when the visitor has gone home', async () => {
  const app = setup({ ...state(), second: 'second' }, { trio: true })
  await flush()
  await app.game.openRecord('game')
  await until(() => app.mix.talk.plays === 1)
  assert.ok(app.calls.some(c => c.url === '/api/trio/open' && c.body.id === 'game'))
  assert.deepEqual(app.staged, ['guest'])
  assert.deepEqual(app.stagedSecond, ['second'])
  await app.game.release()
  assert.deepEqual(app.staged, ['guest', undefined])
  assert.deepEqual(app.stagedSecond, ['second', undefined])
  assert.equal(app.game.onStage, undefined)
  assert.equal(app.game.secondOnStage, undefined)
})

test('trio foes follow the source turn when resuming a record, stepping, or replaying', async () => {
  const data = state(2)
  data.turns[1].lines.push(line('guest', 'two-more'))
  data.turns[1].foes = [{ name: '食屍鬼甲', state: '重傷' }]
  data.turns[2].foes = []
  const app = setup(data, { trio: true })
  const currentFoes = () => app.foesAt(app.game.table.turns, app.shown.at(-1).line.turnIndex)
  await flush()
  await app.game.openRecord('game')
  await until(() => app.mix.talk.plays === 1)
  assert.equal(app.shown.at(-1).line.key, 'two-more')
  assert.equal(currentFoes()[0].state, '重傷')

  app.game.controls('next')
  await until(() => app.mix.talk.plays === 2)
  assert.equal(app.shown.at(-1).line.key, 'three')
  assert.equal(currentFoes().length, 0)
  app.game.controls('prev')
  await until(() => app.mix.talk.plays === 3)
  assert.equal(app.shown.at(-1).line.key, 'two-more')
  assert.equal(currentFoes()[0].state, '重傷')

  await app.game.openRecord('game', 0)
  await until(() => app.mix.talk.plays === 4)
  assert.equal(app.shown.at(-1).line.key, 'one')
  assert.equal(currentFoes().length, 0)
  await app.game.release()
})

test('a trio start response cannot stage anyone after the room has been released', async () => {
  let respond
  const start = new Promise(resolve => { respond = resolve })
  const app = setup({ ...state(), second: 'second' }, { trio: true, visitor: 'guest', start })
  await flush()
  const opening = app.game.open({ guest: 'guest', second: 'second', source: 'scout', chooser: 'guest', length: 'short' })
  await app.game.release()
  respond()
  await opening
  assert.equal(app.game.active, false)
  assert.deepEqual(app.stagedSecond, [])
  assert.equal(app.mix.talk.plays, 0)
})

test('party user actions and dice are unspoken, use the chat name and remain in playback order', async () => {
  const data = { ...state(), turns: [
    { speaker: 'user', kind: 'user', lines: [{ ...line('user', ''), dice: true, ja: '', zh: '我推開門' }] },
    { speaker: 'user', kind: 'dice', lines: [{ ...line('user', ''), dice: true, ja: '', zh: '🎲 觀察（70）→ 40　成功' }] },
    { speaker: 'host', kind: 'keep', lines: [line('host', 'answer')] },
  ] }
  const app = setup(data, { visitor: 'guest', party: true })
  await flush()
  const playing = app.game.play()
  await until(() => app.mix.talk.plays === 1)
  assert.deepEqual(app.shown.slice(0, 2).map(s => [s.who.id, s.who.name]), [['user', '你'], ['user', '你']])
  assert.equal(app.calls.filter(c => c.url.includes('/audio/')).length, 1)
  assert.equal(app.calls.find(c => c.url.includes('/audio/')).url, '/api/party/audio/host/answer')
  app.mix.talk.dispatchEvent(new Event('ended'))
  await playing
  assert.equal(app.game.table.heard, 3)
})

test('party waits at the user turn and sends action, pass and roll to its own routes', async () => {
  const data = { ...state(), stage: 'user', status: 'waiting', turns: [] }
  const app = setup(data, { visitor: 'guest', party: true })
  await flush()
  await app.game.play()
  assert.deepEqual(app.stopped, ['game'])
  assert.equal(app.calls.filter(c => c.url.includes('/audio/')).length, 0)
  await app.game.act('我查門鎖')
  await app.game.pass()
  await app.game.roll()
  assert.deepEqual(app.calls.filter(c => /\/(act|pass|roll)$/.test(c.url)).map(c => [c.url, c.body]), [
    ['/api/party/act', { text: '我查門鎖' }], ['/api/party/pass', undefined], ['/api/party/roll', undefined],
  ])
})
