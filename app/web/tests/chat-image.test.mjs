import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import ts from 'typescript'

const source = await readFile(new URL('../src/chat-image.ts', import.meta.url), 'utf8')
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText
const { canAttachImage, chatSendBody, chatImageUrl, pastedChatImage } = await import(
  `data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`)

test('attach is visible only for the current chat mode with vision enabled', () => {
  assert.equal(canAttachImage('talk', {}), false)
  assert.equal(canAttachImage('talk', { talk: false, discuss: true }), false)
  assert.equal(canAttachImage('talk', { talk: true, discuss: false }), true)
  assert.equal(canAttachImage('discuss', { talk: true, discuss: false }), false)
  assert.equal(canAttachImage('discuss', { talk: false, discuss: true }), true)
  assert.equal(canAttachImage('story', { story: true }), false)
  assert.equal(canAttachImage('trpg', { trpg: true }), false)
})

test('chat body carries one image id for talk or discuss and keeps existing text-only fields', () => {
  assert.deepEqual(chatSendBody('talk', '', 30, 'image-a'), { mode: 'talk', text: '', image: 'image-a' })
  assert.deepEqual(chatSendBody('discuss', '這一幕', 30, 'image-b'), { mode: 'discuss', text: '這一幕', image: 'image-b' })
  assert.deepEqual(chatSendBody('talk', '早安', 30), { mode: 'talk', text: '早安' })
  assert.deepEqual(chatSendBody('discuss', '這一幕', 30), { mode: 'discuss', text: '這一幕' })
  assert.deepEqual(chatSendBody('story', '想聽故事', 30, 'image-a'), { mode: 'story', text: '想聽故事', length: 30 })
  assert.deepEqual(chatSendBody('story', '想聽後續', 30, undefined, true), { mode: 'story', text: '想聽後續', length: 30, fresh: true })
  assert.deepEqual(chatSendBody('talk', '早安', 30, undefined, true), { mode: 'talk', text: '早安' })
  assert.deepEqual(chatSendBody('trpg', '擲骰', 30, 'image-a'), { mode: 'trpg', text: '擲骰' })
})

test('image URL uses the chat route and escapes the event id', () => {
  assert.equal(chatImageUrl('talk'), '/api/chat/image?mode=talk')
  assert.equal(chatImageUrl('discuss', '圖 /?&#'), '/api/chat/image?mode=discuss&id=%E5%9C%96%20%2F%3F%26%23')
})

test('paste takes the first supported clipboard file and leaves text-only paste alone', () => {
  const text = { kind: 'string', type: 'text/plain', getAsFile: assert.fail }
  const file = value => ({ kind: 'file', getAsFile: () => value })
  const png = { type: 'image/png' }
  const jpeg = { type: 'image/jpeg' }
  assert.equal(pastedChatImage([text, file(null), file({ type: 'image/svg+xml' }), file(png), file(jpeg)]), png)
  assert.equal(pastedChatImage([text]), undefined)
})
