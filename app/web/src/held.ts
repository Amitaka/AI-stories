/**
 * 誰講過: on a candidate card, who has told this work already or put it aside, read from the
 * 共用書單. Only the listener sees it; she is not told, and the book is offered all the same.
 */
import { jsonBody, request } from './api'

interface Holder {
  id: string
  name: string
  covered: number
  heard: 'new' | 'started' | 'finished'
  stars: number
}

interface Held {
  holders: Holder[]
  wishers: { id: string, name: string }[]
}

/** How long an answer stands before the shelves are read again. */
const FRESH = 60_000
const HEARD = { new: '你還沒聽', started: '你聽到一半', finished: '你聽完了' }

let me = ''
const known = new Map<string, { at: number, held: Held | null }>()
const waiting = new Map<string, HTMLElement[]>()
let asked = false

/** 「Grok 講過・到第 12 話・你聽到一半・★ 4」 */
function holderLine(h: Holder) {
  return [`${h.name} 講過`, h.covered ? `到第 ${h.covered} 話` : '', HEARD[h.heard], h.stars ? `★ ${h.stars}` : '']
    .filter(Boolean).join('・')
}

function paint(box: HTMLElement, held: Held | null) {
  // Her own 想聽的書 is the bookmark in the card's corner already.
  const wishers = (held?.wishers ?? []).filter(w => w.id !== me)
  const lines = (held?.holders ?? []).map(holderLine)
  if (wishers.length)
    lines.push(`記在${wishers.map(w => w.name).join('、')}的想聽的書`)
  box.replaceChildren(...lines.map((text) => {
    const tag = document.createElement('i')
    tag.textContent = text
    return tag
  }))
  box.hidden = !lines.length
}

async function ask() {
  asked = false
  const urls = [...waiting.keys()]
  const boxes = new Map(waiting)
  waiting.clear()
  let held: Record<string, Held> = {}
  try {
    const data = await request<{ me: string, held: Record<string, Held> }>('/api/booklist/held', jsonBody({ urls }), '')
    me = data.me
    held = data.held
  }
  catch {
    return // The card stays as she wrote it.
  }
  for (const url of urls) {
    known.set(url, { at: Date.now(), held: held[url] ?? null })
    for (const box of boxes.get(url) ?? [])
      paint(box, held[url] ?? null)
  }
}

/** The line under a candidate's words; empty and hidden until somebody turns out to have the work. */
export function heldNote(url: string) {
  const box = document.createElement('span')
  box.className = 'held'
  box.hidden = true
  const seen = known.get(url)
  if (seen)
    paint(box, seen.held)
  if (!seen || Date.now() - seen.at > FRESH) {
    waiting.set(url, [...(waiting.get(url) ?? []), box])
    // One request for every card drawn in the same pass.
    if (!asked) {
      asked = true
      queueMicrotask(() => void ask())
    }
  }
  return box
}
