import { jsonBody, request } from './api'
import { originLabel, playerCount, sourceLabel } from './scenario'
import type { ScenarioSeats } from './scenario'
import { character } from './character'
import type { ChatPanel } from './chat'
import { chatThumbnail } from './chat-image'
import { textButton } from './dom'
import { addReview } from './shelf'
import type { SpokenLine } from './talk'

/**
 * 單人跑團: she keeps a scenario for one player. The game itself is played in the dock like any
 * chat; this is the shelf tab where a game is set up: a scenario kept from an earlier game, her
 * own on a theme, or one read from a pixiv novel. The server holds the scenario, the sheet and
 * the dice.
 */
export interface TrpgSkill { name: string, value: number }
export interface TrpgGame {
  status: 'preparing' | 'playing' | 'ended'
  title: string | null
  source: 'original' | 'pixiv' | 'file' | 'cowrite'
  credit: { author: string, url: string } | null
  turns: number
  /** The kept scenario this game is played from. */
  kept?: string | null
  sheet: { name: string, occupation: string, hp: number, hp_max: number, san: number, san_max: number, skills: TrpgSkill[] }
  /** The roll she asked for and is waiting on. */
  pending: { kind: 'skill' | 'san', label: string, target: number } | null
  last?: string
}
/** A scenario kept on the shelf after it was played; its text never leaves the server. */
interface KeptScenario extends ScenarioSeats {
  id: string
  title: string
  source: 'original' | 'pixiv' | 'file' | 'cowrite'
  credit: { author: string, url: string } | null
  theme: string
  created: string
  plays: number
  finished: number
  last?: { at: string, outcome: string } | null
  chars: number
  review?: { stars: number, text: string } | null
  current: boolean
}
interface Occupation { name: string, hp: number, san: number, skills: string[] }
interface Options {
  game: TrpgGame | null
  kept: KeptScenario[]
  themes: string[]
  occupations: Occupation[]
  searches: { label: string, word: string }[]
  max_chars: number
}
interface PixivWork extends ScenarioSeats {
  id: string
  title: string
  author: string
  chars: number
  bookmarks: number | null
  tags: string[]
  summary: string
  date: string
  too_long: boolean
  url: string
}
interface PixivPage { word: string, page: number, total: number, items: PixivWork[] }

const DECIDE = `${character.name}決定`
const GROUPS_KEY = 'ai-trpg-groups'
type Group = 'solo' | 'kept' | 'own' | 'pixiv'

/** Which sections of the tab are unfolded: the single-player game and, inside it, only the kept
 *  scenarios, until the listener says otherwise. */
function groupsOpen(): Record<Group, boolean> {
  const open = { solo: true, kept: true, own: false, pixiv: false }
  try {
    return { ...open, ...JSON.parse(localStorage.getItem(GROUPS_KEY) ?? '{}') }
  }
  catch {
    return open
  }
}
const el = <K extends keyof HTMLElementTagNameMap>(tag: K, className = '', text = '') => {
  const node = document.createElement(tag)
  if (className)
    node.className = className
  if (text)
    node.textContent = text
  return node
}

export class TrpgPanel {
  private options?: Options
  private theme = DECIDE
  private occupation = ''
  private built = false
  private results?: PixivPage
  private word = ''
  private searching = false
  private starting = false
  private readonly status = el('p', 'mode-status')
  private readonly actions = el('div', 'actions')
  private readonly themes = el('div', 'starters')
  private readonly ownTheme = el('input', 'trpg-input')
  private readonly jobs = el('div', 'starters')
  private readonly jobNote = el('p', 'trpg-note')
  private readonly name = el('input', 'trpg-input')
  private readonly startOriginal = el('button', 'text-btn primary')
  private readonly askPicks = el('button', 'text-btn primary')
  private readonly searches = el('div', 'starters')
  private readonly query = el('input', 'trpg-input')
  private readonly list = el('div', 'trpg-results')
  private readonly note = el('p', 'trpg-note')
  private readonly kept = el('ul', 'shelf-list')
  private readonly keptCount = el('span', 'count')
  /** Kept scenarios the listener unfolded, and the one waiting for 確定刪除. */
  private openCards = new Set<string>()
  private deleting = ''
  /** What the kept list was last drawn for; a change at the table redraws it. */
  private seen = ''

  /** `play` closes the shelf and opens the 跑團 dock. */
  constructor(private root: HTMLElement, private chat: ChatPanel, private play: () => void) {}

