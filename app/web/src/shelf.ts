import { failure, jsonBody } from './api'
import { openChapters } from './chapters'
import { character } from './character'
import type { ChatMode, ChatPanel } from './chat'
import { CHAT_MODES } from './chat'
import { DISCUSS_TEXT, discussionBooks } from './discuss'
import type { DiscussBook } from './discuss'
import { $, textButton } from './dom'
import { togglePanel } from './panels'
import type { Player, StoryData } from './player'
import { isNovel, resumeAt } from './player'
import type { ShelfGroup } from './settings'
import type { TrpgPanel } from './trpg'
import type { AutoTrpgPanel } from './autotrpg'
import { saveSettings, settings } from './settings'
import { loadWishes, onWishes, removeWish, wishRequest, wishes } from './wishlist'
import { loadBooklist, renderBooklist } from './booklist'
import { kindWord } from './cowrite-ui'

export interface StoryCard {
  id: string
  title: string
  title_ja?: string
  kind: 'original' | 'syosetu' | 'kakuyomu' | 'cowrite' | 'relay'
  status?: string
  /** One of BOOK_CATEGORIES, chosen when the book was written; it decides the folder on the shelf. */
  category?: string
  genres?: string[]
  summary?: string
  source?: StoryData['source']
  /** Which character mainly wrote a book that came from the writing desk. */
  written_by?: { id: string, name: string }
  est_minutes: number
  segments: number
  audio_ready: number
  progress?: StoryData['progress']
  parts?: StoryData['parts']
  batches?: number[]
  /** Times this character told the book to the end (her reading log). */
  told_times?: number
  /** The listener's own rating: stars in halves (0 = none given) and a few words. */
  review?: { stars: number, text: string } | null
  error?: string
}

/** What the shelf needs from the room it sits in. */
export interface ShelfDeps {
  chat: ChatPanel
  player: () => Player | undefined
  trpgPanel: () => TrpgPanel | undefined
  autoPanel: () => AutoTrpgPanel | undefined
  trioPanel: () => AutoTrpgPanel | undefined
  partyPanel?: () => AutoTrpgPanel | undefined
  playStory: (id: string, start?: number) => Promise<void>
  startDiscuss: (id: string) => Promise<void>
  /** Puts the open book away. */
  closeStory: () => void
  /** 放回書架: the open book goes back and she waits for the next request. */
  shelveStory: () => void
  /** A deleted book may be the one open in the player or in the chapter panel. */
  forgetStory: (id: string) => void
  /** Sit down at the writing desk: at that work, at a new one ('new'), or where it was left. */
  openDesk: (work?: string) => void
}
let deps!: ShelfDeps
export function initShelf(d: ShelfDeps) {
  deps = d
}

// ---- asking for more of a book ------------------------------------------------------------
export async function sendRequest(id: string, action: string) {
  await fetch(`/api/stories/${encodeURIComponent(id)}/request`, jsonBody({ action })).catch(() => {})
}

export type BookInfo = Pick<StoryData, 'id' | 'title' | 'kind' | 'source'> & { status?: string }

/**
 * Whether a book has more to tell: unread novel chapters, or an original she left open. A novel
 * marked complete is over even when the source lists more episodes (an afterword, a book notice).
 */
export function hasMore(story: BookInfo) {
  return isNovel(story.kind)
    ? story.status !== 'complete'
      && (story.source?.total_chapters ?? 0) > (story.source?.chapters_covered?.[1] ?? Infinity)
    : story.status === 'ongoing'
}

/** A novel can go on while chapters remain; an original can always get a sequel; finished legacy books cannot. */
export function canContinue(story: BookInfo) {
  return isNovel(story.kind) ? hasMore(story) : story.kind !== 'relay'
}

export function moreLabel(story: BookInfo) {
  return isNovel(story.kind) ? '聽後續' : `請${character.name}續寫`
}

/**
 * Ask for the next part of a book. The message names the story folder, so a fresh 點故事
 * conversation finds it from meta.json and parts/ without the old deps.chat. A conversation left on
 * another book (or on picking one) starts over first, so she does not go on with that one; one
 * that already wrote a part of this book is put away by the server (`fresh`), and can be brought back.
 */
export async function requestMore(story: BookInfo, finished: boolean) {
  await sendRequest(story.id, 'continue')
  await askAboutBook(story.id, finished
    ? `我聽完《${story.title}》(stories/${story.id}) 了，想繼續聽後續`
    : `想聽《${story.title}》(stories/${story.id}) 的後續`, true)
}

