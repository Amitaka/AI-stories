import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const source = await readFile(new URL('../src/together.ts', import.meta.url), 'utf8')
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText
const host = { id: 'claude', name: 'Claude', accent: '#ffb870', room: '橙花書房' }
const guest = { id: 'gpt', name: 'GPT', accent: '#cfbdff', room: '白龍雲居' }

class Element {
  hidden = false
  children = []
  attributes = {}
  style = { setProperty() {} }
  classes = new Set()
  classList = { add: c => this.classes.add(c), remove: c => this.classes.delete(c), toggle: (c, yes) => yes ? this.classes.add(c) : this.classes.delete(c) }
  append(...items) { this.children.push(...items) }
  after() {}
  focus() {}
  replaceWith() {}
  setAttribute(key, value) { this.attributes[key] = value }
  addEventListener() {}
  replaceChildren(...items) { this.children = [...items] }
  queried = new Map()
  querySelector(key) { if (!this.queried.has(key)) this.queried.set(key, new Element()); return this.queried.get(key) }
  querySelectorAll() { return [] }
}

function setup(segments, options = {}) {
  let time = 0
  const requests = [], spoken = [], display = []
  const elements = new Map()
  elements.set('#invite-popover', Object.assign(new Element(), { hidden: true }))
  const exports = {}
  const key = 'together-visit:claude'
  const saved = new Map(options.savedVisit ? [[key, JSON.stringify(options.savedVisit)]] : [])
  const storage = { getItem: k => saved.get(k) ?? null, setItem: (k, value) => saved.set(k, value), removeItem: k => saved.delete(k) }
  const sandbox = {
    exports, require: name => name === './character' ? { character: host, characters: [host, guest] }
      : { CharacterStage: class { ready = Promise.resolve(); dispose() {} setEmotion(emotion) { this.emotion = emotion } } },
    localStorage: storage, sessionStorage: storage, AbortController, AbortSignal, console, URL, DOMException,
    document: { querySelector: key => { if (!elements.has(key)) elements.set(key, new Element()); return elements.get(key) },
      createElement: () => new Element(), addEventListener() {} },
    addEventListener() {}, requestAnimationFrame: callback => callback(), innerWidth: options.width ?? 1200, innerHeight: 800,
    setInterval: () => 0,
    setTimeout: (callback, ms) => { time += ms; queueMicrotask(callback) }, performance: { now: () => time },
    fetch: async (url, init) => {
      requests.push({ url, method: init.method, body: init.body && JSON.parse(init.body) })
      if (init.signal?.aborted) throw new DOMException('Aborted', 'AbortError')
      const custom = options.respond && await options.respond(url, init)
      if (custom) return { ok: true, json: async () => custom, blob: async () => new Blob(['fake']) }
      const data = url.includes('/segments') ? { segments: { q0: { kind: 'quip', index: 0, ...segments() }, end: { kind: 'ending', index: 1, ...segments() }, wrap: { status: 'ready', lines: [{ speaker: 'claude', key: 'wrap' }] } } }
        : url.includes('together-wrap') ? { speaker: 'claude', key: 'wrap', ja: '話の余韻を楽しもう。', zh: '慢慢回味吧。', emotion: 'smile' } : {}
      return { ok: true, json: async () => data, blob: async () => new Blob(['fake']) }
    },
  }
  vm.runInNewContext(compiled, sandbox)
  const story = { id: 'book', parts: [{ part: 1, start: 0, zh: '第一話' }, { part: 2, start: 1, zh: '第二話' }],
    items: [{ index: 0, part: 1 }, { index: 1, part: 2 }] }
  const player = { story: options.idle ? undefined : story, index: 0, state: options.idle ? 'idle' : 'speaking',
    duringInterlude: async task => task() }
  class Voice extends EventTarget {
    pause() {}
    async play() { if (options.autoEnd) queueMicrotask(() => this.dispatchEvent(new Event('ended'))) }
  }
  const mix = { voice: new Voice(), setSpeaking() {} }
  const together = new exports.Together(player, mix, (...args) => display.push(args), () => {})
  if (!options.idle) {
    void together.showGuest(guest)
    together.visit = { host: host.id, guest: guest.id, story_id: 'book', heard_from: 0 }
    together.restored = true
  }
  const playOne = together.playOne.bind(together)
  together.playOne = async line => { spoken.push(line) }
  return { together, story, player, requests, spoken, display, playOne, elements, mix, savedVisit: () => storage.getItem(key), time: () => time }
}