  /** Called whenever the shelf tab is shown or a conversation changed. */
  render() {
    if (!this.built) {
      this.built = true
      this.build()
      void this.load()
    }
    this.renderStatus()
    const game = this.chat.game
    const now = `${game?.status}|${game?.kept}|${game?.title}`
    if (this.options && now !== this.seen)
      void this.refreshKept()
    this.seen = now
  }

  /** The kept scenarios again: a game started, ended, or one was rated or removed. */
  private async refreshKept() {
    try {
      const data = await fetch('/api/trpg').then(r => r.json()) as Options
      if (this.options)
        this.options.kept = data.kept
      this.renderKept()
    }
    catch { /* the list stays as it was */ }
  }

  private async load() {
    try {
      this.options = await fetch('/api/trpg').then(r => r.json()) as Options
    }
    catch {
      this.note.textContent = '連不上故事伺服器。'
      return
    }
    this.occupation ||= this.options.occupations[0]?.name ?? ''
    this.renderThemes()
    this.renderJobs()
    this.searches.replaceChildren()
    for (const s of this.options.searches)
      textButton(this.searches, s.label, false, () => void this.search(s.word))
    this.renderKept()
    this.renderStatus()
  }

  private build() {
    const label = (text: string) => el('p', 'shelf-label', text)
    const rules = el('ol', 'rules')
    for (const text of [`${character.name}當主持人，描述場面、扮演所有登場人物`, '你扮演一位探索者，說他要做什麼、說什麼',
      '事情可能失敗時她會要你擲骰，骰子由播放器擲，結果算數', 'HP 或 SAN 歸零、或走到結局，這一團就結束'])
      rules.append(el('li', '', text))
    this.ownTheme.maxLength = 60
    this.ownTheme.placeholder = '或自己寫題材（60 字以內）'
    this.ownTheme.oninput = () => this.renderThemes()
    this.name.maxLength = 12
    this.name.placeholder = '探索者的名字（可不填）'
    this.startOriginal.type = 'button'
    this.startOriginal.onclick = () => void this.start({ source: 'original', theme: this.ownTheme.value.trim() || (this.theme === DECIDE ? '' : this.theme) })
    const refresh = textButton(el('div'), '換一批題材', false, () => void this.load())
    refresh.classList.add('tool')

    this.askPicks.type = 'button'
    this.askPicks.onclick = () => void this.recommend()
    this.query.placeholder = 'pixiv 標籤，或貼上 pixiv 小說的網址'
    this.query.onkeydown = (e) => {
      if (e.key === 'Enter' && !e.isComposing)
        void this.search(this.query.value)
      e.stopPropagation()
    }
    const row = el('div', 'trpg-search')
    row.append(this.query)
    textButton(row, '搜尋', false, () => void this.search(this.query.value))

    const how = el('details', 'trpg-how')
    how.append(el('summary', '', '怎麼玩'), rules)
    this.root.replaceChildren(
      el('p', '', `和${character.name}兩個人玩一場桌上角色扮演。劇本只有她看得到。`),
      how, this.status, this.actions,
      label('你的探索者'), this.jobs, this.jobNote, this.name,
    )
    // Below the card, folded like the bookshelf: scenarios kept from earlier games, then the two
    // ways to get a new one.
    const open = groupsOpen()
    const group = (key: Group, title: string, ...body: (HTMLElement | string)[]) => {
      const g = el('details', 'shelf-group trpg-group')
      g.open = open[key]
      g.ontoggle = () => {
        try {
          localStorage.setItem(GROUPS_KEY, JSON.stringify({ ...groupsOpen(), [key]: g.open }))
        }
        catch {}
      }
      const summary = el('summary', '', title)
      if (key === 'kept')
        summary.append(this.keptCount)
      const inner = el('div', 'trpg-body')
      inner.append(...body)
      g.append(summary, inner)
      return g
    }
    // The whole single-player game folds as one section, with its card and those three inside.
    const tab = this.root.parentElement!
    tab.prepend(group('solo', '單人跑團', this.root,
      group('kept', '保存的劇本', this.kept),
      group('own', `請${character.name}寫新劇本`, this.themes, this.ownTheme, refresh, this.startOriginal),
      group('pixiv', '用 pixiv 上的劇本',
        el('p', 'trpg-note', `讓${character.name}照她的口味挑三本，說給你聽，你再選一本。`), this.askPicks,
        label('或自己找'), this.searches, row, this.note, this.list),
    ))
    for (const input of [this.ownTheme, this.name])
      input.addEventListener('keydown', e => e.stopPropagation())
  }

  private chips(box: HTMLElement, items: string[], picked: string, pick: (item: string) => void) {
    box.replaceChildren()
    for (const item of items)
      textButton(box, item, false, () => pick(item)).setAttribute('aria-pressed', String(item === picked))
  }