/** Say something about a book in the story chat, starting over if the chat was on another book. */
export async function askAboutBook(id: string, text: string, fresh = false) {
  const current = deps.chat.info('story')
  if (current.turns > 0 && current.book !== id)
    await deps.chat.reset('story')
  startChat('story', text, fresh)
}

/** Ask for a book that is not on the shelf yet, in a story chat of its own. */
export async function askForBook(text: string) {
  if (deps.chat.info('story').turns > 0)
    await deps.chat.reset('story')
  startChat('story', text)
}

// ---- shelf: 說故事 / 閒聊 / 跑團 ----------------------------------------------
/** 共用書單 is a tab of the shelf only; the others are also the modes she is talked to in. */
export type ShelfTab = ChatMode | 'shared' | 'cowrite'
export let shelfTab: ShelfTab = CHAT_MODES.includes(settings.shelfTab) ? settings.shelfTab : 'story'
const TALK_STARTERS = ['今天好累喔…', '陪我發呆一下', '聊聊你自己吧', '我在畫圖，陪我說說話', '最近有什麼開心的事嗎？', '睡不著…']

export function openLibrary(tab: ShelfTab = shelfTab) {
  togglePanel('#panel-library', true)
  setShelfTab(tab)
}

function setShelfTab(tab: ShelfTab) {
  if (tab === 'discuss') tab = 'talk'
  if (tab === 'talk') void loadDiscussBooks()
  shelfTab = tab
  // The shelf opens on one of her own tabs the next time the player starts.
  if (tab !== 'shared' && tab !== 'cowrite') {
    settings.shelfTab = tab
    saveSettings()
  }
  for (const b of document.querySelectorAll<HTMLElement>('.shelf-tabs [data-tab]')) {
    b.classList.toggle('on', b.dataset.tab === tab)
    b.setAttribute('aria-selected', String(b.dataset.tab === tab))
  }
  for (const pane of document.querySelectorAll<HTMLElement>('.shelf-pane'))
    pane.hidden = pane.dataset.pane !== tab
  if (tab === 'story')
    void loadStories()
  else if (tab === 'shared')
    void loadBooklist(booklistDeps())
  else if (tab === 'cowrite')
    void renderDeskCard()
  else
    renderShelfPane(tab)
}
for (const b of document.querySelectorAll<HTMLElement>('.shelf-tabs [data-tab]'))
  b.onclick = () => setShelfTab(b.dataset.tab as ShelfTab)

function booklistDeps() {
  return {
    busy: () => deps.chat.info('story').busy,
    play: (id: string) => void deps.playStory(id),
    ask: async (text: string) => {
      if (deps.chat.info('story').busy)
        return
      // A conversation that already wrote a book starts over, so she does not go on with that one.
      const current = deps.chat.info('story')
      if (current.turns > 0 && current.book)
        await deps.chat.reset('story')
      startChat('story', text)
    },
  }
}
$('.shelf-intro [data-open]').onclick = () => startChat('story')

/** Close the shelf and talk to the character in that mode, optionally saying something first. */
export function startChat(mode: ChatMode, text?: string, fresh = false) {
  togglePanel('#panel-library', false)
  deps.chat.show(mode)
  if (text)
    void deps.chat.send(text, mode, undefined, fresh)
}

let discussBooks: DiscussBook[] = []

export async function loadDiscussBooks() {
  try { discussBooks = (await discussionBooks()).books }
  catch { return }
  let section = document.querySelector<HTMLElement>('#discuss-books')
  if (!section) {
    section = document.createElement('section')
    section.id = 'discuss-books'
    document.querySelector('.shelf-pane[data-pane="talk"]')!.append(section)
  }
  section.replaceChildren()
  const heading = document.createElement('h3')
  heading.textContent = DISCUSS_TEXT.books
  section.append(heading)
  for (const book of discussBooks.slice(0, 6)) {
    const row = document.createElement('div')
    const title = document.createElement('p')
    title.textContent = `《${book.title}》`
    row.append(title)
    textButton(row, book.has_history ? DISCUSS_TEXT.resume : DISCUSS_TEXT.open, false, () => void deps.startDiscuss(book.story_id))
    section.append(row)
  }
  section.hidden = discussBooks.length === 0
}

