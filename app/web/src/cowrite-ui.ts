/**
 * 一起寫故事: what the desk and its dialogs share. The shapes of what the server sends, the
 * wordings of the page, and the small pieces every part of it is built from.
 */
import { jsonBody, request } from './api'
import type { SpokenLine } from './talk'

export type JaState = 'none' | 'fresh' | 'stale'
export interface Sheet { title: string, catch: string, intro: string, genre: string, ratings: string[], tags: string[], ai: string, zh: string }
export interface PixivSheet {
  title: string, intro: string, stage: string, style: string, time: string, skills: string, lost: string, edition: string
  tags: string[], rating: string, ai: string, terms: string[], zh: string
}
export interface PixivView {
  sheet: PixivSheet | null, players: Seats | null, parts: { id: string, title: string, chars: number, fresh: boolean }[]
  skills: Record<string, string[]>, editions: Record<string, string>, ratings: string[], terms: { id: string, zh: string, ja: string }[]
  limits: { title: number, intro: number, tag: number, tags: number, caption: number }
}
export interface TagUse { tag: string, works: number | null, near: [string, number][], problem?: string }
export interface Paragraph { id: string, zh: string, ja: string, ja_state: JaState, versions: { zh: string, at: string, by: string }[] }
export interface Scene { id: string, title: string, title_ja?: string, summary: string, beat?: string, hook?: string, paragraphs: Paragraph[], removed: (Paragraph & { after?: string })[] }
/** `zh` is the scene's length in Chinese; `ja` the Japanese it has, standing for `zh_ja` of that Chinese. */
export interface SceneCard { id: string, title: string, paragraphs: number, translated: number, summary: string, zh: number, ja: number, zh_ja: number }
export interface Job { state: 'idle' | 'running' | 'done' | 'stopped' | 'error', kind?: 'bible' | 'refs' | 'style', step?: string, done?: number, total?: number, problems?: string[] }
/** A book on a character's shelf this work refers to, with the cards made of what was heard of it. */
export interface Ref { id: string, title: string, author: string, owner: string, owner_name: string, text: string, cards: number, here: boolean, waiting: boolean, unheard: boolean, default?: boolean, note?: Record<string, string>, kind?: 'compendium' | 'style', fresh?: number,
  /** A book: the parts he has heard, to pick from. Cards on how a book is written: the book they are `of`,
   *  and `draft` until he has kept them. */
  parts?: { part: number, title: string }[], of?: string, draft?: boolean }
/** A volume runs from its `first` scene up to the next volume's; `scenes` is how many that is. */
export interface Volume { id: string, title: string, first: string, scenes: number }
export interface Work { id: string, title: string, target: string[], scenes: SceneCard[], volumes: Volume[], sources: Source[], job?: Job, names?: boolean, open?: number, writer?: string,
  /** `scenario`: a tabletop scenario, which goes to the 跑團 shelf. `game`: the script of a game
   *  told through its play. A story has no kind.
   *  `players`: how many investigators it is for, settled while it is written; a range when it is open. */
  kind?: '' | 'scenario' | 'game', players?: Seats,
  /** A game's script: where in his game's project its data is written as well when it is exported. */
  data_file?: string }

/** Written as notes for whoever runs or builds it, a part a scene: a scenario or a game's script. */
export const isNotes = (work?: { kind?: string } | null) => work?.kind === 'scenario' || work?.kind === 'game'
/** What a work is, before its counts on a card. */
export const kindWord = (kind?: string) => kind === 'scenario' ? '跑團劇本・' : kind === 'game' ? '遊戲劇本・' : ''

export type Seats = { min: number, max: number }
export const SEATS: [string, string][] = [['', '還沒決定'], ['1-1', '一位'], ['2-2', '兩位'], ['1-2', '一到兩位'],
  ['1-4', '不限人數（一到四位）'], ['2-4', '兩位以上（二到四位）']]
export const seatsWord = (p?: Seats) => !p ? '人數還沒決定' : p.min === p.max ? `${p.min} 位探索者` : `${p.min}～${p.max} 位探索者`
/** Which tables a scenario for that many can be played at: they seat one investigator or two. */
export function seatsTables(p?: Seats) {
  if (!p)
    return '寫的時候再定就好；放上跑團桌以前要選好。'
  const one = p.min <= 1, two = p.min <= 2 && p.max >= 2
  return one && two ? '單人跑團、AI 自動跑團（一位）和三人跑團、AI 三人跑團（兩位）都可以開。'
    : one ? '可以在單人跑團與 AI 自動跑團開團。'
    : two ? '可以在三人跑團與 AI 三人跑團開團。'
    : '現在的跑團桌只坐得下一位或兩位探索者，這個人數還開不了團。'
}
export interface WorkCard { id: string, title: string, target: string[], kind?: string, updated: string, scenes: number, volumes: number, paragraphs: number, translated: number }
export interface Source { name: string, kind: '' | 'text' | 'reference', lines: number, built?: boolean }
export interface Upload extends Source { candidates: { line: number, text: string }[], preview: string[] }
/** What she proposes for the bible: with `before`, the entry as it is now, which `body` would take the place of. */
export interface Note { id: string, file: string, title: string, body: string, before?: string,
  /** The entry is to be called this from now on; `body` is `before` when what it says stays. */
  rename?: string,
  /** Where on its page the entry goes: beside the entry of that name. `drop`: it is taken out. */
  move?: { before?: string, after?: string }, drop?: boolean,
  /** What she found going through the work sits in this scene: its title and its id. */
  part?: string, scene?: string,
  /** He has changed the text of that scene since she brought this up. */
  fixed?: boolean }
