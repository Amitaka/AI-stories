import { jsonBody, request } from './api'
/** 想聽的書: books put aside from her recommendations, kept on the server in her own library. */
export interface Wish {
  id: string
  title: string
  meta: string
  hook: string
  /** The work on なろう or カクヨム; empty for an idea of her own. */
  url: string
  added: string
}

type Candidate = Pick<Wish, 'title'> & Partial<Pick<Wish, 'meta' | 'hook' | 'url'>>

let items: Wish[] = []
const listeners = new Set<() => void>()

export function wishes() {
  return items
}

/** Called whenever the list changes. */
export function onWishes(fn: () => void) {
  listeners.add(fn)
}

function update(next: unknown) {
  if (!Array.isArray(next))
    return
  items = next as Wish[]
  paintWishButtons()
  for (const fn of listeners) fn()
}

async function call(url: string, body?: object) {
  return request<{ items?: Wish[], text?: string }>(url, body ? jsonBody(body) : undefined, '沒有存成功')
}

export async function loadWishes() {
  try { update((await call('/api/wishlist')).items) }
  catch { /* The shelf says when the server is away. */ }
}

const bare = (s: string) => s.replace(/\s+/g, '')

/** The saved entry for a candidate: the same work, or the same title when it has no address. */
export function wished(book: Candidate) {
  return items.find(w => (book.url && w.url ? w.url === book.url : bare(w.title) === bare(book.title)))
}

export async function toggleWish(book: Candidate) {
  const saved = wished(book)
  update((saved ? await call('/api/wishlist/remove', { id: saved.id }) : await call('/api/wishlist', book)).items)
}

export async function removeWish(id: string) {
  update((await call('/api/wishlist/remove', { id })).items)
}

/** What to say in 點故事 to hear a put-aside book now. */
export async function wishRequest(id: string) {
  return (await call('/api/wishlist/listen', { id })).text ?? ''
}

const BOOKMARK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3.5h10a1 1 0 0 1 1 1V20l-6-3.6L6 20V4.5a1 1 0 0 1 1-1z"/></svg>'

/** The 先記下 button of a candidate card. */
export function wishButton(book: Candidate) {
  const b = document.createElement('button')
  b.type = 'button'
  b.className = 'wish-btn'
  b.innerHTML = BOOKMARK
  b.dataset.title = book.title
  b.dataset.url = book.url ?? ''
  b.onclick = async (e) => {
    e.stopPropagation()
    b.disabled = true
    try { await toggleWish(book) }
    catch (err) { b.title = String((err as Error).message) }
    b.disabled = false
  }
  paint(b)
  return b
}

function paint(b: HTMLButtonElement) {
  const on = !!wished({ title: b.dataset.title ?? '', url: b.dataset.url })
  b.classList.toggle('on', on)
  b.setAttribute('aria-pressed', String(on))
  b.title = on ? '已經記下了，再按一次取消' : '先記下，之後再聽'
  b.setAttribute('aria-label', b.title)
}

function paintWishButtons() {
  for (const b of document.querySelectorAll<HTMLButtonElement>('.wish-btn')) paint(b)
}