test('quick-remark waiting stops after thirty seconds if the written lines are still recording', async () => {
  const app = setup(() => ({ status: 'ready', lines: [{ speaker: 'gpt', key: 'quip', ready: false }], turns: 1, audio_turns: 0 }))
  await app.together.boundary(app.story, 0, false)
  assert.equal(app.time(), 30_000)
  assert.equal(app.spoken.length, 0)
  assert.equal(app.together.active, false)
  assert.ok(app.requests.some(r => r.body?.played === 'q0'))
})

test('a quick remark plays when both voices finish recording inside the extended wait', async () => {
  const app = setup(() => ({ status: 'ready', turns: 2,
    lines: [{ speaker: 'gpt', key: 'first', ready: true }, { speaker: 'claude', key: 'reply', ready: app.time() >= 20_000 }],
    audio_turns: app.time() >= 20_000 ? 2 : 1,
  }))
  await app.together.boundary(app.story, 0, false)
  assert.equal(app.time(), 20_000)
  assert.deepEqual(app.spoken.map(line => line.key), ['first', 'reply'])
})

test('a quick remark keeps the recorded exchange if its last turn fails or times out', async () => {
  for (const status of ['failed', 'writing']) {
    const lines = [{ speaker: 'gpt', key: 'first', turn: 0, ready: true }, { speaker: 'claude', key: 'reply', turn: 1, ready: true },
      { speaker: 'gpt', key: 'unfinished', turn: 2, ready: false }]
    const app = setup(() => ({ status, lines }))
    await app.together.boundary(app.story, 0, false)
    assert.equal(app.time(), status === 'failed' ? 0 : 30_000)
    assert.deepEqual(app.spoken.map(line => line.key), ['first', 'reply'])
  }
})

test('ending waits at most sixty seconds for the first four audio-ready turns', async () => {
  const lines = [{ speaker: 'claude', key: 'first', turn: 0, ready: true }]
  const app = setup(() => ({ status: 'writing', lines }))
  await app.together.boundary(app.story, 1, true)
  assert.equal(app.time(), 60_000)
  assert.equal(app.spoken.length, 0)
  assert.ok(!app.requests.some(r => r.url.includes('wrap')))
})

test('ending starts at four recorded turns, then wraps after twenty seconds of missing text', async () => {
  const lines = Array.from({ length: 8 }, (_, i) => ({ speaker: i % 2 ? 'gpt' : 'claude', key: String(i), turn: Math.floor(i / 2), ready: true }))
  const app = setup(() => ({ status: 'writing', lines, turns: 4, audio_turns: 4 }))
  await app.together.boundary(app.story, 1, true)
  assert.equal(app.spoken.length, 9)
  assert.equal(app.spoken.at(-1).key, 'wrap')
  assert.equal(app.time(), 20_000)
})

test('an ending with six recorded turns and a failed seventh plays the opening and the backup', async () => {
  const lines = Array.from({ length: 11 }, (_, i) => {
    const turn = Math.floor((i + 1) / 2)
    return { speaker: turn % 2 ? 'gpt' : 'claude', key: String(i), turn, ready: true }
  })
  const app = setup(() => ({ status: 'failed', lines }))
  await app.together.boundary(app.story, 1, true)
  assert.equal(app.time(), 0)
  assert.deepEqual(app.spoken.map(line => line.key), [...lines.map(line => line.key), 'wrap'])
})