/** Where in the bible a wording was found: in what an entry says, or in its name. */
export function bibleHit(hit: Hit) {
  const [where, page] = hit.scene.split(':')
  return where === 'bible' ? `設定集・${NOTE_FILE[page] ?? ''}・${hit.id}`
    : where === 'bible-name' ? `設定集・${NOTE_FILE[page] ?? ''}・條目名稱` : undefined
}
export const noteName = (note: Note) => note.rename ? `${note.title} → ${note.rename}` : note.title
export const noteWhere = (note: Note) => !note.move ? '' : note.move.before ? `排到「${note.move.before}」前面` : `排到「${note.move.after}」後面`
/** What a card of hers would do to the bible, in a word or two. */
export function noteVerb(note: Note) {
  if (note.before === undefined)
    return '記進'
  if (note.drop)
    return '刪掉'
  const did = [note.rename && '改名', note.move && '搬動', note.body !== note.before && '改寫'].filter(Boolean)
  return did.join('並') || '改寫'
}
export interface Fix extends Note { before: string }
export interface Hit { scene: string, title: string, id: string, count: number, before: string, after: string }
export interface Swap { id: string, from: string, to: string, hits: Hit[] }
export interface OpenItem { title: string, body: string, talk: TalkRow[], fixes?: Fix[], replaces?: Swap[] }
export interface TalkRow { kind: string, user: string, ids: string[], lines: { zh: string, ja: string, emotion: string, speaker?: string }[],
  /** The paragraphs of the scene her words were about. */
  points?: string[] }
/** One of the two asked the same thing: where she stands, what she said to the other's view, and what her way would write down. */
export interface Version { speaker: string, name: string, texts: string[], said: string }
export interface Side { speaker: string, name: string, stand: string, rebut: string, conceded: boolean, notes: Note[] }
/** A beat of the work's length. `entry` is the outline entry marked as it; with `actual`, a scene
 *  is marked as it too: where in the manuscript it really falls. */
export interface Beat { title: string, at: number, where: string, plot: string, arc: string, entry: string, body: string, old: string,
  scene_title?: string, actual?: number, actual_ja?: number, drift?: '' | 'early' | 'late' }
/** The story's design: its heart, the two ends of each character's arc, and one line of time. */
export interface Design {
  length: '' | 'long' | 'short'
  target: string
  core: { title: string, hint: string, body: string }[]
  /** Entries of the story's heart from before it was two: kept in the bible, not rows here. */
  kept: Record<string, string>
  /** How far the manuscript has come, in the Japanese the lengths are counted in. */
  meter: { ja: number, zh: number, ratio: number, measured: boolean, goal: number, over: boolean }
  beats: Beat[]
  /** The outline in order, each entry with the beat it is marked as; a `slot` is a beat no entry carries yet. */
  line: { kind: 'entry' | 'slot', title: string, body: string, beat: string, old?: string }[]
  arcs: { name: string, have: Record<string, string>, body: string }[]
  arc_fields: string[]
}
export type Lead = 'ask' | 'listen' | 'toss'
/** The ways she can lead the design talk: the name on the switch, what it does, and what the input says. */
export const LEADS: [Lead, string, string, string][] = [
  ['toss', '她先說她的', '她不問你問題，直接說她會怎麼做和最主要的理由，並附上照她的做法要記進設定集的小卡（最多三張）。你按了才會寫入，不按就當沒有。', '說你在想哪一件事，她先說她會怎麼做…'],
  ['ask','她帶著問', '她接住你說的，需要時問一個問題幫你想清楚。換話題她會跟著換，沒回答的問題不會再問。', '說你想寫什麼，或回答她的問題…'],
  ['listen', '我說她記', '想到什麼就說什麼，一則講好幾件也可以。她不提問、不插點子，只把你說定的分到對的頁面提議記下，一則最多四張。', '想到什麼就說，她只負責記…'],]
export interface IdeaView { talk: TalkRow[], pages: Record<string, string[]>, outline: string, design: Design }
export interface Play { key: string, table: string, host: string, created: string, outcome: string, changed: boolean,
  seats: { name: string, occupation: string, by: string, fate: string }[], reviewed: { by: string, at: string } | null }
export interface Reply { points?: string[], lines: DeskLine[], live: boolean, problem?: string, notes?: Note[], ids?: string[], texts?: string[], draft?: boolean, sides?: Side[], open?: Note, versions?: Version[], missing?: string[] }
export interface DeskLine extends SpokenLine { paragraph?: string }