/** A manuscript's card with 刪除 in its frame; it asks once more in the card before the work is gone. */
function deskWorkRow(card: HTMLButtonElement, w: { id: string, title: string }) {
  const row = document.createElement('div')
  row.className = 'desk-work-row'
  const del = document.createElement('button')
  del.type = 'button'
  del.className = 'text-btn delete'
  del.textContent = '刪除'
  del.title = '把這部作品整個刪掉，會先問一次'
  const confirmRow = document.createElement('div')
  confirmRow.className = 'confirm-delete'
  confirmRow.hidden = true
  const text = document.createElement('p')
  const buttons = document.createElement('div')
  buttons.className = 'row'
  const yes = document.createElement('button')
  yes.type = 'button'
  yes.className = 'text-btn danger'
  yes.textContent = '確定刪除'
  const no = document.createElement('button')
  no.type = 'button'
  no.className = 'text-btn'
  no.textContent = '取消'
  buttons.append(yes, no)
  confirmRow.append(text, buttons)
  const ask = (open: boolean) => {
    confirmRow.hidden = !open
    del.hidden = open
    yes.disabled = no.disabled = false
    text.textContent = `要刪除《${w.title}》嗎？稿子、設定集、參考卡和匯出的成品，連同每位人物聊這部作品的對話、筆記與語音會一起刪掉，刪了就找不回來。你電腦上原本的稿子檔案不會動。`
  }
  del.onclick = () => ask(true)
  no.onclick = () => ask(false)
  yes.onclick = async () => {
    yes.disabled = no.disabled = true
    text.textContent = '刪除中…'
    try {
      const r = await fetch(`/api/cowrite/works/${encodeURIComponent(w.id)}`, { method: 'DELETE' })
      if (!r.ok && r.status !== 404)
        throw new Error(await failure(r, `刪除失敗（${r.status}）`))
    }
    catch (err) {
      text.textContent = String((err as Error).message)
      no.disabled = false
      return
    }
    void renderDeskCard()
  }
  row.append(card, del, confirmRow)
  return row
}

/** 寫故事 on the shelf: his manuscripts, each a way to the writing desk. */
async function renderDeskCard() {
  const card = $('#cowrite-card')
  interface Work { id: string, title: string, target: string[], kind?: string, updated: string, scenes: number, volumes: number, paragraphs: number, translated: number }
  let works: Work[] = []
  let failed = ''
  try {
    const r = await fetch('/api/cowrite/works')
    if (!r.ok)
      throw new Error(`讀不到稿子的清單（${r.status}）`)
    works = (await r.json()).works
  }
  catch (e) {
    failed = String((e as Error).message)
  }
  card.replaceChildren()
  const title = document.createElement('h3')
  title.textContent = `和${character.name}一起寫故事`
  const intro = document.createElement('p')
  intro.textContent = `把你寫的小說、劇本或設定筆記帶來，${character.name}把段落唸給你聽、陪你聊、被你要求時提修改的版本。稿子是五位人物共用的，換一位也能接著改。`
  card.append(title, intro)
  const list = document.createElement('div')
  list.className = 'desk-shelf'
  for (const w of works) {
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'desk-work'
    b.dataset.keepScript = ''
    const name = document.createElement('strong')
    name.textContent = w.title
    const info = document.createElement('span')
    info.textContent = `${kindWord(w.kind)}${w.volumes > 1 ? `${w.volumes} 卷・` : ''}${w.scenes} 個場景・${w.paragraphs} 段${w.target.includes('ja') ? `・日文版本 ${w.translated} 段` : ''}`
    const when = document.createElement('small')
    when.textContent = `上次動它：${w.updated.slice(0, 16)}`
    b.append(name, info, when)
    b.onclick = () => deps.openDesk(w.id)
    list.append(deskWorkRow(b, w))
  }
  card.append(list)
  const actions = document.createElement('div')
  actions.className = 'actions'
  textButton(actions, '帶一份新稿子來', !works.length, () => deps.openDesk('new'))
  textButton(actions, '從一個點子開始', false, () => deps.openDesk('idea'))
  card.append(actions)
  const status = document.createElement('p')
  status.className = 'mode-status'
  status.textContent = failed || (works.length ? '' : '還沒有稿子。')
  card.append(status)
}