test('a failed ending stops before a partially recorded turn', async () => {
  const lines = [
    { speaker: 'claude', key: 'first', turn: 0, ready: true },
    { speaker: 'gpt', key: 'partial', turn: 1, ready: true },
    { speaker: 'gpt', key: 'missing', turn: 1, ready: false },
    { speaker: 'claude', key: 'later', turn: 2, ready: true },
  ]
  const app = setup(() => ({ status: 'failed', lines }))
  await app.together.boundary(app.story, 1, true)
  assert.deepEqual(app.spoken.map(line => line.key), ['first', 'wrap'])
})

test('streamed later turns play as they arrive without waiting for the full ending', async () => {
  let polls = 0
  const app = setup(() => {
    const count = Math.min(24, 8 + Math.floor(polls++ / 3) * 2)
    return { status: count === 24 ? 'ready' : 'writing', turns: count / 2, audio_turns: count / 2,
      lines: Array.from({ length: count }, (_, i) => ({ speaker: i % 2 ? 'gpt' : 'claude', key: String(i), turn: Math.floor(i / 2), ready: true })) }
  })
  await app.together.boundary(app.story, 1, true)
  assert.equal(app.spoken.length, 24)
  assert.deepEqual(app.spoken.map(l => l.key), Array.from({ length: 24 }, (_, i) => String(i)))
  assert.ok(!app.requests.some(r => r.url.includes('wrap')))
})

test('skip aborts the waiting discussion and lets the player continue', async () => {
  const app = setup(() => ({ status: 'pending', lines: [], turns: 0, audio_turns: 0 }))
  app.together.display = () => app.together.skip()
  await app.together.boundary(app.story, 0, false)
  assert.equal(app.spoken.length, 0)
  assert.equal(app.together.active, false)
})

test('chapter entry gives the first interlude time to record without playing it ahead of its stop', async () => {
  const app = setup(() => ({ status: 'ready', lines: [{ speaker: 'gpt', key: 'first', ready: app.time() >= 5000 }] }), {
    respond: url => url.endsWith('/position') ? { chapter_chats: ['q0'], segments: { q0: { kind: 'quip', index: 0, status: 'writing', lines: [] } } } : null,
  })
  app.together.visit.status = 'listening'
  assert.equal(await app.together.beforeVoice(), true)
  assert.equal(app.time(), 5000)
  assert.equal(app.spoken.length, 0)
  assert.match(app.display[0][3], /正在小聲商量這一章要聊什麼/)
  assert.equal(await app.together.beforeVoice(), false)
  assert.equal(app.requests.filter(r => r.url.endsWith('/position')).length, 1)
})

test('chapter entry waits while the two pick their stops, then for the first one they picked', async () => {
  const picked = { kind: 'quip', index: 0, status: 'ready', lines: [{ speaker: 'gpt', key: 'first', ready: true }] }
  const app = setup(() => ({}), {
    respond: url => url.endsWith('/position') ? { planning: [1], chapter_chats: [], segments: {} }
      : url.includes('/segments') ? (app.time() < 3000 ? { planning: [1], chapter_chats: [], segments: {} }
        : { planning: [], chapter_chats: ['q0'], segments: { q0: picked } }) : null,
  })
  app.together.visit.status = 'listening'
  assert.equal(await app.together.beforeVoice(), true)
  assert.equal(app.time(), 3000)
  assert.match(app.display[0][3], /正在小聲商量這一章要聊什麼/)
  // The stop they picked is where the story then pauses.
  await app.together.boundary(app.story, 0, false)
  assert.deepEqual(app.spoken.map(l => l.key), ['first'])
})

