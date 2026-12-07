import { character } from './character'
import { $, textButton } from './dom'
import { togglePanel } from './panels'
import type { Player, StoryData } from './player'
import { resumeAt } from './player'
import type { StoryCard } from './shelf'

export interface ChapterDeps {
  player: () => Player | undefined
  playStory: (id: string, start?: number) => Promise<void>
  /** Whether the story chat is in the middle of writing; she writes one thing at a time. */
  writing: () => boolean
  /** Say something about a book in the story chat (a fresh conversation if it was on another book). */
  ask: (id: string, text: string) => Promise<void>
  /** 防誤觸: why 重寫 cannot be asked for right now (it goes to 點故事), or '' when it can. */
  locked: () => string
}
let deps!: ChapterDeps
export function initChapters(d: ChapterDeps) {
  deps = d
}

/** A shelf book whose chapters are shown instead of the playing one's; null shows the playing book. */
export let chapterBook: StoryCard | null = null
export function setChapterBook(book: StoryCard | null) {
  chapterBook = book
}

type ChapterSource = Pick<StoryData, 'id' | 'title' | 'kind' | 'parts' | 'batches'>
type Part = StoryData['parts'][number]

/** What 重寫 acts on: one part, or a run of parts (a 集, or the whole book). */
interface Scope {
  from: number
  to: number
  /** How the scope reads in the form: 這一段、第 2 集、整本書. */
  name: string
  /** How the request to her names it. */
  ask: string
}

const REWRITE_TIP = `請${character.name}把這裡重新講一次`
const BUSY_TIP = `${character.name}正在寫稿，等她寫完`

/**
 * 重寫 at the end of a row, and the form it unfolds under the row: what to change, then the
 * request goes to her in the story chat. Lines she changes are recorded again once she is done.
 * Finished legacy books have no rewrite controls.
 */
function addRewrite(row: Element, after: Element, story: ChapterSource, scope: Scope, onOpen?: () => void) {
  if (story.kind === 'relay')
    return
  const box = document.createElement('div')
  box.className = 'chapter-tools'
  box.hidden = true
  box.onclick = e => e.stopPropagation()
  const range = scope.from === scope.to ? `第 ${scope.from} 段` : `第 ${scope.from}～${scope.to} 段`
  const p = document.createElement('p')
  const input = document.createElement('textarea')
  input.rows = 3
  input.maxLength = 300
  input.placeholder = '想改哪裡？例如：「けれど」太多、節奏快一點。不寫也可以。'
  const buttons = document.createElement('div')
  buttons.className = 'row'
  box.append(p, input, buttons)

  const b = document.createElement('button')
  b.className = 'chapter-more rewrite-btn'
  b.textContent = '重寫'
  b.disabled = !!deps.locked() || deps.writing()
  b.title = deps.locked() || (b.disabled ? BUSY_TIP : REWRITE_TIP)
  b.setAttribute('aria-expanded', 'false')
  const show = (open: boolean) => {
    box.hidden = !open
    b.setAttribute('aria-expanded', String(open))
    if (!open)
      return
    p.textContent = `請${character.name}重寫${scope.name}（${range}）。劇情範圍不變；寫好以後，改到的句子會重新錄音。`
    onOpen?.()
    input.focus()
  }
  b.onclick = (e) => {
    e.preventDefault()
    e.stopPropagation()
    show(box.hidden)
  }
  textButton(buttons, '送出', true, () => {
    if (deps.locked() || deps.writing()) {
      p.textContent = deps.locked() ? `${deps.locked()}再送。` : `${BUSY_TIP}再送。`
      return
    }
    const wish = input.value.trim()
    togglePanel('#panel-chapters', false)
    void deps.ask(story.id, `請重寫《${story.title}》(stories/${story.id}) 的${scope.ask}${wish ? `\n想改的地方：${wish}` : ''}`)
  })
  textButton(buttons, '取消', false, () => show(false))
  row.append(b)
  after.after(box)
}

function chapterItem(story: ChapterSource, p: Part) {
  const li = document.createElement('li')
  li.className = 'chapter'
  li.dataset.start = String(p.start)
  li.innerHTML = '<div class="line"><span class="label"><span class="zh"></span><span class="ja"></span></span></div>'
  li.querySelector('.zh')!.textContent = p.zh
  li.querySelector('.ja')!.textContent = p.ja
  const line = li.querySelector('.line')!
  addRewrite(line, line, story, { from: p.part, to: p.part, name: '這一段', ask: `第 ${p.part} 段「${p.zh}」` })
  li.onclick = () => {
    togglePanel('#panel-chapters', false)
    if (chapterBook)
      void deps.playStory(chapterBook.id, p.start)
    else
      void deps.player()!.play(p.start)
  }
  return li
}

