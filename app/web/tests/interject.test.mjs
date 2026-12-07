import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const code = ts.transpileModule(await readFile(new URL('../src/interject.ts', import.meta.url), 'utf8'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText

function element() {
  const listeners = {}
  const classes = new Set()
  return {
    hidden: true, disabled: false, value: '', placeholder: '', textContent: '', style: {}, scrollHeight: 20, children: [],
    classList: { toggle: (name, on) => on ? classes.add(name) : classes.delete(name), has: name => classes.has(name) },
    addEventListener: (type, fn) => { listeners[type] = fn },
    fire: (type, event = {}) => listeners[type]?.({ preventDefault() {}, stopPropagation() {}, ...event }),
    replaceChildren(...nodes) { this.children = nodes; this.textContent = '' },
    append(...nodes) { this.children.push(...nodes) },
    querySelectorAll: () => [],
    click() { listeners.click?.({ stopPropagation() {} }) },
    focus() { doc.activeElement = this; listeners.focus?.() },
    blur() { if (doc.activeElement === this) doc.activeElement = null; listeners.blur?.() },
  }
}
const doc = { activeElement: null, createElement: () => element() }

/** A paused story with nobody else in the room, and a server that answers `reply`. `follow`: what
 *  it answers each time the turns after the first are asked for, one `next()` at a time. */
function room(reply = { lines: [{ key: 'k1', ja: 'うん', zh: '嗯', emotion: 'smile' }], live: true }, follow = []) {
  const state = { story: 'book', index: 4, paused: true, playing: false, blocked: undefined, docked: false, guest: undefined }
  const turns = follow.map((data) => {
    let open
    return { data, gate: new Promise(resolve => { open = resolve }), open }
  })
  let asked = 0
  const log = []
  const calls = []
  let release
  const gate = new Promise(resolve => { release = resolve })
  const fetch = async (url, init) => {
    calls.push({ url, method: init.method, body: JSON.parse(init.body) })
    if (init.method === 'DELETE') return { ok: true, json: async () => ({ ok: true }) }
    if (url.endsWith('/more')) {
      const turn = turns[asked++]
      await Promise.race([turn.gate, new Promise((_, reject) => init.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))))])
      return { ok: true, json: async () => turn.data }
    }
    await gate
    if (init.signal.aborted) throw new DOMException('aborted', 'AbortError')
    return typeof reply === 'string'
      ? { ok: false, status: 409, json: async () => ({ detail: reply }) }
      : { ok: true, json: async () => reply }
  }
  const exports = {}
  vm.runInNewContext(code, { exports, document: doc, fetch, AbortController, Date, Math, DOMException })
  doc.activeElement = null
  const view = { form: element(), input: element(), send: element(), hint: element(), box: element(), tab: element(), name: '克勞德' }
  const hooks = {
    place: () => state.story ? { story: state.story, index: state.index } : undefined,
    stopped: () => state.paused,
    paused: () => state.paused,
    blocked: () => state.blocked,
    guest: () => state.guest,
    docked: () => state.docked,
    undock: () => { state.docked = false; log.push('undock') },
    dock: mode => { state.docked = true; log.push(`dock:${mode}`) },
    pause: () => { state.paused = true; state.playing = false; log.push('pause') },
    said: text => log.push(`said:${text}`),
    speak: lines => log.push(`speak:${lines.map(l => l.zh).join('')}`),
    restore: () => log.push('restore'),
    resume: () => { state.paused = false; log.push('resume') },
    error: message => log.push(`error:${message}`),
  }
  const bar = new exports.Interject(view, hooks)
  const settle = () => new Promise(resolve => setTimeout(resolve, 0))
  const send = async (text) => {
    view.input.value = text
    view.input.fire('keydown', { key: 'Enter' })
    await settle()
  }
  const next = async () => { turns.find(t => t.open)?.open(); turns.find(t => t.open).open = undefined; await settle() }
  return { bar, view, state, log, calls, release: async () => { release(); await settle() }, send, settle, next }
}

test('the bar shows only while the story is paused and nobody else has the room', () => {
  const { bar, view, state } = room()
  bar.sync()
  assert.equal(view.form.hidden, false)
  assert.ok(view.box.classList.has('interject'))
  state.paused = false
  bar.sync()
  assert.equal(view.form.hidden, true)
  state.paused = true
  for (const reason of ['guest', 'busy']) {
    state.blocked = reason
    bar.sync()
    assert.equal(view.form.hidden, true, reason)
    assert.equal(bar.open(), false)
  }
  state.blocked = undefined
  state.docked = true
  bar.sync()
  assert.equal(view.form.hidden, true)
  state.story = ''
  state.docked = false
  bar.sync()
  assert.equal(view.form.hidden, true)
})

test('T or the dock tab pauses a playing story, moves the chat dock aside and takes the cursor', () => {
  const { bar, view, state, log } = room()
  state.paused = false
  state.docked = true
  bar.sync()
  // The tab is offered while the story plays, before any pause.
  assert.equal(view.tab.hidden, false)
  assert.equal(bar.possible, true)
  view.tab.click()
  assert.deepEqual(log, ['pause', 'undock'])
  assert.equal(view.form.hidden, false)
  assert.equal(doc.activeElement, view.input)
})