test('chapter entry goes straight on when the two picked nothing in this part', async () => {
  const app = setup(() => ({}), {
    respond: url => url.endsWith('/position') ? { planning: [], chapter_chats: [], segments: {} } : null,
  })
  app.together.visit.status = 'listening'
  assert.equal(await app.together.beforeVoice(), false)
  assert.equal(app.time(), 0)
  assert.equal(app.display.length, 0)
})

test('chapter entry resumes after three minutes and leaves the queued work running', async () => {
  const app = setup(() => ({ status: 'writing', lines: [] }), {
    respond: url => url.endsWith('/position') ? { chapter_chats: ['end'], segments: { end: { kind: 'ending', index: 1, status: 'writing', lines: [] } } } : null,
  })
  app.together.visit.status = 'listening'; app.player.index = 1
  assert.equal(await app.together.beforeVoice(), true)
  assert.equal(app.time(), 180_000)
  assert.equal(app.together.active, false)
  assert.equal(app.requests.filter(r => r.body?.played).length, 0)
})

test('skipping chapter preparation continues immediately without skipping any later interlude', async () => {
  const app = setup(() => ({ status: 'writing', lines: [] }), {
    respond: url => url.endsWith('/position') ? { chapter_chats: ['q0'], segments: { q0: { kind: 'quip', index: 0, status: 'writing', lines: [] } } } : null,
  })
  app.together.visit.status = 'listening'
  app.together.display = () => app.together.skip()
  assert.equal(await app.together.beforeVoice(), true)
  assert.equal(app.time(), 0)
  assert.equal(app.together.active, false)
  assert.equal(app.requests.filter(r => r.body?.played).length, 0)
})

test('ending-only skips quick remarks, and lines without a stop have no hook', async () => {
  const app = setup(() => ({ status: 'ready', lines: [], turns: 2, audio_turns: 2 }))
  app.together.chat = 'ending_only'
  await app.together.boundary(app.story, 0, false)
  assert.equal(app.requests.length, 0)
  app.together.chat = 'often'
  await app.together.boundary(app.story, 3, false)
  assert.ok(!app.requests.some(r => r.url.includes('/position')))
  await app.together.boundary(app.story, 0, false)
  assert.ok(app.requests.some(r => r.body?.played === 'q0'))
})

test('inviting starts generation immediately, blinks the visit chip and keeps the current sentence playing', async () => {
  const app = setup(() => ({}), { respond: url => url.endsWith('/visit') ? { status: 'arriving' }
    : url.includes('/segments') ? { status: 'arriving', segments: { enter: { status: 'writing', lines: [] } } } : null })
  app.together.visit = undefined
  await app.together.hideGuest(false)
  await app.together.invite(guest)
  assert.equal(app.player.state, 'speaking')
  assert.equal(app.together.active, false)
  assert.equal(app.together.guest, undefined)
  assert.match(app.elements.get('#btn-invite').title, /GPT 正在過來/)
  assert.match(app.together.chip.children[0].className, /visit-pending/)
})

test('the host pauses after her sentence while the arrival is recorded, then the guest enters', async () => {
  let polls = 0
  const app = setup(() => ({}), { respond: url => url.includes('/segments') ? {
    status: 'arriving', segments: { enter: { status: polls++ < 3 ? 'writing' : 'ready', lines: [{ speaker: 'gpt', key: 'enter', ready: true }] } },
  } : {} })
  await app.together.hideGuest(false)
  app.together.visit.status = 'arriving'
  app.together.playLines = async ident => app.spoken.push(ident)
  assert.equal(await app.together.sentenceEnd(), true)
  assert.ok(app.display.some(([, , waiting, note]) => waiting && /GPT 正在過來/.test(note)))
  assert.deepEqual(app.spoken, ['enter'])
})

