/**
 * 共用書單: every なろう／カクヨム work on any character's shelf or 想聽的書 list, one row a work,
 * so the same book can be asked of whoever's room this is. The list belongs to no one: nothing is
 * rated or deleted here, and none of it reaches a character's prompt.
 */
import { character } from './character'
import { $, textButton } from './dom'

interface Holder {
  id: string
  name: string
  /** Her folder of this book. */
  story: string
  /** The last episode of the original her telling reaches; 0 when it is not written down. */
  covered: number
  heard: 'new' | 'started' | 'finished'
  stars: number
}

export interface SharedBook {
  key: string
  site: 'syosetu' | 'kakuyomu'
  site_name: string
  url: string
  title: string
  title_ja: string
  author: string
  category: string
  summary: string
  /** Episodes of the original, where a shelf knows; 0 otherwise. */
  total: number
  /** 來源・狀態・話數 as she wrote it when the book was put aside; only for a book nobody has told. */
  meta?: string
  holders: Holder[]
  wishers: { id: string, name: string }[]
  /** What asking for the row says in the story chat. */
  request: string
}

export interface BooklistDeps {
  /** She is writing a book now. */
  busy: () => boolean
  play: (story: string) => void
  /** Says it to her in the story chat. */
  ask: (text: string) => void
}

type Filter = 'all' | 'missing'
const FILTERS: [Filter, () => string][] = [['all', () => '全部'], ['missing', () => `${character.name}還沒講過的`]]

let books: SharedBook[] = []
let me = ''
let filter: Filter = 'all'
let loaded = false
/** The row being asked 要請她講這本嗎, kept while the list is drawn again. */
let asking = ''

const HEARD = { new: '還沒聽', started: '聽到一半', finished: '聽完了' }

function el(tag: string, name: string, text = '') {
  const node = document.createElement(tag)
  node.className = name
  node.textContent = text
  return node
}

/** 「Claude：到第 12 話・聽完了・★4」 */
function holderLine(h: Holder) {
  const parts = [h.covered ? `到第 ${h.covered} 話` : '', HEARD[h.heard], h.stars ? `★ ${h.stars}` : '']
  return `${h.name}：${parts.filter(Boolean).join('・')}`
}

function row(book: SharedBook, deps: BooklistDeps) {
  const li = el('li', 'shared-book')
  const mine = book.holders.find(h => h.id === me)
  const head = el('div', 'head')
  head.append(el('span', `badge ${book.site}`, book.site_name), el('strong', 't', book.title || book.title_ja))
  li.append(head)

  // A book only put aside has no original title or author written down: the link stands alone.
  const origin = el('div', book.title_ja || book.author ? 'tj' : 'tj bare', [book.title_ja, book.author].filter(Boolean).join('　'))
  const link = el('a', 'text-btn source-link', '原文') as HTMLAnchorElement
  link.title = '在新分頁打開原文'
  link.href = book.url
  link.target = '_blank'
  link.rel = 'noopener noreferrer'
  origin.append(link)
  li.append(origin)

  const facts = [book.category, book.total ? `原作 ${book.total} 話` : book.meta ?? ''].filter(Boolean)
  if (facts.length)
    li.append(el('div', 'meta', facts.join('・')))
  if (book.summary)
    li.append(el('p', 'sum', book.summary))

  const who = el('ul', 'who')
  for (const h of book.holders)
    who.append(el('li', h.id === me ? 'has me' : 'has', holderLine(h)))
  if (book.wishers.length)
    who.append(el('li', 'wish', `記在想聽的書：${book.wishers.map(w => w.name).join('、')}`))
  if (!book.holders.length)
    who.append(el('li', 'none', '還沒有人講過'))
  li.append(who)

  const actions = el('div', 'actions')
  if (mine) {
    textButton(actions, mine.heard === 'started' ? '繼續聽' : mine.heard === 'finished' ? '再聽一次' : '開始聽', true,
      () => deps.play(mine.story)).title = `${character.name}的書架上已經有這本`
  }
  else {
    const busy = deps.busy()
    textButton(actions, `請${character.name}講這本`, true, () => {
      asking = book.key
      renderBooklist(deps)
    }, busy).title = busy ? `${character.name}正在寫稿，等寫完再點` : '到點故事請她寫這本'
  }
  li.append(actions)
  // Asked once more in the card itself: a yes sends the request and she starts writing.
  if (!mine && asking === book.key && !deps.busy()) {
    actions.hidden = true
    const confirm = el('div', 'confirm-ask')
    confirm.append(el('p', '', `要請${character.name}講《${book.title || book.title_ja}》嗎？按下去她就開始讀原文、寫稿。`))
    const buttons = el('div', 'row')
    textButton(buttons, '好，請她講', true, () => {
      asking = ''
      deps.ask(book.request)
    })
    textButton(buttons, '先不要', false, () => {
      asking = ''
      renderBooklist(deps)
    }).dataset.free = ''
    confirm.append(buttons)
    li.append(confirm)
  }
  return li
}

/** Draw the list again from what was last read: the filter changed, or she started or stopped writing. */
export function renderBooklist(deps: BooklistDeps) {
  $('.shared-intro').textContent
    = `五個房間的書架和想聽的書裡，來自なろう與カクヨム的作品都列在這裡。點「請${character.name}講這本」就能請這個房間的主人也講一次。`
  const bar = $('#shared-filter')
  bar.classList.add('on')
  bar.replaceChildren()
  for (const [value, label] of FILTERS) {
    const b = textButton(bar, label(), false, () => {
      filter = value
      renderBooklist(deps)
    })
    b.className = ''
    b.type = 'button'
    // Looking through the list leaves the room as it is.
    b.dataset.free = ''
    b.setAttribute('aria-pressed', String(filter === value))
  }
  const shown = books.filter(b => filter === 'all' || !b.holders.some(h => h.id === me))
  const note = $('#shared-note')
  note.hidden = shown.length > 0
  note.textContent = !loaded ? '讀取中…'
    : !books.length ? '還沒有從なろう或カクヨム來的書。'
        : `這裡的書${character.name}都講過了。`
  $('#shared-list').replaceChildren(...shown.map(b => row(b, deps)))
}

export async function loadBooklist(deps: BooklistDeps) {
  renderBooklist(deps)
  try {
    const res = await fetch('/api/booklist')
    if (!res.ok)
      throw new Error(String(res.status))
    const data = await res.json() as { me: string, items: SharedBook[] }
    books = data.items
    me = data.me
    loaded = true
    renderBooklist(deps)
  }
  catch {
    if (!loaded) {
      $('#shared-note').hidden = false
      $('#shared-note').textContent = '連不上故事伺服器。'
    }
  }
}