  private renderThemes() {
    const typed = !!this.ownTheme.value.trim()
    this.chips(this.themes, [...(this.options?.themes ?? []), DECIDE], typed ? '' : this.theme, (theme) => {
      this.theme = theme
      this.ownTheme.value = ''
      this.renderThemes()
    })
  }

  private renderJobs() {
    const jobs = this.options?.occupations ?? []
    this.chips(this.jobs, jobs.map(j => j.name), this.occupation, (name) => {
      this.occupation = name
      this.renderJobs()
    })
    const job = jobs.find(j => j.name === this.occupation)
    this.jobNote.textContent = job ? `HP ${job.hp}・SAN ${job.san}・擅長：${job.skills.join('、')}` : ''
  }

  private renderStatus() {
    const game = this.chat.game
    const busy = this.chat.info('trpg').busy || this.starting
    this.status.textContent = !game ? ''
      : game.status === 'preparing' ? `${character.name}正在準備劇本…`
        : `${game.status === 'ended' ? '已結束' : '進行中'}：${game.title ? `《${game.title}》` : '還沒取名的一團'}`
          + ` · ${game.sheet.name}（${game.sheet.occupation}） · 第 ${game.turns} 回合`
          + (game.credit ? ` · 劇本作者 ${game.credit.author}` : '')
    // Drawn aside and put in only when it differs: this runs far more often than the game changes.
    const actions = el('div')
    if (game) {
      textButton(actions, game.status === 'ended' ? '回去聊聊這一團' : '回到這一團', true, () => this.play())
      textButton(actions, '收掉這一團', false, () => void this.chat.reset('trpg'), busy)
      if (game.credit?.url) {
        const link = el('a', 'text-btn', originLabel(game.credit.url))
        link.href = game.credit.url
        link.target = '_blank'
        link.rel = 'noopener'
        actions.append(link)
      }
    }
    if (actions.innerHTML !== this.actions.innerHTML)
      this.actions.replaceChildren(...actions.childNodes)
    this.startOriginal.textContent = game ? '收掉目前這一團，用原創劇本開新的' : '用原創劇本開團'
    this.startOriginal.disabled = busy || !this.options
    const playing = !!game && game.status !== 'ended'
    this.askPicks.textContent = playing ? `先收掉這一團，才能請${character.name}挑` : `請${character.name}挑幾本`
    this.askPicks.disabled = busy || playing || !this.options
    for (const b of this.root.parentElement!.querySelectorAll<HTMLButtonElement>('button[data-start]'))
      b.disabled = busy || b.dataset.blocked === 'true'
  }