test('skipping the arrival wait lets the story go on and does not wait again', async () => {
  const app = setup(() => ({}), { respond: url => url.includes('/segments')
    ? { status: 'arriving', segments: { enter: { status: 'writing', lines: [] } } } : {} })
  await app.together.hideGuest(false)
  app.together.visit.status = 'arriving'
  app.together.display = () => app.together.skip()
  assert.equal(await app.together.sentenceEnd(), false)
  const before = app.time()
  app.together.display = () => assert.fail('should not wait twice')
  assert.equal(await app.together.sentenceEnd(), false)
  assert.equal(app.time(), before)
})

test('entry waits for all audio and admits only at a sentence hook with the actual heard index', async () => {
  let ready = false
  const app = setup(() => ({}), { respond: url => url.includes('/segments') ? {
    status: 'arriving', segments: { enter: { status: 'ready', lines: [{ speaker: 'gpt', key: 'enter', ready }] } },
  } : {} })
  await app.together.hideGuest(false)
  app.together.visit.status = 'arriving'
  app.together.playLines = async ident => app.spoken.push(ident)
  assert.equal(await app.together.sentenceEnd(), false)
  assert.equal(app.together.guest, undefined)
  ready = true; app.player.index = 1
  assert.equal(await app.together.sentenceEnd(), true)
  assert.equal(app.together.visit.heard_from, 2)
  assert.equal(app.together.guest.id, 'gpt')
  assert.deepEqual(app.spoken, ['enter'])
  assert.ok(app.requests.some(r => r.body?.entered === true && r.body.index === 2))
})

test('preparing to leave is visible and the second click leaves silently without playback', async () => {
  const app = setup(() => ({}), { respond: url => url.includes('/segments') ? { status: 'leaving', segments: { leave: { status: 'writing', lines: [] } } } : {} })
  await app.together.depart(false)
  assert.match(app.elements.get('#btn-invite').title, /GPT 準備回去/)
  assert.equal(app.player.state, 'speaking')
  assert.ok(app.requests.some(r => r.body?.now === false))
  await app.together.depart(true)
  assert.equal(app.together.visit, undefined)
  assert.equal(app.together.guest, undefined)
  assert.equal(app.spoken.length, 0)
  assert.ok(app.requests.some(r => r.body?.now === true))
})

test('an idle room restores the guest and plays her farewell without opening the finished book', async () => {
  const savedVisit = { host: host.id, guest: guest.id, story_id: 'book', heard_from: 1, status: 'listening' }
  const lines = [guest, host].map(who => ({ speaker: who.id, key: who.id, emotion: 'smile', ready: true }))
  let farewellReady = false
  const app = setup(() => ({}), { idle: true, savedVisit, autoEnd: true, respond: (url, init) => {
    if (url.endsWith('/visit')) {
      if (init.method === 'POST') return savedVisit
      return { status: JSON.parse(init.body).now ? 'left' : 'leaving' }
    }
    if (url.includes('/segments')) return {
      status: 'leaving', segments: { leave: { status: farewellReady ? 'ready' : 'writing', lines } },
    }
  } })
  app.together.playOne = app.playOne
  await app.together.restore()
  assert.equal(app.together.guest, guest)
  assert.equal(app.together.guestSprite.canvas.classes.has('present'), true)
  app.together.toggle()
  const sendOff = app.elements.get('#invite-popover').children.find(child => child.textContent === '請她回去')
  assert.ok(sendOff)
  assert.ok(app.requests.some(r => r.method === 'POST' && r.body?.restore && r.body?.idle))
  assert.equal(app.display.length, 0, 'a listening guest returns without an entrance')

  const depart = app.together.depart.bind(app.together)
  let departure
  app.together.depart = (...args) => {
    departure = depart(...args)
    return departure
  }
  sendOff.onclick()
  await departure
  assert.match(app.elements.get('#btn-invite').title, /GPT 準備回去/)
  assert.equal(app.display.length, 0)
  farewellReady = true
  await app.together.pollVisit()
  assert.deepEqual(app.display.map(([line]) => line.speaker), [guest.id, host.id])
  assert.deepEqual(app.requests.filter(r => r.url.includes('/audio/')).map(r => r.url),
    ['/api/together/book/audio/gpt/gpt', '/api/together/book/audio/claude/claude'])
  assert.equal(app.requests.filter(r => r.url === '/api/together/book/played').length, 2)
  assert.equal(app.savedVisit(), null)
  assert.equal(app.together.guest, undefined)
  assert.match(app.elements.get('#btn-invite').title, /邀請朋友來橙花書房/)
  assert.equal(app.player.story, undefined)
  assert.equal(app.player.state, 'idle')
  assert.ok(app.requests.every(r => !r.url.startsWith('/api/stories/') && !r.url.endsWith('/position')))
})

