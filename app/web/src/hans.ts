// Simplified Chinese display. Everything the app stores and sends stays Traditional; when the
// listener picks 简体, text is converted only on its way onto the screen. Japanese lines,
// Japanese titles and editable fields are left untouched.
//
// OpenCC converts character by character (Taiwan variants included). Its Taiwan-phrase table is
// not used: it is tuned for tech text and garbles prose (文字→文本, 電影片段→电视频段). The few
// words in hans-words.json are swapped after conversion instead; each one is safe inside any
// longer word. tools/story_video/make.mjs converts cover text with the same table.

import WORDS_JSON from './hans-words.json'

export type Script = 'hant' | 'hans'

const WORDS: Record<string, string> = WORDS_JSON
const WORD_RE = new RegExp(Object.keys(WORDS).sort((a, b) => b.length - a.length).join('|'), 'g')

const KEY = 'ui-script'
/** Japanese and labels kept as written; their attributes stay too. */
const KEEP = '.ja, #ja, .tj, [lang="ja"], [data-keep-script]'
/** Text inside these is never shown as converted (editable values, code); hints on fields are. */
const SKIP = `${KEEP}, input, textarea, script, style`
const ATTRS = ['title', 'placeholder', 'aria-label', 'alt']

let convert: ((s: string) => string) | undefined
let observer: MutationObserver | undefined
const cache = new Map<string, string>()
/** What each converted text node / attribute said before, so switching back restores it. */
const texts = new WeakMap<Text, { orig: string, conv: string }>()
const attrs = new WeakMap<Element, Record<string, { orig: string, conv: string }>>()

export function savedScript(): Script {
  try {
    return localStorage.getItem(KEY) === 'hans' ? 'hans' : 'hant'
  }
  catch {
    return 'hant'
  }
}

export function currentScript(): Script {
  return observer ? 'hans' : 'hant'
}

/** Text as it should appear on screen in the current script. */
export function zh(text: string): string {
  if (!observer || !convert || !text) return text
  let out = cache.get(text)
  if (out === undefined) {
    out = convert(text)
    if (cache.size > 4000) cache.clear()
    cache.set(text, out)
  }
  return out
}

function convertText(node: Text) {
  if (!node.parentElement || node.parentElement.closest(SKIP)) return
  const rec = texts.get(node)
  if (rec && node.data === rec.conv) return
  const orig = node.data
  const conv = zh(orig)
  if (conv === orig) {
    texts.delete(node)
    return
  }
  texts.set(node, { orig, conv })
  node.data = conv
}

function convertAttr(el: Element, name: string) {
  const value = el.getAttribute(name)
  if (!value || el.closest(KEEP)) return
  const recs = attrs.get(el) ?? {}
  if (recs[name]?.conv === value) return
  const conv = zh(value)
  if (conv === value) return
  recs[name] = { orig: value, conv }
  attrs.set(el, recs)
  el.setAttribute(name, conv)
}

function convertTree(root: Node) {
  if (root instanceof Text) return convertText(root)
  if (!(root instanceof Element)) return
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) convertText(walker.currentNode as Text)
  const sel = ATTRS.map(a => `[${a}]`).join(', ')
  for (const el of [root, ...root.querySelectorAll(sel)])
    for (const a of ATTRS) if (el.hasAttribute(a)) convertAttr(el, a)
}

function restoreTree() {
  const walker = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) {
    const node = walker.currentNode as Text
    const rec = texts.get(node)
    if (rec && node.data === rec.conv) node.data = rec.orig
    texts.delete(node)
  }
  for (const el of document.querySelectorAll(ATTRS.map(a => `[${a}]`).join(', '))) {
    const recs = attrs.get(el)
    if (!recs) continue
    for (const [name, rec] of Object.entries(recs))
      if (el.getAttribute(name) === rec.conv) el.setAttribute(name, rec.orig)
    attrs.delete(el)
  }
}

async function start() {
  if (observer) return
  if (!convert) {
    const OpenCC = await import('opencc-js/t2cn')
    const chars = OpenCC.Converter({ from: 'tw', to: 'cn' })
    convert = s => chars(s).replace(WORD_RE, w => WORDS[w])
  }
  observer = new MutationObserver(records => {
    for (const r of records) {
      if (r.type === 'childList') r.addedNodes.forEach(convertTree)
      else if (r.type === 'characterData') convertText(r.target as Text)
      else if (r.attributeName) convertAttr(r.target as Element, r.attributeName)
    }
  })
  observer.observe(document.documentElement, {
    subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS,
  })
  document.documentElement.lang = 'zh-Hans'
  convertTree(document.documentElement)
}

function stop() {
  observer?.disconnect()
  observer = undefined
  document.documentElement.lang = 'zh-Hant'
  restoreTree()
}

/** Switch the display script and remember it for every character. */
export async function setScript(script: Script) {
  try {
    localStorage.setItem(KEY, script)
  }
  catch {}
  if (script === 'hans') await start()
  else stop()
}

/** Called once at boot, after the page's own text is in place. */
export async function initScript() {
  if (savedScript() === 'hans') await start()
}