  /** Scenarios kept from earlier games, one folded line each like the books on the shelf. */
  private renderKept() {
    const kept = this.options?.kept ?? []
    this.keptCount.textContent = String(kept.length)
    this.kept.replaceChildren()
    if (!kept.length) {
      this.kept.append(el('li', 'panel-note', '還沒有保存的劇本。玩過的劇本會自動留在這裡，可以再玩一次。'))
      return
    }
    for (const s of kept) {
      const li = el('li', `story${s.current ? ' current' : ''}${this.openCards.has(s.id) ? '' : ' collapsed'}`)
      const head = el('div', 'head')
      head.setAttribute('role', 'button')
      head.tabIndex = 0
      const title = el('div', 't', s.title)
      if (s.source !== 'original' && s.source !== 'cowrite')
        title.lang = 'ja'
      const rated = el('span', 'rated')
      rated.hidden = true
      head.append(el('span', `badge ${s.source}`, sourceLabel(s.source)), title, rated,
        el('span', 'state', s.current ? '進行中' : s.finished ? `玩完 ${s.finished} 次` : '還沒玩完'))
      const fold = () => {
        const open = li.classList.toggle('collapsed') === false
        head.setAttribute('aria-expanded', String(open))
        open ? this.openCards.add(s.id) : this.openCards.delete(s.id)
      }
      head.setAttribute('aria-expanded', String(this.openCards.has(s.id)))
      head.onclick = fold
      head.onkeydown = (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          fold()
        }
      }
      const body = el('div', 'body')
      const meta = el('div', 'meta')
      for (const text of [s.credit ? `作者 ${s.credit.author}` : `${character.name}寫的`, s.theme ? `題材：${s.theme}` : '',
        playerCount(s.players), s.reason ?? '', s.source === 'cowrite' ? '一起寫過的人物只能當主持人' : '', `${s.chars.toLocaleString()} 字`, `開過 ${s.plays} 團`,
        s.last ? `上次玩完 ${s.last.at}${s.last.outcome ? `：${s.last.outcome}` : ''}` : ''].filter(Boolean))
        meta.append(el('span', '', text))
      const actions = el('div', 'actions')
      if (this.deleting === s.id) {
        const sure = textButton(actions, '確定刪除', false, () => void this.forget(s.id))
        sure.classList.add('danger')
        textButton(actions, '取消', false, () => {
          this.deleting = ''
          this.renderKept()
        })
      }
      else {
        const playing = !!this.chat.game && this.chat.game.status !== 'ended'
        const start = textButton(actions, s.current ? '回到這一團' : playing ? '收掉目前這一團，改玩這份' : s.plays ? '再玩一次' : '用這份劇本開團', true,
          () => s.current ? this.play() : void this.start({ source: 'saved', scenario: s.id }))
        if (!s.current)
          start.dataset.start = s.id
        start.dataset.blocked = String(!!s.disabled)
        start.disabled = !!s.disabled
        start.title = s.reason ?? ''
        if (s.credit?.url) {
          const link = el('a', 'text-btn', originLabel(s.credit.url))
          link.href = s.credit.url
          link.target = '_blank'
          link.rel = 'noopener'
          actions.append(link)
        }
        textButton(actions, '刪除', false, () => {
          this.deleting = s.id
          this.renderKept()
        })
      }
      body.append(meta, actions)
      li.append(head, body)
      addReview(li, s, `/api/trpg/scenarios/${encodeURIComponent(s.id)}/review`,
        `寫幾句對這份劇本的感想，${character.name}下次挑劇本、寫劇本時會看到`)
      this.kept.append(li)
    }
    this.renderStatus()
  }

  private async forget(id: string) {
    this.deleting = ''
    await fetch(`/api/trpg/scenarios/${encodeURIComponent(id)}`, { method: 'DELETE' }).catch(() => {})
    await this.refreshKept()
  }

  private async start(body: Record<string, string>) {
    if (this.starting || !this.occupation)
      return
    this.starting = true
    this.renderStatus()
    const res = await fetch('/api/trpg/start', jsonBody({ ...body, occupation: this.occupation, name: this.name.value.trim() })).then(r => r.json()).catch(() => ({ ok: false, reason: 'offline' }))
    this.starting = false
    if (res.ok) {
      this.play()
      return
    }
    this.note.textContent = res.detail?.message ?? res.detail ?? res.message
      ?? (res.reason === 'busy' ? `${character.name}還在忙上一件事，等她一下。` : res.reason === 'offline' ? '連不上故事伺服器。' : '這一團開不起來。')
    this.renderStatus()
  }

  /** She looks through pixiv herself and offers a few; the offer is made out loud in the dock. */
  private async recommend() {
    if (this.starting || !this.occupation)
      return
    this.starting = true
    this.renderStatus()
    const res = await fetch('/api/trpg/recommend', jsonBody({ occupation: this.occupation, name: this.name.value.trim() })).then(r => r.json()).catch(() => ({ ok: false, reason: 'offline' }))
    this.starting = false
    if (res.ok) {
      this.play()
      return
    }
    this.note.textContent = res.detail?.message ?? res.detail ?? res.message
      ?? (res.reason === 'busy' ? `${character.name}還在忙上一件事，等她一下。` : res.reason === 'offline' ? '連不上故事伺服器。' : '現在沒辦法挑劇本。')
    this.renderStatus()
  }

  private async search(word: string, page = 1) {
    word = word.trim()
    if (!word || this.searching)
      return
    this.searching = true
    this.word = word
    this.query.value = word
    this.note.textContent = '搜尋中…'
    try {
      this.results = await request<PixivPage>(`/api/trpg/pixiv?q=${encodeURIComponent(word)}&p=${page}`, undefined, '搜尋失敗')
      this.note.textContent = this.results.items.length
        ? `共 ${this.results.total} 篇，第 ${this.results.page} 頁（新的在前）。使用條件以作者在作品頁寫的為準。`
        : '沒有找到全年齡的劇本，換個標籤試試。'
    }
    catch (e) {
      this.results = undefined
      this.note.textContent = String((e as Error).message ?? e)
    }
    this.searching = false
    this.renderResults()
  }

  private renderResults() {
    this.list.replaceChildren()
    const page = this.results
    if (!page)
      return
    for (const work of page.items) {
      const card = el('article', 'trpg-work')
      const title = el('h4', '', work.title)
      title.lang = 'ja'
      const meta = el('p', 'meta', [work.author, playerCount(work.players), work.reason ?? '', `${work.chars.toLocaleString()} 字`,
        work.bookmarks === null ? '' : `收藏 ${work.bookmarks.toLocaleString()}`, work.date].filter(Boolean).join(' · '))
      const tags = el('p', 'tags', work.tags.join('　'))
      tags.lang = 'ja'
      const summary = el('p', 'summary', work.summary)
      summary.lang = 'ja'
      const actions = el('div', 'actions')
      const start = textButton(actions, work.disabled ? work.reason ?? '人數不合' : work.too_long ? '太長，讀不完' : '用這本開團', !work.too_long,
        () => void this.start({ source: 'pixiv', novel: work.id }), work.too_long || work.disabled)
      start.dataset.blocked = String(!!work.disabled)
      start.title = work.reason ?? ''
      if (!work.too_long)
        start.dataset.start = work.id
      const link = el('a', 'text-btn', '在 pixiv 開啟')
      link.href = work.url
      link.target = '_blank'
      link.rel = 'noopener'
      actions.append(link)
      card.append(title, meta, tags, summary, actions)
      this.list.append(card)
    }
    if (page.total > page.page * page.items.length && page.items.length) {
      const more = el('div', 'actions')
      if (page.page > 1)
        textButton(more, '上一頁', false, () => void this.search(this.word, page.page - 1))
      textButton(more, '下一頁', false, () => void this.search(this.word, page.page + 1))
      this.list.append(more)
    }
    this.renderStatus()
  }
}