test('the extra player shares sprite and portrait behavior without taking the visit slot', async () => {
  const second = { id: 'second', name: '小葵', accent: '#ffaabb' }
  const app = setup(() => ({}))
  const { together } = app
  await together.presentSecond(second)
  const firstSlot = together.guestSprite, secondSlot = together.secondSprite
  assert.equal(firstSlot.canvas.classes.has('present'), true)
  assert.equal(secondSlot.canvas.classes.has('present'), true)
  assert.equal(secondSlot.canvas.id, 'guest2')
  together.setSpeaker(second.id, 'think')
  assert.equal(together.frame(.7), 0)
  assert.equal(firstSlot.stage.mouth, 0)
  assert.equal(secondSlot.stage.mouth, .7)
  assert.equal(secondSlot.stage.emotion, 'think')
  assert.ok(app.elements.get('#character').classes.has('listening'))
  assert.ok(firstSlot.canvas.classes.has('listening'))
  assert.ok(!secondSlot.canvas.classes.has('listening'))
  const leaving = together.presentSecond()
  await together.presentSecond(second)
  await leaving
  assert.equal(secondSlot.canvas.classes.has('present'), true, 'an earlier fade cannot remove a new entrance')
  await together.presentSecond()
  assert.equal(secondSlot.canvas.classes.has('present'), false)
  assert.equal(together.settled, guest)
  assert.equal(firstSlot.canvas.classes.has('present'), true)

  const narrow = setup(() => ({}), { width: 600 })
  await narrow.together.presentSecond(second)
  narrow.together.setSpeaker(second.id, 'smile')
  const firstAvatar = narrow.elements.get('#guest-avatar'), secondAvatar = narrow.elements.get('#guest2-avatar')
  assert.equal(firstAvatar.hidden, false)
  assert.equal(secondAvatar.hidden, false)
  assert.ok(firstAvatar.classes.has('listening'))
  assert.ok(secondAvatar.classes.has('speaking'))
  await narrow.together.presentSecond()
  assert.equal(firstAvatar.hidden, false)
  assert.equal(secondAvatar.hidden, true)
})

