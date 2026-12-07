import { character, characters } from './character'
import type { Character } from './character'
import { textButton } from './dom'
import { originLabel, playerCount, sourceLabel } from './scenario'
import type { ScenarioSeats } from './scenario'
import { PairPlayer } from './pairplay'
import type { PairTurn, PairView } from './pairplay'

/**
 * AI 自動跑團: the host keeps a scenario for the visiting guest and the two play it through by
 * themselves, an episode at a time, then talk it over. The server writes the turns and throws the dice; this plays
 * them in sequence (each line in its speaker's own voice) and holds the shelf card that sets a
 * game up.
 */
export interface TablePick extends ScenarioSeats { id: string, title: string, author: string, chars: number, bookmarks: number | null, summary: string, url: string }
interface TableFoe { name: string, state: '沒受傷' | '受傷' | '重傷' | '倒下' }
interface TableTurn extends PairTurn { foes?: TableFoe[] }

export interface TableState {
  recaps?: { episode: number, text: string }[]
  user_sheet?: TableState['sheet']
  second_sheet?: TableState['sheet']
  pending?: { label: string, target: number } | null
  fates?: Record<string, string>
  /** Quick replies the keeper offers for the listener's turn at the three-person table. */
  choices?: string[]
  /** Times the listener may still talk it over with the guest this round. */
  asks_left?: number
  id: string
  guest: string
  second?: string
  length: string
  chooser: 'guest' | 'user'
  stage: 'offer' | 'pick' | 'prepare' | 'intro' | 'play' | 'recess' | 'talk' | 'done' | 'user' | 'rolls' | 'conversation' | 'consult'
  /** `resting`: an episode has stopped and the next one waits to be asked for. */
  status: 'writing' | 'choosing' | 'paused' | 'resting' | 'done' | 'failed' | 'waiting'
  error: string
  title: string | null
  outcome: string
  turns: TableTurn[]
  heard: number
  source: 'scout' | 'saved' | 'pixiv' | 'original'
  credit: { author: string, url: string } | null
  picks: TablePick[]
  sheet: { name: string, occupation: string, hp: number, hp_max: number, san: number, san_max: number } | null
  next: { speaker: string, kind: string } | null
  moves: number
  /** The move the episode being played runs to. */
  planned: number
  episode: number
  /** Where each episode begins among the lines. */
  episodes: EpisodeStart[]
  /** Between episodes, with everything said: 下一集 goes on from where it stopped. */
  continuable: boolean
  resumable: boolean
  /** Finished with the investigator still standing: the two can play on. */
  extendable: boolean
  /** It reached its ending, so it is kept in the records. */
  logged: boolean
}
export interface EpisodeStart { episode: number, line: number }
/** A game that reached the end of an episode, kept with both voices to listen to again. */
export interface TableRecord {
  recaps?: { episode: number, text: string }[]
  id: string
  title: string
  guest: string
  second?: string
  created: string
  investigator: string
  occupation: string
  investigator2?: string
  occupation2?: string
  outcome: string
  moves: number
  lines: number
  heard: number
  /** The ending and the afterword are all said (false while it is being played on). */
  finished: boolean
  episode: number
  episodes: EpisodeStart[]
  /** Stopped between two episodes: the story has more to come. */
  resting: boolean
  current: boolean
  writing: boolean
  credit: { author: string, url: string } | null
}
interface TableView { state: TableState | null, lengths: Record<string, number>, kept: ({ id: string, title: string, source: string } & ScenarioSeats)[], occupations?: string[] }

/**
 * Read the last reported foes at or before this turn. An empty list clears the table.
 * A turn's list is how things stood when it ended, and its dice come last: with `lineIndex`, the
 * lines said before the first dice line still show the list from the turn before.
 */
export function foesAt(turns: readonly TableTurn[], turnIndex: number, lineIndex?: number) {
  const lines = turns[turnIndex]?.lines
  const settled = lineIndex === undefined || !lines || lines.slice(0, lineIndex + 1).some(l => l.dice)
  for (let i = settled ? turnIndex : turnIndex - 1; i >= 0; i--) {
    const foes = turns[i]?.foes
    if (foes !== undefined) return foes.map(foe => ({ ...foe, fallen: foe.state === '倒下' }))
  }
  return []
}