export function renderShelfPane(tab: ShelfTab) {
  if (tab === 'cowrite') {
    void renderDeskCard()
    return
  }
  if (tab === 'shared') {
    renderBooklist(booklistDeps())
    return
  }
  const info = deps.chat.info(tab)
  if (tab === 'talk') {
    const actions = $('#talk-actions')
    actions.innerHTML = ''
    textButton(actions, info.turns ? '繼續聊天' : '開始聊天', true, () => {
      // A fresh start re-greets, so she says hello out loud.
      if (!info.turns)
        void deps.chat.reset('talk')
      startChat('talk')
    }, !info.turns && info.busy)
    if (info.turns) {
      textButton(actions, '換個話題', false, () => {
        void deps.chat.reset('talk')
        startChat('talk')
      }, info.busy)
    }
    $('#talk-status').textContent = info.busy ? `${character.name}正在回你…` : info.turns ? `已經聊了 ${info.turns} 句` : ''
    const starters = $('#talk-starters')
    if (!starters.childElementCount) {
      for (const s of TALK_STARTERS)
        textButton(starters, s, false, () => startChat('talk', s))
    }
    for (const b of starters.querySelectorAll('button')) b.disabled = info.busy
  }
  else if (tab === 'trpg') {
    deps.trpgPanel()?.render()
    deps.autoPanel()?.render()
    deps.trioPanel()?.render()
    deps.partyPanel?.()?.render()
  }
}

const shelfGroups = [...document.querySelectorAll<HTMLDetailsElement>('.shelf-group')]
for (const g of shelfGroups) {
  const group = g.dataset.group as ShelfGroup
  g.open = !!settings.shelfOpen[group]
  g.ontoggle = () => {
    settings.shelfOpen = { ...settings.shelfOpen, [group]: g.open }
    saveSettings()
  }
}

/** The line above the lists while a book is open: its title and 放回書架. */
function renderReading() {
  const row = $('#shelf-reading')
  const story = deps.player()?.story
  row.hidden = !story
  if (!story)
    return
  row.querySelector('p')!.textContent = `正在讀《${story.title}》`
  const b = row.querySelector('button')!
  b.title = `把書放回書架，${character.name}回到等你點故事的樣子；聽到哪裡會記著`
  b.onclick = () => {
    deps.shelveStory()
    void loadStories()
  }
}

/**
 * 想聽的書: what was put aside from her recommendations, above the books. Each row asks her for
 * that book in 點故事, opens the original, or drops it from the list.
 */
function renderWishes() {
  const box = $('#shelf-wishes')
  const rows = wishes()
  box.hidden = !rows.length
  box.querySelector('.count')!.textContent = String(rows.length)
  const busy = deps.chat.info('story').busy
  box.querySelector('ul')!.replaceChildren(...rows.map((w) => {
    const li = document.createElement('li')
    const part = (tag: string, name: string, text: string) => {
      const el = document.createElement(tag)
      el.className = name
      el.textContent = text
      return el
    }
    const head = part('div', 'head', '')
    head.append(part('strong', 't', w.title))
    if (w.meta)
      head.append(part('span', 'meta', w.meta))
    li.append(head)
    if (w.hook)
      li.append(part('p', 'sum', w.hook))
    const actions = part('div', 'actions', '')
    const listen = textButton(actions, `請${character.name}講這本`, true, async () => {
      const text = await wishRequest(w.id).catch(() => '')
      if (!text || deps.chat.info('story').busy)
        return
      // A conversation that already wrote a book starts over, so she does not go on with that one.
      const current = deps.chat.info('story')
      if (current.turns > 0 && current.book)
        await deps.chat.reset('story')
      startChat('story', text)
    }, busy)
    listen.title = busy ? `${character.name}正在寫稿，等寫完再點` : '到點故事請她寫這本'
    if (w.url.startsWith('https://'))
      addSourceLink(actions, w.url)
    const del = textButton(actions, '刪除', false, () => void removeWish(w.id).catch(() => {}))
    del.classList.add('delete-btn')
    del.title = '從想聽的書裡拿掉這本'
    del.dataset.free = ''
    li.append(actions)
    return li
  }))
}
onWishes(renderWishes)

/** What the cards were last drawn from, so a refresh with nothing new leaves them alone. */
let shownKey = ''
let refreshTimer: number | undefined