export interface DeskHooks {
  /** She says these lines out loud, after whatever she is still saying. */
  speak: (lines: DeskLine[], title: string) => void
  /** Stop her voice. */
  quiet: () => void
  /** Hold her voice where it is, or let it go on. */
  hold: (on: boolean) => void
  /** The desk was sat down at, or left. */
  seated: (on: boolean) => void
  /** A line for the subtitle box that is not spoken (a failure, a status). */
  note: (text: string) => void
  /** Ask her, in the story chat, for a book: the desk has been left. */
  tell: (request: string) => void
  /** The guest sitting in the room, who can be asked alongside her. */
  guest: () => { id: string, name: string } | undefined
}

export const BIBLE: [string, string][] = [
  ['summary.md', '摘要'], ['characters.md', '角色'], ['world.md', '世界觀'], ['timeline.md', '年表'],
  ['core.md', '故事核心'], ['outline.md', '大綱'], ['beats.md', '舊節拍表'], ['open.md', '待確認'], ['glossary.md', '名字'],
]
export const NOTE_FILE: Record<string, string> = { characters: '角色', world: '世界觀', timeline: '年表', outline: '大綱', open: '待確認', core: '故事核心' }
/** What each end of a main character's arc is, for the row that asks for it. */
export const ARC_HINT: Record<string, string> = { 想要: '他在故事裡追的東西', 謊言: '他一開始相信、其實不對的事', 真相: '故事最後要他看見的事',
  知道: '這個人知道哪些和真相有關的事', 隱瞞: '他不肯說、或說了謊的事', 態度: '他怎麼對待探索者' }
export const LENGTHS: [Design['length'], string][] = [['long', '長篇（日文 10 萬字以上，約一本書）'], ['short', '短篇（日文 2 萬字上下）']]
export const FIRST_DELAY_MS = 3000
/** The server's numbers, as the list of works brings them; these stand until it has answered.
 *  `revise`: the most text she rewrites in one go. `zh_per_ja`: Chinese per Japanese character while
 *  too little is translated to measure. `measured`: how much translated Chinese it takes to go by the work's own ratio. */
export interface Limits { revise: number, zh_per_ja: number, measured: number }
export const limits: Limits = { revise: 4000, zh_per_ja: 0.65, measured: 2000 }

export function h<K extends keyof HTMLElementTagNameMap>(tag: K, props: Partial<HTMLElementTagNameMap[K]> & { class?: string } = {}, ...kids: (Node | string)[]) {
  const el = document.createElement(tag)
  const { class: cls, ...rest } = props
  if (cls)
    el.className = cls
  Object.assign(el, rest)
  el.append(...kids)
  return el
}

export function button(label: string, fn: () => void, cls = '', title = '') {
  return h('button', { type: 'button', class: `text-btn ${cls}`.trim(), textContent: label, onclick: fn, title })
}

/** What he wrote (the manuscript, the bible, a title of his) and what would be written into it
 *  is shown as written when the page is in 简体: only the page's own wording is converted. */
export function asWritten<T extends HTMLElement>(el: T) {
  el.dataset.keepScript = ''
  return el
}
export const written = (text: string) => asWritten(h('span', { textContent: text }))

/** A button whose press is asked about on the button itself: the first press shows `asking`,
 *  the second does it; left alone for a few seconds, the question is taken back. No dialog of the browser's. */
export function sure(label: string, asking: string, fn: () => void, cls = '', title = '') {
  let timer = 0
  const rest = () => {
    clearTimeout(timer)
    delete el.dataset.sure
    el.style.minWidth = ''
    el.textContent = label
  }
  const el = button(label, () => {
    if (el.dataset.sure === undefined) {
      // It keeps its place and its width: the second press lands where the first did.
      el.style.minWidth = `${el.offsetWidth}px`
      el.dataset.sure = ''
      el.textContent = asking
      // Taken back after a while, not when the pointer leaves: a pointer that strays is no answer.
      timer = window.setTimeout(rest, 5000)
      return
    }
    rest()
    fn()
  }, cls, title)
  el.onblur = rest
  return el
}

/** A yes or no asked in place, in `box`, with the page's own buttons. */
export function askIn(box: HTMLElement, question: string, yes: string, no: string) {
  return new Promise<boolean>((resolve) => {
    const answer = (value: boolean) => () => {
      box.replaceChildren()
      resolve(value)
    }
    box.replaceChildren(question, ' ', button(yes, answer(true), 'primary'), ' ', button(no, answer(false)))
    box.scrollIntoView({ block: 'nearest' })
  })
}

/** A text's length as a manuscript is counted: every character but the spaces and line breaks. */
export const chars = (text: string) => [...text.replace(/\s/gu, '')].length
export const count = (n: number) => Math.round(n).toLocaleString('en-US')

export function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  return request<T>(`/api/cowrite${path}`, body === undefined ? { method } : jsonBody(body, method))
}

/** What a reply left to be looked at: a draft or revision, cards for the bible, two views to pick between. */
export interface Waiting { revision?: { ids: string[], texts: string[], draft?: boolean, pair?: Version[], missing?: string[] }, notes?: Note[], sides?: { rows: Side[], open?: Note } }