test('a guest invited with no book open comes into the room, then stays when a book is opened', async () => {
  const lines = [guest, host].map(who => ({ speaker: who.id, key: who.id, emotion: 'smile', ready: true }))
  let ready = false, busy = true
  const app = setup(() => ({}), { idle: true, autoEnd: true, respond: (url, init) => {
    if (url.endsWith('/visit')) return { status: 'arriving', story_id: null }
    if (url.includes('/segments')) return { status: 'arriving', segments: { enter: { status: ready ? 'ready' : 'writing', lines: ready ? lines : [] } } }
  } })
  app.together.busy = () => busy
  app.together.playOne = app.playOne
  app.together.toggle()
  const invitee = app.elements.get('#invite-popover').children.find(child => child.className === 'invite-person')
  assert.ok(invitee, 'the list of friends is offered with no book open')
  await app.together.invite(guest)
  assert.deepEqual(app.requests.find(r => r.url === '/api/together/visit').body,
    { guest: 'gpt', story_id: null, index: 0, mid_story: false, chat: 'often' })
  assert.match(app.together.chip.children[1], /GPT 正在過來/)
  await app.together.pollVisit()
  assert.equal(app.display.length, 0, 'the room is not held up while she is on her way')
  ready = true
  await app.together.pollVisit()
  assert.equal(app.together.guest, undefined, 'she waits while the host is talking')
  busy = false
  await app.together.pollVisit()
  assert.equal(app.together.guest, guest)
  assert.deepEqual(app.display.map(([line]) => line.speaker), [guest.id, host.id])
  assert.deepEqual(app.requests.find(r => r.url === '/api/together/_room/position').body.entered, true)
  assert.deepEqual(app.requests.filter(r => r.url.includes('/audio/')).map(r => r.url),
    ['/api/together/_room/audio/gpt/gpt', '/api/together/_room/audio/claude/claude'])
  assert.equal(app.requests.filter(r => r.url === '/api/together/_room/played').length, 2)
  assert.equal(JSON.parse(app.savedVisit()).status, 'listening')

  const before = app.requests.length
  await app.together.pollVisit()
  assert.equal(app.requests.length, before, 'a settled guest in an idle room is not polled')
  app.player.story = app.story; app.player.state = 'loading'
  await app.together.position(app.story, 0)
  assert.equal(app.together.guest, guest)
  assert.equal(JSON.parse(app.savedVisit()).story_id, 'book')
  assert.ok(app.requests.some(r => r.url === '/api/together/book/position' && r.body.index === 0))
})

test('a narrow idle room restores the visitor avatar', async () => {
  const savedVisit = { host: host.id, guest: guest.id, story_id: 'book', heard_from: 1, status: 'listening' }
  const app = setup(() => ({}), { idle: true, savedVisit, width: 600, respond: () => savedVisit })
  await app.together.restore()
  assert.equal(app.elements.get('#guest-avatar').src, '/c/gpt/portrait')
  assert.equal(app.elements.get('#guest-avatar').hidden, false)
  assert.equal(app.elements.get('#guest').hidden, true)
})

test('played is sent only after a natural audio end and once for a line', async () => {
  const app = setup(() => ({}), { autoEnd: true })
  const line = { speaker: 'gpt', key: '0123456789ab', emotion: 'smile', ja: 'テストの台詞を聞いてね。', zh: '聽聽這句。' }
  await app.playOne(line, new AbortController().signal, 'enter', 0)
  assert.equal(app.requests.filter(r => r.url.endsWith('/played')).length, 1)
  assert.deepEqual(JSON.parse(JSON.stringify(app.requests.find(r => r.url.endsWith('/played')).body)), { segment: 'enter', line: 0 })
  await app.playOne(line, new AbortController().signal, 'enter', 0)
  assert.equal(app.requests.filter(r => r.url.endsWith('/played')).length, 1)
  await app.playOne(line, new AbortController().signal, 'after-1', 2, false)
  assert.equal(app.requests.filter(r => r.url.endsWith('/played')).length, 1)
})

test('next, skip and audio errors never send played acknowledgements', async () => {
  for (const action of ['next', 'skip', 'error']) {
    const app = setup(() => ({}))
    app.together.active = true
    const controller = new AbortController()
    const playing = app.playOne({ speaker: 'gpt', key: '0123456789ab', emotion: 'smile' }, controller.signal, 'after-1', 0)
    for (let i = 0; i < 10; i++) await Promise.resolve()
    if (action === 'next') app.together.controls('next')
    else if (action === 'skip') controller.abort()
    else app.mix.voice.dispatchEvent(new Event('error'))
    await playing
    assert.equal(app.requests.filter(r => r.url.endsWith('/played')).length, 0, action)
  }
})

test('prev marks the replay range so replayed lines are not acknowledged', () => {
  const app = setup(() => ({}))
  app.together.active = true; app.together.playingLine = true; app.together.lineIndex = 3
  app.together.controls('prev')
  assert.equal(app.together.replayThrough, 3)
  assert.equal(app.together.nextIndex, 2)
})