const THINKING: Record<string, string> = {
  offer: '在 pixiv 上找劇本…',
  choose: '在想要玩哪一本…',
  prepare: '正在準備劇本…',
  intro: '在想要扮演誰…',
  opening: '在想怎麼開場…',
  reopen: '在想接下來的一幕…',
  episode: '在想下一集怎麼接…',
  chat: '在想這一集的感想…',
  act: '在想探索者要做什麼…',
  talk: '在想這一團的感想…',
  consult: '在想怎麼回你…',
}
/** What the box says while a turn of the game is being written. */
export const tableThinking = (writer: Character, kind: string) => `${writer.name}${THINKING[kind] ?? '在想接下來發生什麼…'}`

export class AutoTrpg extends PairPlayer {
  get isParty(): boolean { return false }
  get isTrio(): boolean { return false }
  occupations: string[] = []
  kept: TableView['kept'] = []
  lengths: Record<string, number> = {}

  /** The game on the table (the pair player only reads its turns, status and place). */
  get table() { return this.view.state as TableState | null }

  /** A game of several episodes says where each one begins. */
  heads() {
    const starts = this.table?.episodes ?? []
    return starts.length > 1 ? Object.fromEntries(starts.map(e => [e.line, `第 ${e.episode} 集`])) : {}
  }

  protected take(view: PairView) {
    const own = view as TableView
    this.occupations = own.occupations ?? this.occupations
    this.kept = own.kept ?? this.kept
    this.lengths = own.lengths ?? this.lengths
    super.take(view)
  }

  async refresh() {
    try {
      this.take(await this.request(this.api, undefined, 'GET'))
    }
    catch (e) { console.warn(e) }
  }

  async open(body: object) {
    this.interrupt()
    await this.takeAndPlay('start', body, 0)
  }

  /** The listener's choice among her picks, or `more` for another handful. */
  async choose(body: { novel?: string, more?: boolean }) {
    await this.takeAndPlay('pick', body)
  }

  /** 接著跑 a stopped game; with a `length`, play a finished one on with the same investigator. */
  async resume(length?: string) {
    await this.takeAndPlay('continue', length ? { length } : undefined)
  }

  /** 下一集: the game goes on from where the last episode stopped. */
  async next() {
    await this.takeAndPlay('continue', { next: true })
  }

  async records(): Promise<TableRecord[]> {
    return this.request(`${this.api}/records`, undefined, 'GET')
  }

  /** Bring a record back to the table and listen (by default where the listener left off). */
  async openRecord(id: string, from?: number) {
    this.interrupt()
    await this.takeAndPlay('open', { id }, from)
  }

  /** A response can arrive after the room has already moved to another activity. */
  protected async takeAndPlay(route: string, body?: object, from?: number) {
    const serial = this.serial
    const view = await this.request(`${this.api}/${route}`, body)
    if (serial !== this.serial) return
    this.take(view)
    void this.play(from)
  }

  async removeRecord(id: string) {
    if (this.state?.id === id) this.interrupt()
    await this.request(`${this.api}/records/${encodeURIComponent(id)}`, undefined, 'DELETE')
    await this.refresh()
  }
}

// ---- the shelf card ------------------------------------------------------------------------
export interface AutoTrpgPanelHooks {
  /** The guest in the room right now, once she has arrived. */
  visitor: () => Character | undefined
  /** Someone is in the room or on her way (whether or not she has arrived). */
  visiting: () => string | undefined
  /** Start listening: the room is cleared for the game and the shelf closes. */
  listen: (run: () => Promise<void>) => void
  /** 放回記錄: stop listening, send the game back to the records and the room back to waiting. */
  shelve: () => void
}

const el =<K extends keyof HTMLElementTagNameMap>(tag: K, cls = '', text = '') => {
  const e = document.createElement(tag)
  if (cls) e.className = cls
  if (text) e.textContent = text
  return e
}
const STATUS: Record<TableState['status'], string> = { writing: '進行中', choosing: '等你選劇本', paused: '先停在這裡', resting: '這一集結束了', done: '結束了', failed: '卡住了', waiting: '輪到你了' }
const LENGTH_LABEL: Record<string, string> = { short: '短', medium: '中', long: '長' }
const LOG_KEY = 'ai-trpg-records'
const AUTO_KEY = 'ai-trpg-auto'
const LENGTH_KEY = 'ai-trpg-length'
/** Buttons that let a finished game go on: one for each length. */
export function extendButtons(parent: Element, game: AutoTrpg, run: (length: string) => void, disabled = false) {
  for (const [key, moves] of Object.entries(game.lengths))
    textButton(parent, `再玩${LENGTH_LABEL[key] ?? key}（約 ${moves} 回合）`, false, () => run(key), disabled)
}
type Source = TableState['source']