/** The listener is typing a review or answering 刪除 in a card; a redraw would throw that away. */
function shelfInUse() {
  const lists = shelfGroups.flatMap(g => [...g.querySelectorAll('ul')])
  const focus = document.activeElement
  return lists.some(l => (focus instanceof HTMLTextAreaElement && l.contains(focus))
    || [...l.querySelectorAll<HTMLElement>('.confirm-delete')].some(c => !c.hidden))
}

/**
 * While she writes, every file she saves would redraw the shelf. Those refreshes are gathered into
 * one, keep the cards on screen while the list loads, and wait while a card is being used.
 */
export function refreshStories() {
  clearTimeout(refreshTimer)
  refreshTimer = window.setTimeout(() => {
    if (shelfInUse())
      refreshStories()
    else
      void loadStories(true)
  }, 800)
}

/** The 書 tab lists all finished books together; `quiet` refreshes the cards already shown. */
export async function loadStories(quiet = false) {
  if (!quiet)
    clearTimeout(refreshTimer)
  renderReading()
  void loadWishes()
  const note = $('#library-note')
  const showNote = (text: string) => {
    note.textContent = text
    note.hidden = false
    for (const g of shelfGroups) g.hidden = true
    shownKey = ''
  }
  if (!quiet || !shownKey)
    showNote('讀取中…')
  let stories: StoryCard[] = []
  try {
    ;[stories] = await Promise.all([(await fetch('/api/stories')).json(), loadDiscussBooks()])
  }
  catch {
    if (!quiet) showNote('連不上故事伺服器。')
    return
  }
  if (!stories.length) {
    showNote(`書架還是空的。跟${character.name}說想聽什麼故事吧！`)
    return
  }
  const key = JSON.stringify([stories, discussBooks, deps.player()?.story?.id, deps.chat.info('story').busy])
  if (quiet && key === shownKey)
    return
  shownKey = key
  note.hidden = true
  for (const g of shelfGroups) {
    g.hidden = false
    g.querySelector('.count')!.textContent = String(stories.length)
    renderCategories(g.querySelector<HTMLElement>('.shelf-cats')!, stories)
  }
}

/** The shelf's folders inside 點的書, in this order; a book with none or another name goes under 其他 too. Same list as BOOK_CATEGORIES in app/server/story.py. */
export const BOOK_CATEGORIES = ['恐怖・怪談', '推理・懸疑', '奇幻', '科幻', '戀愛', '人情・文學', '歷史・時代', '日常・喜劇', '哲學・思辨', '隨筆・評論', '其他']
const OTHER = '其他'

function categoryOf(s: StoryCard) {
  return s.category && BOOK_CATEGORIES.includes(s.category) ? s.category : OTHER
}

/** One folder per category that has books; each opens and closes on its own and is remembered. */
function renderCategories(box: HTMLElement, stories: StoryCard[]) {
  const current = deps.player()?.story?.id
  box.replaceChildren()
  for (const name of BOOK_CATEGORIES) {
    const books = stories.filter(s => categoryOf(s) === name)
    if (!books.length)
      continue
    const folder = document.createElement('details')
    folder.className = 'shelf-cat'
    folder.dataset.cat = name
    folder.open = settings.shelfCats[name] ?? books.some(s => s.id === current)
    folder.innerHTML = `<summary><span class="name"></span><span class="count">${books.length}</span></summary><ul class="shelf-list"></ul>`
    folder.querySelector('.name')!.textContent = name
    folder.ontoggle = () => {
      settings.shelfCats = { ...settings.shelfCats, [name]: folder.open }
      saveSettings()
    }
    const list = folder.querySelector('ul')!
    for (const s of books)
      list.append(storyCard(s))
    box.append(folder)
  }
}

/** Shelf cards the listener opened; the rest stay folded to one line. */
const openCards = new Set<string>()

