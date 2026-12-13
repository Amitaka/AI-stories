import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const compile = async name => ts.transpileModule(await readFile(new URL(`../src/${name}.ts`, import.meta.url), 'utf8'),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText
const apiCode = await compile('discuss')
const chatCode = await compile('chat')
const imageCode = await compile('chat-image')
const chatImages = {}
vm.runInNewContext(imageCode, { exports: chatImages, document: { createElement: () => new Element() } })

function api(fetch) {
  const exports = {}
  vm.runInNewContext(apiCode, { exports, fetch })
  return exports
}

test('discussion API opens book by id and reports unavailable or busy requests', async () => {
  const calls = []
  const client = api(async (url, init) => {
    calls.push({ url, init })
    return { ok: true, json: async () => ({ ok: true }) }
  })
  await client.openDiscussion('book-a')
  assert.equal(calls[0].url, '/api/discuss/open')
  assert.deepEqual(JSON.parse(calls[0].init.body), { story_id: 'book-a' })
  const busy = api(async () => ({ ok: true, json: async () => ({ ok: false, reason: 'busy' }) }))
  await assert.rejects(busy.openDiscussion('book-b'), /等一下就好/)
  const missing = api(async () => ({ ok: false, json: async () => ({ detail: 'no book' }) }))
  await assert.rejects(missing.openDiscussion('missing'), /沒辦法開始聊/)
})

test('notes CRUD sends book-local edits and clear, without altering reading records', async () => {
  const calls = []
  const client = api(async (url, init) => {
    calls.push({ url, init })
    return { ok: true, json: async () => ({ text: '筆記' }) }
  })
  assert.equal((await client.bookNotes('中文書')).text, '筆記')
  await client.bookNotes('中文書', 'PUT', '新的筆記')
  await client.bookNotes('中文書', 'DELETE')
  assert.ok(calls.every(c => c.url === `/api/stories/${encodeURIComponent('中文書')}/discuss/notes`))
  assert.equal(JSON.parse(calls[1].init.body).text, '新的筆記')
  assert.equal(calls[2].init.method, 'DELETE')
  assert.equal(calls[2].init.body, undefined)
})

test('turning back to an episode posts the book and episode, null for the newest parts', async () => {
  const calls = []
  const range = { story_id: 'book-a', limited: true, focus: 2, episodes: [] }
  const client = api(async (url, init) => {
    calls.push({ url, body: JSON.parse(init.body) })
    return { ok: true, json: async () => ({ ok: true, range }) }
  })
  assert.deepEqual(await client.focusDiscussion('book-a', 2), range)
  await client.focusDiscussion('book-a', null)
  await client.focusDiscussion('book-a', null, 'overview')
  assert.deepEqual(calls, [{ url: '/api/discuss/focus', body: { story_id: 'book-a', episode: 2 } },
    { url: '/api/discuss/focus', body: { story_id: 'book-a', episode: null } },
    { url: '/api/discuss/focus', body: { story_id: 'book-a', episode: null, scope: 'overview' } }])
  const busy = api(async () => ({ ok: true, json: async () => ({ ok: false, reason: 'busy' }) }))
  await assert.rejects(busy.focusDiscussion('book-a', 1), /等一下就好/)
})

class Element {
  hidden = false
  children = []
  dataset = {}
  style = {}
  attributes = {}
  value = ''
  textContent = ''
  classes = new Set()
  classList = { add: c => this.classes.add(c), remove: c => this.classes.delete(c),
    toggle: (c, on) => on ? this.classes.add(c) : this.classes.delete(c) }
  queried = new Map()
  append(...items) { this.children.push(...items) }
  before(item) { this.children.push(item) }
  after(item) { this.children.push(item) }
  addEventListener() {}
  focus() {}
  setAttribute(k, v) { this.attributes[k] = v }
  removeAttribute(k) { delete this.attributes[k] }
  toggleAttribute(k, v) { this.attributes[k] = v }
  replaceChildren(...items) { this.children = items }
  querySelector(key) { if (!this.queried.has(key)) this.queried.set(key, new Element()); return this.queried.get(key) }
  querySelectorAll() { return [] }
  set innerHTML(_value) { this.children = [] }
}

function panel(respond = () => ({ ok: true })) {
  const elements = new Map(), exports = {}, voiced = [], heard = [], requests = []
  let deliver
  const client = api(() => {})
  const sandbox = {
    exports, require: name => ({
      './character': { character: { name: '小日' }, characterPrefix: '/c/test' }, './discuss': client,
      './wishlist': { loadWishes() {}, wishButton() { return new Element() } }, './chat-image': chatImages,
      './mic': { attachMic() {}, cancelMic() {} },
    })[name],
    document: { querySelector: key => {
      if (['#chat-finish', '#chat-publish', '#chat-sub'].includes(key)) return null
      if (!elements.has(key)) elements.set(key, new Element())
      return elements.get(key)
    }, createElement: () => new Element() },
    localStorage: { getItem() { return null }, setItem() {} },
    fetch: async (url, init) => {
      if (init) {
        const request = { url, ...init, body: typeof init.body === 'string' ? JSON.parse(init.body) : init.body }
        requests.push(request)
        return { json: async () => respond(request) }
      }
      return new Promise(resolve => deliver = data => resolve({ json: async () => data }))
    }, setTimeout, URL, AbortController,
  }
  vm.runInNewContext(chatCode, sandbox)
  const chat = new exports.ChatPanel({ changed() {}, voiced: lines => voiced.push(lines), spoke() {}, userSaid: (...args) => heard.push(args), replay() {}, storyChanged() {}, play() {}, rules: () => ({ allowed: ['story', 'talk', 'discuss', 'trpg'], readOnly: [] }), cleared() {} })
  const poll = async (events, title = '書名', busy = false, vision) => {
    deliver({ snapshot: false, events, cursor: 1, busy: { discuss: busy }, titles: { discuss: title }, ready: true, routing: { vision } })
    await new Promise(resolve => setImmediate(resolve))
  }
  const chooseFile = file => {
    const picker = elements.get('#talk-image-file')
    picker.files = [file]
    picker.onchange()
  }
  return { chat, elements, voiced, heard, requests, poll, chooseFile }
}

test('scope remains available on short books and overview hides the episode picker', async () => {
  const app = panel()
  await app.poll([])
  app.chat.show('discuss')
  const dock = app.elements.get('#talk-dock')
  const scope = dock.querySelector('.discuss-scope')
  const episodes = dock.querySelector('.discuss-range:not(.discuss-scope)')
  app.chat.range = { story_id: 'a', scope: 'full', limited: false, episodes: [{ episode: 1 }, { episode: 2 }] }
  app.chat.renderRange()
  assert.equal(scope.hidden, false)
  assert.equal(episodes.hidden, true)
  app.chat.range.limited = true
  app.chat.range.scope = 'episode'
  app.chat.renderRange()
  assert.equal(episodes.hidden, false)
  app.chat.range.scope = 'overview'
  app.chat.renderRange()
  assert.equal(episodes.hidden, true)
  assert.equal(scope.value, 'overview')
})

test('retry sends only the failed message and its original image on explicit click', async () => {
  const app = panel()
  await app.poll([{ mode: 'discuss', type: 'user', text: '原問題', image: 'photo-1', restored: true },
    { mode: 'discuss', type: 'error', text: '失敗', restored: true }])
  app.chat.show('discuss')
  const error = app.chat.logs.discuss.children.at(-1)
  const retry = error.children.find(c => c.className === 'choices').children[0]
  assert.equal(retry.textContent, '重試')
  assert.equal(app.requests.length, 0)
  app.chat.dockInput.value = '保留草稿'
  retry.onclick()
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(app.requests.at(-1).body, { mode: 'discuss', text: '原問題', image: 'photo-1' })
  assert.equal(app.chat.dockInput.value, '保留草稿')
})

test('loaded book history stays silent and fresh discussion reply speaks once', async () => {
  const app = panel()
  const lines = [{ ja: '一緒に考えよう。', zh: '一起想想吧。', emotion: 'think', key: 'voice' }]
  await app.poll([{ mode: 'discuss', type: 'reset' }, { mode: 'discuss', type: 'hinata', text: '舊開場', lines, restored: true }])
  assert.equal(app.voiced.length, 0)
  app.chat.show('discuss')
  assert.equal(app.elements.get('#chat-title').textContent, '對話紀錄 · 《書名》')
  const dock = app.elements.get('#talk-dock')
  assert.equal(dock.querySelector('.dock-modes [data-mode="discuss"]').hidden, false)
  await app.poll([{ mode: 'discuss', type: 'hinata', text: '新回覆', lines }])
  assert.equal(app.voiced.length, 1)
  await app.chat.reset('discuss')
  assert.equal(app.requests.at(-1).url, '/api/chat/reset')
  assert.equal(app.requests.at(-1).body.mode, 'discuss')
  assert.equal(app.elements.get('#chat-reset').textContent, '重新聊一次')
})

test('preparation status is visible and deleting active book hides the discussion tab', async () => {
  const app = panel()
  await app.poll([{ mode: 'discuss', type: 'status', text: '小日在翻書回想…（還剩 1 段）' }], '書名', true)
  app.chat.show('discuss')
  assert.equal(app.elements.get('#chat-status').querySelector('.label').textContent, '小日在翻書回想…（還剩 1 段）')
  await app.poll([{ mode: 'discuss', type: 'reset' }], null)
  assert.equal(app.chat.mode, 'talk')
  assert.equal(app.elements.get('#talk-dock').querySelector('.dock-modes [data-mode="discuss"]').hidden, true)
})

const imageFile = () => new File(['raw bytes'], 'picture.png', { type: 'image/png' })
const settled = () => new Promise(resolve => setImmediate(resolve))

test('sending waits for upload, keeps the draft on rejection, and accepts an image without text', async () => {
  let finishUpload
  let accepted = false
  const app = panel(({ url }) => url.includes('/image') ? new Promise(resolve => { finishUpload = resolve })
    : accepted ? { ok: true } : { ok: false, reason: 'busy' })
  app.chat.show('discuss')
  await app.poll([], '書名', false, { discuss: true })
  const input = app.elements.get('#talk-input')
  const chip = app.elements.get('#talk-attachment')
  const send = app.elements.get('#talk-send')
  const file = imageFile()
  input.value = '  想聊這張圖  '
  app.chooseFile(file)
  assert.equal(chip.hidden, false)
  assert.equal(send.disabled, true)
  await app.chat.send(input.value)
  assert.equal(app.requests.length, 1)
  const upload = app.requests[0]
  assert.equal(upload.url, '/api/chat/image?mode=discuss')
  assert.equal(upload.method, 'POST')
  assert.equal(upload.headers['Content-Type'], 'image/png')
  assert.equal(upload.body, file)
  finishUpload({ ok: true, image: 'photo-1' })
  await settled()
  assert.equal(send.disabled, false)
  await app.chat.send(input.value)
  assert.deepEqual(app.requests.at(-1).body, { mode: 'discuss', text: '想聊這張圖', image: 'photo-1' })
  assert.equal(input.value, '  想聊這張圖  ')
  assert.equal(chip.hidden, false)
  input.value = ''
  accepted = true
  await app.chat.send(input.value)
  assert.deepEqual(app.requests.at(-1).body, { mode: 'discuss', text: '', image: 'photo-1' })
  assert.equal(chip.hidden, true)
})

test('replacing, switching tabs, resetting and losing vision discard pending images', async () => {
  const uploads = []
  const app = panel(({ url }) => url.includes('/image') ? new Promise(resolve => uploads.push(resolve)) : { ok: true })
  const vision = { talk: true, discuss: true }
  await app.poll([], '書名', false, vision)
  app.chat.show('talk')
  const chip = app.elements.get('#talk-attachment')
  const attach = app.elements.get('#talk-attach')
  assert.equal(attach.hidden, false)
  app.chooseFile(imageFile())
  await settled()
  app.chooseFile(imageFile())
  await settled()
  assert.equal(app.requests[0].signal.aborted, true)
  uploads[0]({ ok: false, message: '舊上傳失敗' })
  await settled()
  assert.equal(chip.hidden, false)
  assert.equal(app.elements.get('#talk-send').disabled, true)
  app.chat.setMode('discuss')
  assert.equal(chip.hidden, true)
  assert.equal(app.requests[1].signal.aborted, true)
  uploads[1]({ ok: true, image: 'discarded' })
  await settled()
  assert.equal(chip.hidden, true)
  app.chooseFile(imageFile())
  await settled()
  await app.poll([{ mode: 'discuss', type: 'reset' }], '書名', false, vision)
  assert.equal(chip.hidden, true)
  assert.equal(app.requests[2].signal.aborted, true)
  uploads[2]({ ok: true, image: 'discarded' })
  app.chooseFile(imageFile())
  await settled()
  await app.poll([], '書名', false, { talk: true, discuss: false })
  assert.equal(chip.hidden, true)
  assert.equal(attach.hidden, true)
  assert.equal(app.requests[3].signal.aborted, true)
  uploads[3]({ ok: true, image: 'discarded' })
  app.chooseFile(imageFile())
  await settled()
  assert.equal(app.requests.length, 4)
})

test('upload rejection and network failure clear the chip and show an inline notice', async () => {
  let offline = false
  const app = panel(() => {
    if (offline) throw new Error('network disconnected')
    return { ok: false, reason: 'too-large', message: '圖片超過大小限制。' }
  })
  app.chat.show('talk')
  await app.poll([], '書名', false, { talk: true })
  const chip = app.elements.get('#talk-attachment')
  const reply = app.elements.get('#talk-dock').querySelector('.dock-reply')
  app.chooseFile(imageFile())
  await settled()
  assert.equal(chip.hidden, true)
  assert.equal(reply.textContent, '圖片超過大小限制。')
  offline = true
  app.chooseFile(imageFile())
  await settled()
  assert.equal(chip.hidden, true)
  assert.equal(reply.textContent, '連不上故事伺服器。')
})

test('image-only user events reach the chat log and transcript, and live events reach the subtitle hook', async () => {
  const app = panel()
  app.chat.show('talk')
  await app.poll([
    { mode: 'talk', type: 'user', image: 'past', restored: true },
    { mode: 'talk', type: 'user', image: 'live' },
  ])
  const url = '/c/test/api/chat/image?mode=talk&id=live'
  assert.deepEqual(app.heard, [['', 'talk', url]])
  assert.deepEqual(Array.from(app.chat.transcript(), entry => entry.imageUrl), ['/c/test/api/chat/image?mode=talk&id=past', url])
  const log = app.elements.get('#panel-chat').querySelector('.chat-log[data-mode="talk"]')
  const thumbnail = log.children[1].children[0].children[0]
  assert.equal(thumbnail.children[0].loading, 'lazy')
  assert.equal(thumbnail.children[0].src, url)
  thumbnail.children[0].onerror()
  assert.equal(thumbnail.hidden, true)
})