/** Replaces what `live` shows with `draft`, unless they already read the same: untouched nodes
 *  keep their focus, their hover and whatever is being typed into them. */
function redraw(live: HTMLElement, draft: HTMLElement) {
  const shown = (node: HTMLElement) => node.innerHTML + '|field|'
    + [...node.querySelectorAll<HTMLInputElement>('input, textarea, select')].map(field => field.value).join('|field|')
  if (shown(live) !== shown(draft))
    live.replaceChildren(...draft.childNodes)
}

/** The 跑團 shelf tab's last card: what the two of them play, who chooses it, and how long. */
export class AutoTrpgPanel {
  private setup = false
  private source: Source = 'scout'
  private occupation = '普通人'
  private name = ''
  private second = ''
  private chooser: 'guest' | 'user' = 'guest'
  private length = 'medium'
  private get tableSuffix() { return this.game.isTrio ? '-trio' : this.game.isParty ? '-party' : '' }
  private get lengthKey() { return LENGTH_KEY + this.tableSuffix }
  private saved = ''
  private theme = ''
  private novel = ''
  private note = ''
  private fetched = 0
  /** 跑團記錄: folded below the card like the kept scenarios. */
  private readonly log = el('details', 'shelf-group trpg-group')
  private readonly logList = el('ul', 'shelf-list')
  private readonly logCount = el('span', 'count')
  private readonly logNote = el('p', 'trpg-note')
  /** The line at the top of the tab while a record is on the table, like the open book's on the shelf. */
  private readonly reading = el('div', 'shelf-reading')
  private readonly readingText = el('p')
  private readonly putBack = textButton(this.reading, '放回記錄', false, () => this.hooks.shelve())
  /** The card sits in a section of its own, below the single-player ones. */
  private readonly group = el('details', 'shelf-group trpg-group')
  private readonly groupState = el('span', 'count')
  private readonly tab: HTMLElement
  private entries: TableRecord[] = []
  private openEntries = new Set<string>()
  private deleting = ''
  /** What the records were last fetched for; a change at the table fetches them again. */
  private logSeen = ''
  private logFetched = 0

  constructor(private card: HTMLElement, private game: AutoTrpg, private hooks: AutoTrpgPanelHooks) {
    // Both sections fold like the ones above them, and remember it.
    const folds = (group: HTMLDetailsElement, key: string) => {
      let open = true
      try { open = localStorage.getItem(key) !== '0' }
      catch {}
      group.open = open
      group.ontoggle = () => {
        try { localStorage.setItem(key, group.open ? '1' : '0') }
        catch {}
      }
    }
    folds(this.log, LOG_KEY + this.tableSuffix)
    folds(this.group, AUTO_KEY + this.tableSuffix)
    // The length chosen last time stays chosen, per table.
    try { this.length = localStorage.getItem(this.lengthKey) || this.length }
    catch {}
    this.tab = card.parentElement!
    const inner = el('div', 'trpg-body')
    const title = el('summary', '', game.isTrio ? 'AI 三人跑團' : game.isParty ? '三人跑團' : 'AI 自動跑團')
    title.append(this.groupState)
    this.group.append(title, inner)
    inner.append(card)
    this.reading.prepend(this.readingText)
    const summary = el('summary', '', game.isTrio ? 'AI 三人跑團記錄' : game.isParty ? '三人跑團記錄' : '跑團記錄')
    summary.append(this.logCount)
    const body = el('div', 'trpg-body')
    body.append(this.logList, this.logNote)
    this.log.append(summary, body)
  }

  private async loadRecords() {
    try {
      this.entries = await this.game.records()
    }
    catch (e) {
      console.warn(e)
      return
    }
    this.renderRecords()
  }

  private async forget(id: string) {
    this.deleting = ''
    try {
      await this.game.removeRecord(id)
      await this.loadRecords()
    }
    catch (e) { this.fail(e) }
  }

  /** The record on the table and 放回記錄, above everything else in the tab. */
  private renderReading() {
    const state = this.game.table
    this.reading.hidden = !state?.logged
    if (!state?.logged)
      return
    this.readingText.textContent = `${this.game.active ? '正在聽' : '桌上是'}${state.title ? `《${state.title}》` : '還沒取名的一團'}（和${this.partners(state)}）`
    this.putBack.disabled = this.game.busy
    this.putBack.title = this.game.busy ? '她們還在接著玩，先停筆才能放回記錄'
      : `把這一團放回跑團記錄，${character.name}回到等你點故事的樣子；聽到哪裡會記著`
  }