function storyCard(s: StoryCard) {
  const li = document.createElement('li')
  li.className = `story${deps.player()?.story?.id === s.id ? ' current' : ''}${openCards.has(s.id) ? '' : ' collapsed'}`
  const resume = resumeAt(s.progress, s.segments)
  const finished = resume === null
  const pct = finished ? 100 : Math.round((resume / Math.max(1, s.segments)) * 100)
  const ready = Math.round((s.audio_ready / Math.max(1, s.segments)) * 100)
  li.innerHTML = `
    <div class="head" role="button" tabindex="0">
      <span class="badge ${s.kind}">${({ syosetu: 'なろう', kakuyomu: 'カクヨム', cowrite: '創作桌', original: '原創' } as Record<string, string>)[s.kind] ?? '原創'}</span>
      <div class="t"></div>
      <span class="rated" hidden></span>
      <span class="state">${finished ? '聽完了' : pct ? `聽到 ${pct}%` : '還沒聽'}</span>
    </div>
    <div class="body">
      <div class="tj"></div>
      <div class="meta">
        <span>約 ${Math.round(s.est_minutes)} 分鐘</span>
        <span>語音 ${ready}%</span>
      </div>
      <p class="sum"></p>
      <div class="bar"><i style="width:${pct}%"></i></div>
      <div class="actions"></div>
    </div>`
  // Folded to one line until opened; an opened card stays open when the shelf refreshes.
  const head = li.querySelector<HTMLElement>('.head')!
  const fold = () => {
    const open = li.classList.toggle('collapsed') === false
    head.setAttribute('aria-expanded', String(open))
    if (open) openCards.add(s.id)
    else openCards.delete(s.id)
  }
  head.setAttribute('aria-expanded', String(openCards.has(s.id)))
  head.onclick = fold
  head.onkeydown = (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      fold()
    }
  }
  li.querySelector('.t')!.textContent = s.error ? `${s.id}（讀取錯誤）` : s.title
  const tj = li.querySelector<HTMLElement>('.tj')!
  // The original's title and who wrote it, the way 共用書單 shows them; a book of her own has no author line.
  // A work from the writing desk names the character who mainly wrote it.
  tj.textContent = [s.title_ja, s.kind === 'cowrite' && s.source?.author ? `執筆：${s.source.author}` : s.source?.author, s.written_by?.name ? `執筆：${s.written_by.name}` : ''].filter(Boolean).join('　')
  if (s.source?.url?.startsWith('https://'))
    addSourceLink(tj, s.source.url)
  li.querySelector('.sum')!.textContent = s.error ?? s.summary ?? ''
  for (const g of s.genres ?? []) {
    const span = document.createElement('span')
    span.textContent = g
    li.querySelector('.meta')!.append(span)
  }
  const actions = li.querySelector('.actions')!
  const btn = (label: string, primary: boolean, start?: number) => {
    const b = document.createElement('button')
    b.className = `text-btn${primary ? ' primary' : ''}`
    b.textContent = label
    b.onclick = (e) => {
      e.stopPropagation()
      void deps.playStory(s.id, start)
    }
    actions.append(b)
  }
  if (!s.error) {
    const resumable = resume !== null && resume > 0
    btn(resumable ? '繼續聽' : '開始聽', true)
    if (resumable || finished)
      btn('從頭開始', false, 0)
    if (s.parts?.length) {
      const b = document.createElement('button')
      b.className = 'text-btn'
      b.textContent = '章節'
      b.title = `挑一段從那裡開始聽，或請${character.name}重寫其中一段`
      b.onclick = (e) => {
        e.stopPropagation()
        openChapters(s)
      }
      actions.append(b)
    }
    if (canContinue(s)) {
      const b = document.createElement('button')
      b.className = 'text-btn more-btn'
      b.textContent = moreLabel(s)
      // One story chat writes one book at a time; wait for the current job to finish.
      b.disabled = deps.chat.info('story').busy
      b.title = `請${character.name}接著寫下去`
      b.onclick = (e) => {
        e.stopPropagation()
        if (!deps.chat.info('story').busy)
          void requestMore(s, finished)
      }
      actions.append(b)
    }
  }
  const discuss = discussBooks.find(b => b.story_id === s.id)
  if (discuss) textButton(actions, discuss.has_history ? DISCUSS_TEXT.resume : DISCUSS_TEXT.open, false, () => void deps.startDiscuss(s.id))
  if (!s.error && !finished)
    addMarkFinished(actions, s)
  if (!s.error)
    addReview(li, s)
  addDelete(li, s)
  return li
}

const STAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.6l2.9 5.9 6.5.9-4.7 4.6 1.1 6.5-5.8-3.1-5.8 3.1 1.1-6.5-4.7-4.6 6.5-.9z"/></svg>'
const MAX_REVIEW = 500
/** Words typed but not saved yet, kept across a shelf refresh. */
const reviewDrafts = new Map<string, string>()

/**
 * 我的評價: five stars set in halves (the left half of a star is a half, the right half the whole;
 * the value already set clears it) and a few words. The character reads both in her prompts.
 * Used for the books on the shelf and, with its own `url`, for kept 跑團 scenarios.
 */