test('a remark is answered out loud and the story goes on when she has said it all', async () => {
  const { bar, view, state, log, calls, release, send } = room()
  bar.sync()
  await send('  這個人好可疑  ')
  assert.equal(bar.phase, 'thinking')
  assert.deepEqual(log, ['said:這個人好可疑'])
  assert.equal(view.input.value, '')
  assert.equal(view.send.disabled, true)
  assert.match(view.hint.children[0].textContent, /克勞德在想怎麼回你/)
  assert.equal(calls[0].url, '/api/stories/book/interject')
  assert.equal(calls[0].body.index, 4)
  assert.equal(calls[0].body.text, '這個人好可疑')
  await release()
  assert.equal(bar.phase, 'speaking')
  assert.equal(log.at(-1), 'speak:嗯')
  assert.equal(view.hint.textContent, '說完接著講故事')
  bar.talkDone(true)
  assert.deepEqual(log.slice(-2), ['restore', 'resume'])
  assert.equal(bar.phase, 'idle')
  assert.equal(state.paused, false)
  assert.equal(view.form.hidden, true)
})

test('she waits instead of going on while the listener is typing more, or when she was cut short', async () => {
  const typing = room()
  typing.bar.sync()
  await typing.send('等一下')
  await typing.release()
  typing.view.input.focus()
  assert.equal(typing.view.hint.textContent, '克勞德說完會等你')
  typing.bar.talkDone(true)
  assert.equal(typing.log.at(-1), 'restore')
  assert.equal(typing.state.paused, true)
  assert.equal(typing.view.form.hidden, false)

  const stopped = room()
  stopped.bar.sync()
  await stopped.send('嗯')
  await stopped.release()
  stopped.bar.talkDone(false)
  assert.equal(stopped.log.at(-1), 'restore')
  assert.equal(stopped.state.paused, true)
})

test('going back to the story before she answers withdraws the remark', async () => {
  const { bar, state, log, calls, release, send } = room()
  bar.sync()
  await send('算了')
  state.paused = false
  bar.sync()
  assert.equal(bar.phase, 'idle')
  assert.equal(log.at(-1), 'restore')
  assert.equal(calls.at(-1).method, 'DELETE')
  assert.equal(calls.at(-1).body.id, calls[0].body.id)
  await release()
  assert.ok(!log.some(entry => entry.startsWith('speak') || entry.startsWith('error')))
})

test('a refused remark returns to the input with the reason shown', async () => {
  const { bar, view, log, release, send } = room('客人還沒坐下來，等她進來再說。')
  bar.sync()
  await send('聽得到嗎')
  await release()
  assert.equal(log.at(-1), 'error:客人還沒坐下來，等她進來再說。')
  assert.equal(view.input.value, '聽得到嗎')
  assert.equal(bar.phase, 'idle')
  assert.equal(view.send.disabled, false)
})

const line = (speaker, zh) => ({ key: `k-${zh}`, ja: 'うん', zh, emotion: 'smile', speaker })

test('with a guest listening the remark is for both, and the story waits for whoever may add a line', async () => {
  const { bar, view, state, log, calls, release, send, next } = room(
    { lines: [line('claude', '嗯')], live: true, more: 'x' },
    [{ lines: [line('gpt', '我也這麼想')], more: 'x' }, { lines: [], more: '' }])
  state.guest = { id: 'gpt', name: 'GPT' }
  bar.sync()
  assert.match(view.input.placeholder, /跟克勞德和GPT說/)
  await send('這個人好可疑')
  assert.match(view.hint.children[0].textContent, /克勞德和GPT在想怎麼回你/)
  await release()
  assert.equal(log.at(-1), 'speak:嗯')
  assert.equal(calls.at(-1).url, '/api/stories/book/interject/more')
  // The host has said her answer while the guest's line is still being written.
  bar.talkDone(true)
  assert.equal(bar.phase, 'waiting')
  assert.match(view.hint.children[0].textContent, /GPT好像還有話想說/)
  assert.equal(state.paused, true)
  await next()
  assert.equal(log.at(-1), 'speak:我也這麼想')
  assert.equal(bar.phase, 'speaking')
  // The host lets her last word pass before the guest has finished speaking.
  await next()
  bar.talkDone(true)
  assert.deepEqual(log.slice(-2), ['restore', 'resume'])
  assert.equal(bar.phase, 'idle')
  assert.ok(!calls.some(call => call.method === 'DELETE'))
})

test('nobody adding anything sends the story on, and going back to it stops the waiting', async () => {
  const quiet = room({ lines: [line('claude', '嗯')], live: true, more: 'x' }, [{ lines: [], more: '' }])
  quiet.state.guest = { id: 'gpt', name: 'GPT' }
  quiet.bar.sync()
  await quiet.send('嗯')
  await quiet.release()
  quiet.bar.talkDone(true)
  assert.equal(quiet.bar.phase, 'waiting')
  await quiet.next()
  assert.deepEqual(quiet.log.slice(-2), ['restore', 'resume'])
  assert.equal(quiet.bar.phase, 'idle')

  const left = room({ lines: [line('claude', '嗯')], live: true, more: 'x' }, [{ lines: [line('gpt', '等等')], more: '' }])
  left.state.guest = { id: 'gpt', name: 'GPT' }
  left.bar.sync()
  await left.send('嗯')
  await left.release()
  left.bar.talkDone(true)
  left.state.paused = false
  left.bar.sync()
  assert.equal(left.bar.phase, 'idle')
  assert.equal(left.calls.at(-1).method, 'DELETE')
  await left.next()
  assert.ok(!left.log.includes('speak:等等'))

  // Stopping her mid-answer stops the rest too.
  const cut = room({ lines: [line('claude', '嗯')], live: true, more: 'x' }, [{ lines: [line('gpt', '等等')], more: '' }])
  cut.state.guest = { id: 'gpt', name: 'GPT' }
  cut.bar.sync()
  await cut.send('嗯')
  await cut.release()
  cut.bar.talkDone(false)
  assert.equal(cut.calls.at(-1).method, 'DELETE')
  assert.equal(cut.state.paused, true)
})