  private partners({ guest, second }: { guest: string, second?: string }) {
    return (second ? [guest, second] : [guest]).map(id => characters.find(c => c.id === id)?.name ?? id).join('、')
  }

  /** Every game that reached its ending, one folded line each; listening brings it back to the table. */
  private renderRecords() {
    const list = el('ul')
    this.fillRecords(list)
    redraw(this.logList, list)
  }

  private fillRecords(list: HTMLElement) {
    const state = this.game.table
    const guest = this.hooks.visitor()
    if (this.logCount.textContent !== String(this.entries.length))
      this.logCount.textContent = String(this.entries.length)
    // A game still being played holds the table: a record would have to push it off.
    const held = !!state && !state.logged
    this.logNote.textContent = held && this.entries.length ? '桌上的這一團還沒跑完。跑完或收掉以後，才能把之前的記錄叫回來聽。' : ''
    if (!this.entries.length) {
      list.append(el('li', 'panel-note', this.game.isTrio ? '還沒有跑團記錄。跑到結局的每一團都會自動留在這裡，連三個人的聲音一起，之後可以再聽。' : '還沒有跑團記錄。跑到結局的每一團都會自動留在這裡，連兩個人的聲音一起，之後可以再聽。'))
      return
    }
    for (const r of this.entries) {
      const li = el('li', `story${r.current ? ' current' : ''}${this.openEntries.has(r.id) ? '' : ' collapsed'}`)
      const head = el('div', 'head')
      head.setAttribute('role', 'button')
      head.tabIndex = 0
      const done = r.lines > 0 && r.heard >= r.lines
      const pct = done ? 100 : r.lines ? Math.round((r.heard / r.lines) * 100) : 0
      head.append(el('span', 'badge pair', `和${this.partners(r)}`), el('div', 't', r.title || '沒有取名的一團'),
        el('span', 'state', r.writing ? '還在跑' : r.current && this.game.active ? '正在聽'
          : r.resting ? (done ? `第 ${r.episode} 集聽完了` : pct ? `第 ${r.episode} 集 · 聽到 ${pct}%` : `第 ${r.episode} 集結束`)
            : !r.finished ? '接著玩到一半' : done ? '聽完了' : pct ? `聽到 ${pct}%` : '還沒聽'))
      const fold = () => {
        const open = li.classList.toggle('collapsed') === false
        head.setAttribute('aria-expanded', String(open))
        open ? this.openEntries.add(r.id) : this.openEntries.delete(r.id)
      }
      head.setAttribute('aria-expanded', String(this.openEntries.has(r.id)))
      head.onclick = fold
      head.onkeydown = (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          fold()
        }
      }
      const body = el('div', 'body')
      const meta = el('div', 'meta')
      for (const text of [r.created, r.investigator ? `探索者：${r.investigator}（${r.occupation}）` : '',
        r.investigator2 ? `探索者：${r.investigator2}（${r.occupation2 ?? ''}）` : '', r.outcome ? `結局：${r.outcome}` : '',
        r.episode > 1 || r.resting ? `${r.resting ? '目前' : '共'} ${r.episode} 集` : '', `行動 ${r.moves} 次`, r.credit ? `劇本作者 ${r.credit.author}` : '', r.current ? '現在在桌上' : ''].filter(Boolean))
        meta.append(el('span', '', text))
      for (const recap of r.recaps ?? []) body.append(el('p', 'trpg-note trpg-recap', `第 ${recap.episode} 集前情提要
${recap.text}`))
      const actions = el('div', 'actions')
      if (this.deleting === r.id) {
        body.append(el('p', 'trpg-note', this.game.isTrio ? '這一團的記錄和三個人錄好的語音會一起刪掉，刪了就找不回來。' : '這一團的記錄和兩個人錄好的語音會一起刪掉，刪了就找不回來。'))
        textButton(actions, '確定刪除', false, () => void this.forget(r.id)).classList.add('danger')
        textButton(actions, '取消', false, () => { this.deleting = ''; this.renderRecords() })
      }
      else {
        // Another guest in the room: this game's player would have to stand where she is.
        const taken = !!this.hooks.visiting() && guest?.id !== r.guest
        const blocked = taken || (held && !r.current)
        const resumable = r.heard > 0 && !done
        const listen = (from?: number) => this.hooks.listen(() => this.game.openRecord(r.id, from).catch(e => this.fail(e)))
        // The one being listened to right now is put back from the line at the top of the tab.
        if (!(r.current && this.game.active)) {
          // A three-person game put back in the middle of an episode is waiting for the listener's
          // move: it comes back to the table at that move, not at its first line.
          const midway = this.game.isParty && !r.finished && !r.resting && done
          const play = textButton(actions, midway ? '接著玩' : resumable ? '繼續聽' : done ? '從頭再聽' : '開始聽', true,
            () => listen(midway ? r.lines : resumable ? undefined : 0), blocked)
          if (blocked)
            play.title = taken ? `${this.hooks.visiting()}在房間裡，請她回去以後才能聽這一團。` : '桌上的這一團還沒跑完。'
          else if (midway)
            play.title = '把這一團叫回桌上，從輪到你行動的地方接著玩'
          if (resumable || midway)
            textButton(actions, '從頭聽', false, () => listen(0), blocked)
        }
        if (r.credit?.url) {
          const link = el('a', 'text-btn', originLabel(r.credit.url))
          link.href = r.credit.url
          link.target = '_blank'
          link.rel = 'noopener'
          actions.append(link)
        }
        const del = textButton(actions, '刪除', false, () => { this.deleting = r.id; this.renderRecords() }, r.writing)
        if (r.writing) del.title = '她們還在跑這一團，先停筆再刪除。'
      }
      body.append(meta, actions)
      // A game of several episodes can be listened to from any of them.
      if (r.episodes.length > 1 && this.deleting !== r.id && !(r.current && this.game.active)) {
        const taken = !!this.hooks.visiting() && guest?.id !== r.guest
        const from = el('div', 'actions trpg-more')
        from.append(el('span', 'trpg-label', '從哪一集聽'))
        for (const e of r.episodes)
          textButton(from, `第 ${e.episode} 集`, false, () => this.hooks.listen(() => this.game.openRecord(r.id, e.line).catch(err => this.fail(err))), taken || (held && !r.current))
        body.append(from)
      }
      li.append(head, body)
      list.append(li)
    }
  }

  newSetup() {
    this.setup = true
    this.note = ''
    this.render()
  }

  private fail(e: unknown) {
    this.note = String((e as Error).message ?? e)
    this.render()
  }

  private chips<T extends string>(items: [T, string][], picked: T, pick: (item: T) => void) {
    const box = el('div', 'starters')
    for (const [value, label] of items)
      textButton(box, label, false, () => { pick(value); this.render() }).setAttribute('aria-pressed', String(value === picked))
    return box
  }

  /** The keeper's picks as buttons, for the listener to choose from. */
  pickButtons(parent: HTMLElement, done?: () => void) {
    const state = this.game.table
    if (!state) return
    const run = (body: { novel?: string, more?: boolean }) => {
      done?.()
      this.hooks.listen(() => this.game.choose(body).catch(e => this.fail(e)))
    }
    state.picks.forEach((p, n) => {
      const b = textButton(parent, `${'①②③④'[n] ?? n + 1} 《${p.title.slice(0, 30)}》`, n === 0, () => run({ novel: p.id }))
      b.lang = 'ja'
      b.title = `${playerCount(p.players)}・${p.author}・${p.chars.toLocaleString()} 字${p.bookmarks ? `・收藏 ${p.bookmarks}` : ''}\n${p.summary.slice(0, 200)}`
    })
    textButton(parent, '換一批', false, () => run({ more: true }))
  }

  render() {
    // Drawn aside and put in only when it differs: the tab is asked to render far more often than it changes.
    const card = el('div')
    // After the single-player sections: the tables first, then their records in the same order.
    const tab = this.tab
    const rank = (node: Element | null) => node instanceof HTMLElement && node.dataset.trpgRank ? Number(node.dataset.trpgRank) : -1
    const place = (section: HTMLElement, at: number) => {
      if (section.dataset.trpgRank !== String(at)) section.dataset.trpgRank = String(at)
      const next = section.nextElementSibling
      if (section.parentElement === tab && (!next || rank(next) > at)) return
      tab.insertBefore(section, [...tab.children].find(node => node !== section && rank(node) > at) ?? null)
    }
    const order = this.game.isTrio ? 2 : this.game.isParty ? 3 : 1
    place(this.group, order)
    place(this.log, order + 3)
    // Each table keeps its line at the top.
    const above = this.reading.previousElementSibling
    if (this.reading.parentElement !== tab || (above && !above.classList.contains('shelf-reading')))
      tab.prepend(this.reading)
    this.renderReading()
    // What the server has may be ahead of this page: turns written while nobody was listening.
    if (!this.game.active && Date.now() - this.fetched > 3000) {
      this.fetched = Date.now()
      void this.game.refresh()
    }
    const state = this.game.table
    const guest = this.hooks.visitor()
    const seen = `${state?.id}|${state?.status}|${state?.stage}|${state?.logged}`
    if (seen !== this.logSeen || Date.now() - this.logFetched > 5000) {
      this.logSeen = seen
      this.logFetched = Date.now()
      void this.loadRecords()
    }
    else {
      this.renderRecords()
    }
    // Folded, the section still says whether there is anything in it.
    this.groupState.textContent = state ? STATUS[state.status] : guest ? `${guest.name}在房間` : ''
    this.groupState.style.display = this.groupState.textContent ? '' : 'none'
    card.append(el('p', '', this.game.isTrio ? `${character.name}當主持人，來訪的客人和你再點的一位各扮演一位探索者，三個人自己把一團跑完，結束後聊聊感想。每一輪客人先行動，第二位看了再行動；骰子由播放器擲，你在旁邊聽。第二位只為這一桌過來，收桌就回去。只收寫給兩位探索者的劇本。` : this.game.isParty ? `${character.name}當主持人，你和來訪的客人各扮演一位探索者，三個人一起跑一團。每一輪客人先說她要做什麼，再換你；骰子由播放器擲。只收寫給兩位探索者的劇本。` : `來訪的客人當探索者，${character.name}當主持人，兩個人自己把一團跑完，結束後聊聊感想。骰子由播放器擲，你在旁邊聽。長的劇本分成幾集，一集停下來以後按「下一集」接著玩。`))
    const actions = el('div', 'actions')
    if (!state || this.setup) {
      this.renderSetup(card, actions, guest)
    }
    else {
      const sheet = state.sheet
      const where = state.stage === 'play' ? ` · 第 ${state.episode} 集 · 第 ${Math.max(1, state.moves)}／約 ${state.planned} 回合`
        : state.stage === 'recess' ? ` · 第 ${state.episode} 集` : state.stage === 'talk' ? ' · 感想' : ''
      card.append(el('p', 'mode-status', `${state.title ? `《${state.title}》` : '還沒取名的一團'} · 和${this.partners(state)}${where} · ${STATUS[state.status]}`
        + (state.logged ? ' · 已留在跑團記錄' : '') + (state.status === 'failed' && state.error ? `：${state.error}` : '')))
      for (const recap of state.recaps ?? []) card.append(el('p', 'trpg-note trpg-recap', `第 ${recap.episode} 集前情提要
${recap.text}`))
      if (sheet)
        card.append(el('p', 'trpg-note', `${this.game.isParty ? '她的探索者' : '探索者'}：${sheet.name}（${sheet.occupation}） HP ${sheet.hp}/${sheet.hp_max}・SAN ${sheet.san}/${sheet.san_max}${state.user_sheet ? `　你的探索者：${state.user_sheet.name || '探索者'}（${state.user_sheet.occupation}） HP ${state.user_sheet.hp}/${state.user_sheet.hp_max}・SAN ${state.user_sheet.san}/${state.user_sheet.san_max}` : ''}${state.outcome ? `・結局：${state.outcome}` : ''}`))
      const secondSheet = state.second_sheet
      if (secondSheet)
        card.append(el('p', 'trpg-note', `探索者：${secondSheet.name}（${secondSheet.occupation}） HP ${secondSheet.hp}/${secondSheet.hp_max}・SAN ${secondSheet.san}/${secondSheet.san_max}`))
      // Another guest in the room: this game's player would have to stand where she is.
      const taken = !!this.hooks.visiting() && guest?.id !== state.guest
      const lines = this.game.lines.length
      const more = this.game.unheard || this.game.busy
      // A game in the records has one way out, 放回記錄 at the top of the tab; 先不聽了 is for one still being played.
      const kept = state.logged && !this.game.busy
      if (this.game.active) {
        if (!kept) {
          // At the three-person table the listener is a player: leaving is the only pause there is,
          // since the game waits for them every round anyway.
          textButton(actions, this.game.isParty ? '先離開這一桌' : '先不聽了', false, () => {
            if (this.game.isTrio) void this.game.release()
            else this.game.interrupt()
          }).title = this.game.isParty
            ? '先不玩了，這一團留在桌上；她們說完這一則就會停下來等你，之後按「繼續聽」回來'
            : '只是不聽了，她們會繼續把這一團寫下去；之後按「繼續聽」從這裡接著聽'
        }
      }
      else if (lines || this.game.busy)
        textButton(actions, more ? (state.heard ? '繼續聽' : '開始聽') : '從頭再聽', true, () => this.hooks.listen(() => this.game.play(more || (this.game.isParty && state.status === 'waiting') ? state.heard : 0)), taken)
      if (state.heard && more && !this.game.active)
        textButton(actions, '從頭聽', false, () => this.hooks.listen(() => this.game.play(0)), taken)
      if (this.game.busy) {
        if (!this.game.isParty)
          textButton(actions, '先停筆', false, () => void this.game.stopWriting().catch(e => this.fail(e))).title = '請她們先別往下寫；已經寫好的照樣可以聽，之後按「接著跑」繼續'
      }
      else if (state.resumable)
        textButton(actions, '接著跑', false, () => this.hooks.listen(() => this.game.resume().catch(e => this.fail(e))), taken)
      else if (state.continuable)
        textButton(actions, `下一集（第 ${state.episode + 1} 集）`, !more, () => this.hooks.listen(() => this.game.next().catch(e => this.fail(e))), taken)
          .title = this.game.isTrio ? '從這一集停下的地方接著玩，同樣的兩位探索者，HP 與 SAN 照舊' : '從這一集停下的地方接著玩，同一位探索者，HP 與 SAN 照舊'
      if (state.credit?.url) {
        const link = el('a', 'text-btn', originLabel(state.credit.url))
        link.href = state.credit.url
        link.target = '_blank'
        link.rel = 'noopener'
        actions.append(link)
      }
      card.append(actions)
      if (state.status === 'choosing' && !this.game.unheard) {
        card.append(el('p', 'shelf-label', `${character.name}挑了這幾本，要玩哪一本？`))
        const picks = el('div', 'actions')
        this.pickButtons(picks)
        card.append(picks)
      }
      if (state.extendable && !this.game.isTrio) {
        const more = el('div', 'actions trpg-more')
        more.append(el('span', 'trpg-label', '接著玩'))
        extendButtons(more, this.game, length => this.hooks.listen(() => this.game.resume(length).catch(e => this.fail(e))), taken)
        card.append(more)
      }
      const fresh = el('div', 'actions')
      if (!this.game.isParty) textButton(fresh, '開新的一團', false, () => this.newSetup(), this.game.busy)
      if (!state.logged)
        textButton(fresh, '收掉這一團', false, () => void this.game.discard().catch(e => this.fail(e)), this.game.busy).title = '還沒跑到結局的一團不會留在跑團記錄'
      card.append(fresh)
      if (taken)
        card.append(el('p', 'mode-status', `${this.hooks.visiting()}在房間裡。請她回去以後，才能接著聽這一團。`))
    }
    if (!state || this.setup) card.append(actions)
    if (this.note) card.append(el('p', 'mode-status', this.note))
    redraw(this.card, card)
  }

  private renderSetup(card: HTMLElement, actions: HTMLElement, guest?: Character) {
    // Nobody to play with: the choices wait until a guest is in the room.
    if (!guest) {
      const waiting = this.hooks.visiting()
      card.append(el('p', 'mode-status', waiting ? `${waiting}還在路上，等她進房間就能開團。`
        : '先用控制列的邀請按鈕（I）請一位客人來，她到了這裡就會出現開團的選項。'))
      if (this.game.table)
        textButton(actions, '取消', false, () => { this.setup = false; this.render() })
      return
    }
    if (this.game.isTrio) {
      const options = characters.filter(c => c.id !== character.id && c.id !== guest.id)
      if (!options.some(c => c.id === this.second)) this.second = ''
      card.append(el('p', 'shelf-label', '再請誰來當第二位玩家'))
      card.append(this.chips(options.map(c => [c.id, c.name]), this.second, id => { this.second = id }))
      if (!options.length) card.append(el('p', 'trpg-note', '沒有其他人可以請了。'))
    }
    const playersReady = !this.game.isTrio || !!this.second
    if (this.game.isParty) {
      card.append(el('p', 'shelf-label', '你的探索者'))
      card.append(this.chips(this.game.occupations.map(o => [o, o]), this.occupation, o => { this.occupation = o }))
      const input = el('input', 'trpg-input')
      input.placeholder = '探索者名字（可不填）'
      input.maxLength = 12
      input.value = this.name
      input.oninput = () => { this.name = input.value }
      input.onkeydown = e => e.stopPropagation()
      card.append(input)
    }
    card.append(el('p', 'shelf-label', '劇本'))
    card.append(this.chips<Source>([['scout', `${character.name}上 pixiv 找`], ['saved', '保存的劇本'], ['original', `${character.name}寫新的`], ['pixiv', '貼 pixiv 網址']],
      this.source, (s) => { this.source = s }))
    let ready = true
    if (this.source === 'scout') {
      card.append(el('p', 'trpg-note', `${character.name}照她的口味挑三本說給大家聽，再由誰來選？`))
      card.append(this.chips<'guest' | 'user'>([['guest', guest ? `讓${guest.name}選` : '讓客人選'], ['user', '我來選']], this.chooser, (c) => { this.chooser = c }))
    }
    else if (this.source === 'saved') {
      const kept = this.game.kept
      if (!kept.some(k => k.id === this.saved && !k.disabled)) this.saved = kept.find(k => !k.disabled)?.id ?? ''
      if (!kept.length) {
        card.append(el('p', 'trpg-note', '還沒有保存的劇本。玩過的劇本會自動留下來。'))
        ready = false
      }
      else {
        const select = el('select', 'trpg-input')
        for (const k of kept) {
          const option = el('option', '', `${sourceLabel(k.source)}｜${k.title}｜${playerCount(k.players)}${k.reason ? `｜${k.reason}` : ''}`)
          option.disabled = !!k.disabled
          option.title = k.reason ?? ''
          option.value = k.id
          option.selected = k.id === this.saved
          select.append(option)
        }
        ready = !!this.saved
        select.onchange = () => { this.saved = select.value; this.render() }
        card.append(select)
      }
    }
    else {
      const input = el('input', 'trpg-input')
      const own = this.source === 'original'
      input.placeholder = own ? `題材（60 字以內，不填就由${character.name}決定）` : 'pixiv 小說的網址或編號'
      input.maxLength = own ? 60 : 120
      input.value = own ? this.theme : this.novel
      input.oninput = () => {
        if (own) this.theme = input.value
        else { this.novel = input.value; go.disabled = !playersReady || !this.novel.trim() }
      }
      input.onkeydown = e => e.stopPropagation()
      card.append(input)
      ready = own || !!this.novel.trim()
    }

    card.append(el('p', 'shelf-label', '一集的長度'))
    const lengths = Object.entries(this.game.lengths).map(([key, moves]) => [key, `${LENGTH_LABEL[key] ?? key}（約 ${moves} 回合）`] as [string, string])
    if (lengths.length && !(this.length in this.game.lengths)) this.length = 'medium'
    card.append(this.chips(lengths, this.length, (l) => {
      this.length = l
      try { localStorage.setItem(this.lengthKey, l) }
      catch {}
    }))
    card.append(el('p', 'trpg-note', '回合數到了會停在一個段落，之後按「下一集」接著玩；劇本快走完時這一集會多玩幾回合直接到結局。'))

    const go = textButton(actions, this.game.isTrio ? (this.second ? `請${character.name}帶${guest.name}和${characters.find(c => c.id === this.second)?.name ?? ''}開始跑團` : '先選第二位玩家') : `請${guest.name}和${character.name}開始跑團`, true, () => {
      this.hooks.listen(async () => {
        try {
          const setup = { guest: guest.id, source: this.source, chooser: this.chooser, length: this.length }
          await this.game.open(this.game.isTrio ? {
            ...setup, second: this.second,
            ...(this.source === 'saved' ? { scenario: this.saved } : {}),
            ...(this.source === 'pixiv' ? { novel: this.novel.trim() } : {}),
            ...(this.source === 'original' && this.theme.trim() ? { theme: this.theme.trim() } : {}),
          } : { ...setup, scenario: this.saved, theme: this.theme.trim(), novel: this.novel.trim(), occupation: this.occupation, name: this.name })
          this.setup = false
          this.note = ''
        }
        catch (e) { this.fail(e) }
      })
    }, !playersReady || !ready)
    go.title = '桌上原本的那一團跑到結局的話會留在跑團記錄，還沒跑完的會收掉'
    if (this.game.table)
      textButton(actions, '取消', false, () => { this.setup = false; this.render() })
  }
}