export function addReview(li: HTMLElement, s: { id: string, review?: { stars: number, text: string } | null },
  url = `/api/stories/${encodeURIComponent(s.id)}/review`, hint = `寫幾句對這本書的感想，${character.name}會看到`) {
  let stars = s.review?.stars ?? 0
  let saved = s.review?.text ?? ''
  const box = document.createElement('div')
  box.className = 'review'
  box.innerHTML = `
    <div class="row">
      <span class="label">我的評價</span>
      <div class="stars" role="slider" tabindex="0" aria-label="評分" aria-valuemin="0" aria-valuemax="5">
        ${`<span class="star">${STAR}<i>${STAR}</i></span>`.repeat(5)}
      </div>
      <span class="score"></span>
    </div>
    <textarea rows="2" maxlength="${MAX_REVIEW}"></textarea>
    <div class="row save" hidden>
      <button class="text-btn primary">儲存簡評</button>
      <span class="note"></span>
    </div>`
  box.onclick = e => e.stopPropagation()
  const widget = box.querySelector<HTMLElement>('.stars')!
  const score = box.querySelector<HTMLElement>('.score')!
  const field = box.querySelector('textarea')!
  const saveRow = box.querySelector<HTMLElement>('.save')!
  const saveBtn = saveRow.querySelector('button')!
  const note = saveRow.querySelector<HTMLElement>('.note')!
  const rated = li.querySelector<HTMLElement>('.head .rated')!
  field.placeholder = hint
  field.value = reviewDrafts.get(s.id) ?? saved

  const paint = (value: number) => {
    widget.querySelectorAll<HTMLElement>('.star > i').forEach((fill, n) => {
      fill.style.width = `${Math.max(0, Math.min(1, value - n)) * 100}%`
    })
    score.textContent = value ? `${value} 顆星` : '還沒評分'
  }
  const show = () => {
    paint(stars)
    widget.setAttribute('aria-valuenow', String(stars))
    widget.setAttribute('aria-valuetext', stars ? `${stars} 顆星` : '還沒評分')
    rated.hidden = !stars
    rated.textContent = stars ? `★ ${stars}` : ''
    rated.title = stars ? `我的評價：${stars} 顆星` : ''
    saveRow.hidden = field.value.trim() === saved
  }
  const save = async (next: number, text: string) => {
    const res = await fetch(url, jsonBody({ stars: next, text }, 'PUT'))
    if (!res.ok)
      throw new Error(await failure(res, '沒有存成功'))
    stars = next
    saved = text
    s.review = next || text ? { stars: next, text } : null
  }
  const setStars = (next: number) => {
    next = Math.max(0, Math.min(5, next))
    if (next === stars)
      return
    const before = stars
    stars = next
    show()
    // The words already saved go along; a draft still being typed waits for its own button.
    save(next, saved).catch((err) => {
      stars = before
      show()
      score.textContent = String((err as Error).message)
    })
  }
  const at = (e: MouseEvent) => {
    const all = [...widget.querySelectorAll<HTMLElement>('.star')]
    for (const [n, star] of all.entries()) {
      const r = star.getBoundingClientRect()
      if (e.clientX < r.right || n === all.length - 1)
        return n + (e.clientX < r.left + r.width / 2 ? 0.5 : 1)
    }
    return 0
  }
  widget.onmousemove = e => paint(at(e))
  widget.onmouseleave = () => paint(stars)
  widget.onclick = (e) => {
    const value = at(e)
    setStars(value === stars ? 0 : value)
  }
  widget.onkeydown = (e) => {
    const step = ({ ArrowRight: 0.5, ArrowUp: 0.5, ArrowLeft: -0.5, ArrowDown: -0.5 } as Record<string, number>)[e.key]
    if (step === undefined && e.key !== 'Home' && e.key !== 'End')
      return
    e.preventDefault()
    setStars(e.key === 'Home' ? 0 : e.key === 'End' ? 5 : stars + step)
  }
  field.oninput = () => {
    if (field.value.trim() === saved) reviewDrafts.delete(s.id)
    else reviewDrafts.set(s.id, field.value)
    note.textContent = ''
    saveRow.hidden = field.value.trim() === saved
  }
  field.onkeydown = e => e.stopPropagation()
  saveBtn.onclick = async () => {
    saveBtn.disabled = true
    try {
      await save(stars, field.value.trim())
      reviewDrafts.delete(s.id)
      show()
    }
    catch (err) {
      note.textContent = String((err as Error).message)
    }
    saveBtn.disabled = false
  }
  show()
  li.querySelector('.actions')!.before(box)
}