/** One turn of a voiced conversation: what you said, or what she said (with the lines she spoke). */
export interface TableEntry { who: 'user' | 'hinata', text: string, lines?: SpokenLine[], imageUrl?: string }

const SPEAKER = '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3A4.5 4.5 0 0 0 14 7.97v8.05A4.47 4.47 0 0 0 16.5 12z"/></svg>'

/**
 * The scroll-back of the voiced chats (閒聊, 聊書, 跑團), in the same place as a story's: the
 * box unrolls upward with everything said so far, your lines among hers. Each of her lines can be
 * heard again.
 */
export class TableLog {
  private readonly list: HTMLOListElement
  private drawn = -1
  /** Which conversation is drawn. */
  private key = ''

  constructor(private box: HTMLElement, private entries: () => { key: string, entries: TableEntry[] }, private replay: (line: SpokenLine) => void) {
    this.list = box.querySelector('#history ol')!
  }

  get open(): boolean {
    return this.box.classList.contains('table-log')
  }

  get atBottom(): boolean {
    const l = this.list
    return l.scrollTop + l.clientHeight >= l.scrollHeight - 2
  }

  show() {
    if (this.open)
      return
    this.box.classList.add('table-log')
    this.drawn = -1
    this.sync()
    this.list.scrollTop = this.list.scrollHeight
  }

  hide() {
    if (!this.open)
      return
    this.box.classList.remove('table-log')
    this.list.innerHTML = ''
  }

  scroll(dy: number) {
    this.list.scrollTop += dy
  }

  /** Redraw when something new was said or the conversation changed; stays at the newest line
   *  if it was there. */
  sync() {
    const { key, entries } = this.entries()
    if (!this.open || (key === this.key && entries.length === this.drawn))
      return
    const stick = this.drawn < 0 || key !== this.key || this.atBottom
    this.key = key
    const top = this.list.scrollTop
    this.drawn = entries.length
    this.list.innerHTML = ''
    for (const entry of entries) {
      if (entry.who === 'user') {
        const li = el('li', `line you${entry.text.startsWith('🎲') ? ' dice' : ''}`)
        const body = el('div')
        const text = el('p', 'zh', entry.text)
        if (entry.imageUrl) text.append(chatThumbnail(entry.imageUrl))
        body.append(el('small', '', '你'), text)
        li.append(body)
        this.list.append(li)
        continue
      }
      for (const line of entry.lines ?? []) {
        const li = el('li', 'line')
        const body = el('div')
        const ja = el('p', 'ja', line.ja)
        body.append(el('p', 'zh', line.zh), ja)
        const again = el('button', 'replay')
        again.type = 'button'
        again.title = '再聽一次'
        again.innerHTML = SPEAKER
        again.onclick = () => this.replay(line)
        li.append(body, again)
        this.list.append(li)
      }
      if (!entry.lines?.length && entry.text) {
        const li = el('li', 'line')
        const body = el('div')
        body.append(el('p', 'zh', entry.text))
        li.append(body)
        this.list.append(li)
      }
    }
    if (!this.list.childElementCount)
      this.list.append(el('li', 'note', '還沒有人說話。'))
    this.list.scrollTop = stick ? this.list.scrollHeight : top
  }
}