/** Parts grouped by the writing session that added them: the first book, then each continuation. */
function chapterBatches(story: ChapterSource) {
  const starts = (story.batches ?? [1]).filter(n => n > 1)
  const groups: Part[][] = [[]]
  for (const p of story.parts) {
    if (starts.includes(p.part) && groups.at(-1)!.length)
      groups.push([])
    groups.at(-1)!.push(p)
  }
  return groups
}

function runScope(parts: Part[], name: string, tag: string): Scope {
  const from = parts[0].part
  const to = parts.at(-1)!.part
  return { from, to, name, ask: from === to ? `第 ${from} 段「${parts[0].zh}」` : `第 ${from}～${to} 段（${tag}）` }
}

/** The chapter panel for a book on the shelf: pick a part and the book starts there. */
export function openChapters(book: StoryCard) {
  chapterBook = deps.player()?.story?.id === book.id ? null : book
  renderChapters()
  togglePanel('#panel-chapters', true)
}

export function renderChapters() {
  const list = $('#chapter-list')
  list.innerHTML = ''
  const story: ChapterSource | undefined = chapterBook?.parts ? chapterBook as ChapterSource : deps.player()?.story
  $('#chapters-book').textContent = chapterBook?.title ?? ''
  $('#chapters-book').hidden = $('#chapters-back').hidden = !chapterBook
  const groups = story ? chapterBatches(story) : []
  if (story && groups.length < 2) {
    if (story.parts.length > 1) {
      // One writing session: the book is its only 集.
      const li = document.createElement('li')
      li.className = 'chapter-all'
      li.innerHTML = '<div class="line"><span class="label">整本書</span><span class="count"></span></div>'
      li.querySelector('.count')!.textContent = `${story.parts.length} 段`
      const line = li.querySelector('.line')!
      addRewrite(line, line, story, runScope(story.parts, '整本書', '整本'))
      // A finished legacy book has no editing controls.
      if (line.querySelector('button'))
        list.append(li)
    }
    for (const p of story.parts)
      list.append(chapterItem(story, p))
  }
  else if (story) {
    groups.forEach((parts, i) => {
      const li = document.createElement('li')
      li.className = 'chapter-batch'
      li.innerHTML = '<details><summary><span class="label"><b></b><span class="first"></span></span><span class="count"></span></summary><ul></ul></details>'
      li.querySelector('b')!.textContent = `第 ${i + 1} 集`
      li.querySelector('.first')!.textContent = parts[0].zh
      li.querySelector('.count')!.textContent = `${parts.length} 段`
      const details = li.querySelector('details')!
      const summary = li.querySelector('summary')!
      // The form sits inside the fold, so asking for it opens the fold.
      addRewrite(summary, summary, story, runScope(parts, `第 ${i + 1} 集`, `第 ${i + 1} 集`), () => { details.open = true })
      li.querySelector('ul')!.append(...parts.map(p => chapterItem(story, p)))
      list.append(li)
    })
  }
  if (!list.children.length)
    list.innerHTML = '<li class="panel-note">還沒有選故事。</li>'
  const current = updateChapterHighlight()
  // A finished shelf book has no current part: open the first 集 so there is something to pick.
  const batch = current ? current.closest('details') : list.querySelector('details')
  if (batch)
    batch.open = true
  current?.scrollIntoView({ block: 'center' })
}

/** She started or finished writing: 重寫 waits while the story chat is busy. */
export function updateChapterTools() {
  const locked = deps.locked()
  const busy = deps.writing()
  for (const b of $('#chapter-list').querySelectorAll<HTMLButtonElement>('.rewrite-btn')) {
    b.disabled = !!locked || busy
    b.title = locked || (busy ? BUSY_TIP : REWRITE_TIP)
  }
}

/** Marks the part being told; for a shelf book, the part where listening stopped (none once finished). */
export function updateChapterHighlight() {
  const at = chapterBook ? resumeAt(chapterBook.progress, chapterBook.segments) : (deps.player()?.index ?? 0)
  const items = [...$('#chapter-list').querySelectorAll<HTMLElement>('li.chapter')]
  let current: HTMLElement | undefined
  for (const li of items) {
    li.classList.remove('current')
    if (at !== null && Number(li.dataset.start) <= at)
      current = li
  }
  current?.classList.add('current')
  for (const batch of $('#chapter-list').querySelectorAll('.chapter-batch'))
    batch.classList.toggle('current', !!current && batch.contains(current))
  return current
}