/** 「原文」beside the original title: opens the novel's own page in a new tab. */
function addSourceLink(row: HTMLElement, url: string) {
  const a = document.createElement('a')
  a.className = 'text-btn source-link'
  a.textContent = '原文'
  a.title = '在新分頁打開原文'
  a.href = url
  a.target = '_blank'
  a.rel = 'noopener noreferrer'
  a.onclick = e => e.stopPropagation()
  row.append(a)
}

/** 已讀完 puts a book told to the end before back to finished, after a test or a skim moved it. */
function addMarkFinished(actions: Element, s: StoryCard) {
  const b = document.createElement('button')
  b.className = 'text-btn'
  b.textContent = '已讀完'
  b.disabled = !(s.told_times ?? 0)
  // Another book than the one open can be marked while the room is busy with something else.
  b.toggleAttribute('data-free', deps.player()?.story?.id !== s.id)
  b.title = b.disabled ? '還沒聽完過一次，聽完一次以後才能用' : '把聽到哪裡改回聽完了'
  b.onclick = async (e) => {
    e.stopPropagation()
    b.disabled = true
    try {
      const res = await fetch(`/api/stories/${encodeURIComponent(s.id)}/finished`, { method: 'POST' })
      if (!res.ok)
        throw new Error(await failure(res, '沒有改成功'))
    }
    catch (err) {
      b.disabled = false
      b.title = String((err as Error).message)
      return
    }
    // The open book would keep reporting where it is and move the progress back.
    if (deps.player()?.story?.id === s.id)
      deps.closeStory()
    void loadStories()
  }
  actions.append(b)
}

/** The story chat may be writing a book. */
function writerBusy(s: StoryCard) {
  return deps.chat.info('story').busy
}

/** 刪除 asks once more in the card itself before the book and its audio are gone for good. */
function addDelete(li: HTMLElement, s: StoryCard) {
  const actions = li.querySelector('.actions')!
  const del = document.createElement('button')
  del.className = 'text-btn delete-btn'
  del.textContent = '刪除'
  del.disabled = writerBusy(s)
  del.title = del.disabled ? `${character.name}正在寫稿，等寫完再刪除` : '把這本書和它的語音一起刪除'
  actions.append(del)

  const confirmRow = document.createElement('div')
  confirmRow.className = 'confirm-delete'
  confirmRow.hidden = true
  confirmRow.innerHTML = `
    <p></p>
    <div class="row">
      <button class="text-btn danger yes">確定刪除</button>
      <button class="text-btn no">取消</button>
    </div>`
  const text = confirmRow.querySelector('p')!
  const yes = confirmRow.querySelector<HTMLButtonElement>('.yes')!
  const no = confirmRow.querySelector<HTMLButtonElement>('.no')!
  li.append(confirmRow)
  // Deleting another book than the one open leaves the room as it is.
  if (deps.player()?.story?.id !== s.id)
    for (const b of [del, yes, no]) b.dataset.free = ''

  const ask = (open: boolean) => {
    confirmRow.hidden = !open
    ;(actions as HTMLElement).hidden = open
    yes.disabled = false
    no.disabled = false
    text.textContent = `要刪除《${s.error ? s.id : s.title}》嗎？書稿、聽到哪裡的紀錄和錄好的語音會一起刪掉，刪了就找不回來。`
  }
  del.onclick = (e) => {
    e.stopPropagation()
    ask(true)
  }
  no.onclick = (e) => {
    e.stopPropagation()
    ask(false)
  }
  yes.onclick = async (e) => {
    e.stopPropagation()
    if (writerBusy(s)) {
      text.textContent = `${character.name}正在寫稿，等寫完再刪除。`
      return
    }
    yes.disabled = no.disabled = true
    text.textContent = '刪除中…'
    try {
      const r = await fetch(`/api/stories/${encodeURIComponent(s.id)}`, { method: 'DELETE' })
      if (!r.ok && r.status !== 404)
        throw new Error(await failure(r, `刪除失敗（${r.status}）`))
    }
    catch (err) {
      text.textContent = String((err as Error).message)
      no.disabled = false
      return
    }
    deps.forgetStory(s.id)
    void loadStories()
  }
}
