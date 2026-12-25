import { DISCUSS_TEXT, discussionBooks, focusDiscussion } from './discuss'
import type { DiscussRange, DiscussScope } from './discuss'
import { character, characterPrefix } from './character'
import { loadWishes, wishButton } from './wishlist'
import { heldNote } from './held'
import { canAttachImage, chatImageUrl, chatSendBody, chatThumbnail, isChatImage, pastedChatImage } from './chat-image'
import type { ChatVision } from './chat-image'
import { attachMic, cancelMic } from './mic'
/**
 * Character-local conversations over one long-poll of /api/chat.
 *
 * Every mode is talked in the same place: the dock in the subtitle box, with the mode tabs on it.
 * The side panel on the left only shows the 對話紀錄 (full history) of the current mode.
 */
import type { ModeRules } from './activity'
import type { SpokenLine } from './talk'
import type { TableEntry, TrpgGame } from './trpg'

export type ChatMode = 'story' | 'talk' | 'discuss' | 'trpg'
export const CHAT_MODES: ChatMode[] = ['story', 'talk', 'discuss', 'trpg']
/** The modes she answers out loud in; these can be scrolled back in the subtitle box. */
export const VOICED_MODES: ChatMode[] = ['talk', 'discuss', 'trpg']

export interface BookCard {
  title: string
  /** Where it is from and how long: なろう・已完結・25話. */
  meta: string
  hook: string
  /** The work on なろう or カクヨム, kept when the book is put aside for later. */
  url?: string
  /** The one she would pick herself. */
  pick: boolean
}

export interface ChatEvent {
  id: number
  mode: ChatMode
  type: 'user' | 'hinata' | 'error' | 'status' | 'busy' | 'story' | 'library' | 'reset' | 'routing' | 'sheet' | 'fold'
  text?: string
  image?: string
  emotion?: string | null
  choices?: string[]
  /** 點故事: the books she offers, shown as cards. */
  books?: BookCard[]
  /** 撞書: said after her offer, about a book on it another character has told; the cards stay. */
  aside?: boolean
  lines?: SpokenLine[]
  title?: string
  /** On `status`: which of her working animations (search, write, read, record) goes with the line. */
  work?: string
  value?: boolean
  story?: string
  at?: string
  restored?: boolean
}

interface PollReply {
  snapshot: boolean
  events: ChatEvent[]
  cursor: number
  busy: Record<ChatMode, boolean>
  titles: Record<ChatMode, string | null>
  statuses?: Partial<Record<ChatMode, string>>
  routing?: { vision?: ChatVision }
  /** The 跑團 game on the table: the sheet, and the roll she is waiting for. */
  trpg?: TrpgGame | null
  ready: boolean
}

export interface ChatHooks {
  /**
   * The character said something without voice: show the expression (and the line when it's quiet).
   * Returns whether the line went into the subtitle box; if not, the dock shows it instead.
   */
  spoke: (text: string, emotion: string | null, mode: ChatMode) => boolean
  /** The character answered out loud (voiced chat). */
  voiced: (lines: SpokenLine[], mode: ChatMode) => void
  /** The listener sent something (shown in the subtitle box while she thinks). */
  userSaid: (text: string, mode: ChatMode, imageUrl?: string) => void
  /** The speaker button on one of her bubbles. */
  replay: (lines: SpokenLine[]) => void
  /** A story file was written or checked: refresh the shelf, offer to play it. */
  storyChanged: (id: string) => void
  play: (id: string, mode: ChatMode) => void
  /** The dock's 回顧 button: unroll what was said in this conversation so far. */
  lookBack: () => void
  /** 「開新的一團」: open the shelf card where a game is set up. */
  trpgSetup: () => void
  /** Any conversation changed (new message, busy, title, mode): the shelf may need a redraw. */
  changed: () => void
  /** 防誤觸: which tabs the room allows right now (`writing`: 點故事 is busy). */
  rules: (writing: boolean) => ModeRules
  /** The listener cleared a conversation (收掉這一團, 新對話…). */
  cleared: (mode: ChatMode) => void
}

export const MODE_INFO: Record<ChatMode, { tab: string, placeholder: string, reset: string, resetTip: string }> = {
  discuss: { tab: DISCUSS_TEXT.tab, placeholder: DISCUSS_TEXT.placeholder, reset: DISCUSS_TEXT.reset, resetTip: DISCUSS_TEXT.resetTip },
  story: { tab: '點故事', placeholder: `想聽什麼故事？跟${character.name}說…`, reset: '新對話', resetTip: '清空對話，重新開始' },
  talk: { tab: '閒聊', placeholder: `想跟${character.name}說什麼都可以…`, reset: '換個話題', resetTip: '清空閒聊，重新開始' },
  trpg: { tab: '跑團', placeholder: '你的探索者要做什麼？說什麼？', reset: '收掉這一團', resetTip: '把這一團收進存檔，桌面清空' },
}

const SPEAKER = '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3A4.5 4.5 0 0 0 14 7.97v8.05A4.47 4.47 0 0 0 16.5 12z"/></svg>'
const NEW_GAME = '開新的一團'

const $ = <T extends HTMLElement = HTMLElement>(sel: string) => document.querySelector(sel) as T

interface PendingImage {
  preview: string
  upload: AbortController
  id?: string
}

/** Story lengths offered in the dock (minutes); sent with every 點故事 message. */
const STORY_LENGTHS = [5, 15, 30, 60]
const LENGTH_KEY = 'ai-story-length'

function savedLength() {
  try {
    const n = Number(localStorage.getItem(LENGTH_KEY))
    return STORY_LENGTHS.includes(n) ? n : 60
  }
  catch {
    return 60
  }
}

export class ChatPanel {
  mode: ChatMode = 'story'
  private after = 0
  private busy: Record<ChatMode, boolean> = { story: false, talk: false, discuss: false, trpg: false }
  private titles: Record<ChatMode, string | null> = { story: null, talk: null, discuss: null, trpg: null }
  private statusText: Record<ChatMode, string> = { story: '', talk: '', discuss: '', trpg: '' }
  /** The working animation for what she is doing right now. */
  private workKey: Record<ChatMode, string> = { story: '', talk: '', discuss: '', trpg: '' }
  /** Working animations this character has no art for; the status line stands alone then. */
  private noWork = new Set<string>()
  private readonly work = $('#work-window')
  private unread = new Set<ChatMode>()
  private readonly logs = {} as Record<ChatMode, HTMLOListElement>
  private readonly status = $('#chat-status')
  private readonly panel = $('#panel-chat')
  private readonly dock = $('#talk-dock')
  private readonly dockInput = $<HTMLTextAreaElement>('#talk-input')
  private readonly attach = $<HTMLButtonElement>('#talk-attach')
  private readonly attachment = $('#talk-attachment')
  private readonly preview = this.attachment.querySelector<HTMLImageElement>('img')!
  private readonly uploadStatus = this.attachment.querySelector<HTMLElement>('[role="status"]')!
  private vision: ChatVision = {}
  private pendingImage?: PendingImage
  private sending = new Set<ChatMode>()
  private lastChoices: Record<ChatMode, string[]> = { story: [], talk: [], discuss: [], trpg: [] }
  private lastBooks: Record<ChatMode, BookCard[]> = { story: [], talk: [], discuss: [], trpg: [] }
  /** Her last reply (or a note) that could not go into the subtitle box: shown in the dock. */
  private reply: Record<ChatMode, string> = { story: '', talk: '', discuss: '', trpg: '' }
  /** A story she just put on the shelf, offered as a button in the dock until it is played. */
  private pendingPlay: Record<ChatMode, string | null> = { story: null, talk: null, discuss: null, trpg: null }
  /** The book a conversation is about: the last one asked for by folder, written or checked. */
  private book: Record<ChatMode, string | null> = { story: null, talk: null, discuss: null, trpg: null }
  /** Which 集 of the discussed book she holds the script of; only long books are limited. */
  private range: DiscussRange | null = null
  private pickingRange = false
  private unanswered: Partial<Record<ChatMode, ChatEvent>> = {}
  /**
   * 點故事 put the conversation about a finished book away when the request was about something
   * else: its title, while 接回去 can still bring it back (until a second message in the new one).
   */
  private folded: string | null = null
  private foldedTurns = 0
  /** The game on the table, as the last poll saw it. */
  game: TrpgGame | null = null
  private readonly sheet = document.createElement('details')
  /** What was said in each conversation, oldest first, for the scroll-back in the box. */
  private said: Record<ChatMode, TableEntry[]> = { story: [], talk: [], discuss: [], trpg: [] }
  private readonly lookBack = document.createElement('button')
  private announced = new Set<string>()
  private storyLength = savedLength()
  /** The first answer from the server has come in: titles, busy and the game are known. */
  polled = false

  constructor(private hooks: ChatHooks, mode: ChatMode = 'story') {
    const discussTab = document.createElement('button')
    discussTab.type = 'button'
    discussTab.dataset.mode = 'discuss'
    discussTab.setAttribute('role', 'tab')
    discussTab.textContent = DISCUSS_TEXT.tab
    discussTab.hidden = true
    // After 點故事: the tabs read 插話 · 點故事 · 聊書 · 閒聊 · 跑團.
    this.tab('story').after(discussTab)
    const discussLog = document.createElement('ol')
    discussLog.className = 'chat-log'
    discussLog.dataset.mode = 'discuss'
    discussLog.hidden = true
    this.panel.querySelector('#chat-status')!.before(discussLog)
    const bookTitle = document.createElement('span')
    bookTitle.className = 'discuss-title'
    this.dock.querySelector('.dock-modes')!.after(bookTitle)
    const range = document.createElement('select')
    range.className = 'discuss-range'
    range.title = DISCUSS_TEXT.rangeTip
    range.setAttribute('aria-label', DISCUSS_TEXT.range)
    range.hidden = true
    range.onchange = () => void this.pickRange(range.value)
    bookTitle.after(range)
    const scope = document.createElement('select')
    scope.className = 'discuss-range discuss-scope'
    scope.setAttribute('aria-label', '她帶多少內容來聊這本書')
    scope.title = '她帶多少內容來聊這本書。完整討論：聽過的原文都帶著，太長的書從最近的段落往前放。'
      + '重點討論：只帶一集的原文，其他段落靠摘要。概要討論：不帶原文，只靠摘要聊主題和人物。只影響這本書。'
    scope.hidden = true
    for (const [value, label] of [['full', '完整討論'], ['episode', '重點討論：只帶一集原文'], ['overview', '概要討論：只帶摘要']]) {
      const option = document.createElement('option')
      option.value = value
      option.textContent = label
      scope.append(option)
    }
    scope.onchange = () => void this.pickRange(scope.value === 'overview' ? '' : String(this.range?.focus ?? ''), scope.value as DiscussScope)
    bookTitle.after(scope)
    this.lookBack.type = 'button'
    this.lookBack.className = 'look-back'
    this.lookBack.textContent = '↑ 回顧'
    this.lookBack.title = '看之前說過的內容（在房間上滾輪往上也可以）'
    this.lookBack.onclick = () => this.hooks.lookBack()
    this.dock.querySelector('.dock-modes')!.append(this.lookBack)
    this.sheet.className = 'dock-sheet'
    this.sheet.hidden = true
    this.dock.querySelector('.dock-reply')!.before(this.sheet)
    for (const m of CHAT_MODES) {
      this.logs[m] = this.panel.querySelector(`.chat-log[data-mode="${m}"]`)!
      this.tab(m).onclick = () => this.setMode(m)
    }
    $('#chat-stop').onclick = () => void this.post('/api/chat/stop', { mode: this.mode })
    $('#talk-stop').onclick = () => void this.post('/api/chat/stop', { mode: this.mode })
    $('#chat-reset').onclick = () => void this.reset(this.mode)
    for (const b of this.dock.querySelectorAll<HTMLButtonElement>('.dock-length [data-length]')) {
      b.onclick = () => {
        this.storyLength = Number(b.dataset.length)
        try {
          localStorage.setItem(LENGTH_KEY, String(this.storyLength))
        }
        catch {}
        this.renderLength()
        this.dockInput.focus()
      }
    }
    this.renderLength()
    this.panel.querySelector('.close')!.addEventListener('click', () => this.openPanel(false))

    // The dock in the subtitle box, where every mode is talked.
    $('#talk-form').addEventListener('submit', (e) => {
      e.preventDefault()
      if (!this.readOnly)
        void this.send(this.dockInput.value)
    })
    this.dockInput.addEventListener('keydown', (e) => {
      // Enter sends, Shift+Enter breaks the line; leave IME composition alone.
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault()
        if (!this.readOnly)
          void this.send(this.dockInput.value)
      }
      else if (e.key === 'Escape') {
        this.toggle(false)
      }
      e.stopPropagation()
    })
    this.dockInput.addEventListener('input', () => this.fit(this.dockInput, 96))
    attachMic(this.dockInput, { blockedBy: $<HTMLButtonElement>('#talk-send') })
    const fileInput = $<HTMLInputElement>('#talk-image-file')
    this.attach.onclick = () => { if (this.imageEnabled) fileInput.click() }
    fileInput.onchange = () => {
      const file = fileInput.files?.[0]
      fileInput.value = ''
      if (file) void this.uploadImage(file)
    }
    const remove = this.attachment.querySelector<HTMLButtonElement>('button')!
    remove.onclick = () => {
      this.clearImage()
      this.renderAttachment()
      this.dockInput.focus()
    }
    this.attach.onkeydown = remove.onkeydown = e => e.stopPropagation()
    this.dockInput.addEventListener('paste', e => {
      if (!this.imageEnabled || !e.clipboardData) return
      const file = pastedChatImage(e.clipboardData.items)
      if (!file) return
      e.preventDefault()
      void this.uploadImage(file)
    })
    const box = $('#box')
    box.addEventListener('dragover', e => {
      const transfer = e.dataTransfer
      if (!transfer?.types.includes('Files')) return
      e.preventDefault()
      transfer.dropEffect = this.imageEnabled ? 'copy' : 'none'
    })
    box.addEventListener('drop', e => {
      const files = e.dataTransfer?.files
      if (!files?.length) return
      e.preventDefault()
      if (!this.imageEnabled) return
      const file = Array.from(files).find(isChatImage)
      if (file) void this.uploadImage(file)
    })
    // Clicking in the dock must not advance the story (the box's own click does).
    this.dock.addEventListener('click', e => e.stopPropagation())
    $('#talk-history').onclick = () => this.openPanel(!this.open)
    $('#talk-close').onclick = () => this.toggle(false)
    // Set first so the initial setMode doesn't call hooks.changed() before the caller has `chat`.
    this.mode = CHAT_MODES.includes(mode) ? mode : 'story'
    this.setMode(this.mode)
    void loadWishes()
    void this.loop()
  }

  /** The side panel: the 對話紀錄 of the current mode. */
  get open() {
    return !this.panel.hidden
  }

  /** 防誤觸: the tabs the room allows now, and the ones only looked at. */
  rules(): ModeRules {
    return this.hooks.rules(this.busy.story)
  }

  /** The current tab can be looked at but not written in (點故事 while a book is being heard). */
  get readOnly() {
    return this.rules().readOnly.includes(this.mode)
  }

  /** The room changed what it allows: redraw the tabs and the input. */
  refresh() {
    this.renderBusy()
    this.renderDock()
  }

  /** The input in the subtitle box, used for every mode. */
  get docked() {
    return !this.dock.hidden
  }

  /** The chat button / C key: open or close the dock (closing it also closes the 對話紀錄). */
  toggle(force?: boolean) {
    const open = force ?? !this.docked
    this.openDock(open)
    if (!open)
      this.openPanel(false)
  }

  /** Talk to the character in one mode. */
  show(mode: ChatMode) {
    this.setMode(mode)
    this.toggle(true)
  }

  openPanel(open: boolean) {
    this.panel.hidden = !open
    if (open) {
      this.markSeen()
      this.scroll()
    }
    if (this.docked)
      this.dockInput.focus()
    this.renderDock()
  }

  private openDock(open: boolean) {
    this.dock.hidden = !open
    $('#box').classList.toggle('docked', open)
    if (open) {
      this.markSeen()
      this.renderDock()
      this.dockInput.focus()
    }
    this.hooks.changed()
  }

  private markSeen() {
    this.unread.delete(this.mode)
    this.updateDots()
  }

  private seen(mode: ChatMode) {
    return this.mode === mode && this.docked
  }

  setMode(mode: ChatMode) {
    const changed = mode !== this.mode
    if (changed) {
      cancelMic(this.dockInput)
      this.clearImage()
    }
    this.mode = mode
    const info = MODE_INFO[mode]
    $('#chat-title').textContent = `對話紀錄 · ${mode === 'discuss' && this.titles.discuss ? `《${this.titles.discuss}》` : info.tab}`
    this.dockInput.placeholder = info.placeholder
    const reset = $('#chat-reset')
    reset.textContent = info.reset
    reset.title = info.resetTip
    for (const m of CHAT_MODES) {
      this.logs[m].hidden = m !== mode
      this.tab(m).classList.toggle('on', m === mode)
      this.tab(m).setAttribute('aria-selected', String(m === mode))
    }
    this.unread.delete(mode)
    this.updateDots()
    this.renderLength()
    this.renderBusy()
    this.renderDock()
    this.scroll()
    if (changed)
      this.hooks.changed()
  }

  /** A voiced conversation so far: your lines and hers, in order. */
  transcript(mode: ChatMode = this.mode): TableEntry[] {
    return this.said[mode]
  }

  /** What the shelf shows about a conversation. */
  info(mode: ChatMode) {
    const log = this.logs[mode]
    return {
      title: this.titles[mode],
      turns: log.querySelectorAll('.msg.user').length,
      busy: this.busy[mode],
      book: this.book[mode],
    }
  }

  private get imageEnabled() {
    return this.docked && canAttachImage(this.mode, this.vision) && !this.lookOnly(this.mode)
  }

  private renderAttachment() {
    const pending = this.pendingImage
    const uploading = !!pending && !pending.id
    const enabled = this.imageEnabled
    this.attach.hidden = !enabled
    this.attachment.hidden = !enabled || !pending
    this.uploadStatus.hidden = !uploading
    $<HTMLButtonElement>('#talk-send').disabled = this.busy[this.mode] || this.readOnly || uploading || this.sending.has(this.mode)
  }

  private clearImage() {
    const pending = this.pendingImage
    if (!pending) return
    this.pendingImage = undefined
    pending.upload.abort()
    this.preview.removeAttribute('src')
    URL.revokeObjectURL(pending.preview)
  }

  private async uploadImage(file: File) {
    if (!this.imageEnabled) return
    const mode = this.mode
    this.clearImage()
    if (!isChatImage(file)) {
      this.note(mode, '這個檔案不是圖片，請用 PNG、JPEG、WebP 或 GIF。')
      return
    }
    const pending: PendingImage = { preview: URL.createObjectURL(file), upload: new AbortController() }
    this.pendingImage = pending
    this.preview.src = pending.preview
    this.renderAttachment()
    const result = await fetch(chatImageUrl(mode), {
      method: 'POST',
      headers: { 'Content-Type': file.type },
      body: file,
      signal: pending.upload.signal,
    }).then(r => r.json() as Promise<{ ok: true, image: string } | { ok: false, message: string }>)
      .catch(() => ({ ok: false as const, message: '連不上故事伺服器。' }))
    if (this.pendingImage !== pending) return
    if (result.ok) {
      pending.id = result.image
      this.renderAttachment()
    }
    else {
      this.clearImage()
      this.note(mode, result.message)
    }
  }

  /** `fresh`: 「聽後續」 — a 點故事 conversation that already wrote a part is put away first. */
  async send(text: string, mode: ChatMode = this.mode, retry?: ChatEvent, fresh = false) {
    if (mode === 'discuss' && this.pickingRange) return
    text = text.trim()
    const pending = !retry && mode === this.mode ? this.pendingImage : undefined
    if (this.busy[mode] || this.sending.has(mode) || (pending && !pending.id) || (!text && !pending?.id))
      return
    const draft = mode === this.mode ? this.dockInput.value : undefined
    this.sending.add(mode)
    this.renderAttachment()
    const res = await this.post('/api/chat', chatSendBody(mode, text, this.storyLength, retry?.image ?? pending?.id, fresh))
    this.sending.delete(mode)
    if (res.ok) {
      if (pending && this.pendingImage === pending) this.clearImage()
      if (!retry && mode === this.mode && this.dockInput.value === draft) {
        this.dockInput.value = ''
        this.fit(this.dockInput, 96)
      }
    }
    else if (res.reason === 'busy')
      this.note(mode, `${character.name}還在忙上一件事，等她一下喔。`)
    else if (res.reason === 'no-game')
      this.note(mode, '桌上還沒有劇本。先到書架的「跑團」開一團。')
    else if (res.reason === 'offline')
      this.note(mode, '連不上故事伺服器。')
    else if (res.message)
      this.note(mode, res.message)
    this.renderAttachment()
  }

  /** The dice she asked for. The server rolls; the result comes back as your line. */
  async roll() {
    if (this.busy.trpg || !this.game?.pending)
      return
    const res = await fetch('/api/trpg/roll', { method: 'POST' }).then(r => r.json()).catch(() => ({ ok: false, reason: 'offline' }))
    if (!res.ok && res.reason === 'offline')
      this.note('trpg', '連不上故事伺服器。')
  }

  /** 接回去: back to the conversation about the book just finished, with what was just asked. */
  async unfold() {
    const res = await this.post('/api/chat/unfold', { mode: 'story', length: this.storyLength })
    if (!res.ok && res.reason === 'gone') {
      this.folded = null
      this.note('story', '那段對話已經收掉了，接不回去。')
    }
    else if (!res.ok && res.reason === 'busy')
      this.note('story', `${character.name}還在忙，等一下再試試。`)
    else if (!res.ok && res.reason === 'offline')
      this.note('story', '連不上故事伺服器。')
  }

  async reset(mode: ChatMode) {
    if (this.busy[mode])
      return
    if (mode === this.mode) {
      this.clearImage()
      this.renderAttachment()
    }
    await this.post('/api/chat/reset', { mode })
    this.hooks.cleared(mode)
  }

  private async post(url: string, body: { mode: ChatMode, [key: string]: unknown }) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).then(r => r.json()).catch(() => ({ ok: false, reason: 'offline' }))
  }

  private tab(mode: ChatMode) {
    return this.dock.querySelector<HTMLButtonElement>(`.dock-modes [data-mode="${mode}"]`)!
  }

  private async loop() {
    for (;;) {
      try {
        const r = await fetch(`/api/chat?after=${this.after}&wait=${this.after ? 20 : 0}`)
        const data = await r.json() as PollReply
        this.vision = data.routing?.vision ?? {}
        if (data.snapshot || !canAttachImage(this.mode, this.vision)) this.clearImage()
        if (data.snapshot) {
          this.unanswered = {}
          for (const m of CHAT_MODES) this.logs[m].innerHTML = ''
          for (const m of CHAT_MODES) this.said[m] = []
        }
        for (const e of data.events) this.handle(e, !data.snapshot && !e.restored)
        this.after = data.cursor
        this.busy = { ...this.busy, ...data.busy }
        // A turn can change what she holds (「翻回第 N 集」), and so can another book.
        if ((data.titles?.discuss ?? this.titles.discuss) !== this.titles.discuss
          || data.events.some(e => e.mode === 'discuss' && ['user', 'hinata', 'reset'].includes(e.type)))
          void this.refreshRange()
        this.titles = { ...this.titles, ...data.titles }
        if (this.mode === 'discuss' && !this.titles.discuss && !this.busy.discuss) this.setMode('talk')
        this.statusText = { ...this.statusText, ...data.statuses }
        this.game = data.trpg ?? null
        this.polled = true
        this.renderBusy()
        this.renderDock()
        this.hooks.changed()
      }
      catch {
        await new Promise(r => setTimeout(r, 3000))
      }
    }
  }

  private handle(e: ChatEvent, live: boolean) {
    const mode = e.mode ?? 'story'
    const log = this.logs[mode]
    switch (e.type) {
      case 'reset':
        delete this.unanswered[mode]
        if (mode === this.mode) this.clearImage()
        log.innerHTML = ''
        this.said[mode] = []
        this.titles[mode] = null
        this.lastChoices[mode] = []
        this.lastBooks[mode] = []
        this.reply[mode] = ''
        this.pendingPlay[mode] = null
        this.book[mode] = null
        if (mode === 'story')
          this.folded = null
        break
      case 'fold':
        this.folded = e.title ?? ''
        this.foldedTurns = 0
        this.foldNote(e.text ?? '')
        break
      case 'user': {
        this.unanswered[mode] = e
        if (mode === 'story' && this.folded !== null && ++this.foldedTurns > 1) {
          this.folded = null
          for (const b of log.querySelectorAll('.unfold')) b.remove()
        }
        this.book[mode] = /\(stories\/([\w-]+)\)/.exec(e.text ?? '')?.[1] ?? this.book[mode]
        if (mode === 'story')
          this.announced.clear()
        const imageUrl = e.image ? characterPrefix + chatImageUrl(mode, e.image) : undefined
        this.bubble(mode, 'user', e, imageUrl)
        this.lastChoices[mode] = []
        this.lastBooks[mode] = []
        this.reply[mode] = ''
        if (live)
          this.hooks.userSaid(e.text ?? '', mode, imageUrl)
        break
      }
      case 'hinata': {
        delete this.unanswered[mode]
        // 撞書: a word about the books she has just offered; the cards and choices under them stay.
        const aside = !!e.aside && !e.books?.length && !e.choices?.length
        if (!aside)
          this.clearChoices(mode)
        this.bubble(mode, 'hinata', e)
        if (!aside) {
          this.lastChoices[mode] = e.choices ?? []
          this.lastBooks[mode] = e.books ?? []
        }
        if (e.title)
          this.titles[mode] = e.title
        if (live) {
          this.reply[mode] = ''
          if (e.lines?.length)
            this.hooks.voiced(e.lines, mode)
          else if (!this.hooks.spoke(e.text ?? '', e.emotion ?? null, mode))
            this.reply[mode] = e.text ?? ''
          if (!this.seen(mode)) {
            this.unread.add(mode)
            this.updateDots()
          }
        }
        break
      }
      case 'error':
        this.bubble(mode, 'error', e)
        delete this.unanswered[mode]
        if (live)
          this.reply[mode] = `（${e.text ?? '出了點狀況'}）`
        break
      case 'status':
        this.statusText[mode] = e.text ?? ''
        this.workKey[mode] = e.work ?? ''
        break
      case 'busy':
        this.busy[mode] = !!e.value
        if (!e.value)
          this.statusText[mode] = this.workKey[mode] = ''
        break
      case 'story':
      case 'library':
        if (e.story)
          this.book[mode] = e.story
        if (live && e.story) {
          this.hooks.storyChanged(e.story)
          // Story checks can repeat in one writing turn; offer playback once for that turn.
          if (e.type === 'library' && !this.announced.has(e.story)) {
            if (mode === 'story')
              this.announced.add(e.story)
            this.offerPlay(e.story, mode)
          }
        }
        break
    }
    if (live) {
      this.renderBusy()
      if (mode === this.mode)
        this.renderDock()
    }
  }

  private async refreshRange() {
    try { this.range = (await discussionBooks()).range ?? null }
    catch { this.range = null }
    this.renderRange()
  }

  private async pickRange(value: string, scope?: DiscussScope) {
    const id = this.range?.story_id
    if (!id || this.pickingRange || this.busy.discuss)
      return
    this.pickingRange = true
    this.renderRange()
    try {
      const updated = await focusDiscussion(id, value ? Number(value) : null, scope)
      if (this.range?.story_id === id) this.range = updated
    }
    catch { this.note('discuss', '討論範圍沒換成，等一下再試試。') }
    this.pickingRange = false
    this.renderRange()
  }

  private renderRange() {
    const scope = this.dock.querySelector<HTMLSelectElement>('.discuss-scope')!
    const select = this.dock.querySelector<HTMLSelectElement>('.discuss-range:not(.discuss-scope)')!
    const current = this.mode === 'discuss' && this.titles.discuss ? this.range : null
    scope.hidden = !current
    scope.value = current?.scope ?? 'full'
    scope.disabled = this.busy.discuss || this.pickingRange
    const range = current?.limited && current.scope !== 'overview' && current.episodes.length > 1 ? current : null
    select.hidden = !range
    if (!range)
      return
    select.innerHTML = ''
    const option = (value: string, label: string) => {
      const o = document.createElement('option')
      o.value = value
      o.textContent = label
      select.append(o)
    }
    option('', `${DISCUSS_TEXT.range}：${DISCUSS_TEXT.recent}`)
    for (const e of range.episodes)
      option(String(e.episode), `翻回第 ${e.episode} 集（第 ${e.first}～${e.last} 段）`)
    select.value = range.focus ? String(range.focus) : ''
    select.disabled = scope.disabled
  }

  private renderBusy() {
    const busy = this.busy[this.mode]
    this.status.hidden = !busy
    this.status.querySelector('.label')!.textContent = busy
      ? this.statusText[this.mode] || this.thinking(this.mode)
      : ''
    this.renderWork()
    $('#chat-reset').toggleAttribute('disabled', busy)
  }

  /** The small window above the box: a chibi of her doing what the status line says. It shows
   *  only while she is using a tool, and only if this character has that animation. */
  private renderWork() {
    const mode = this.mode
    const key = this.busy[mode] ? this.workKey[mode] : ''
    const img = this.work.querySelector('img')!
    if (!key || this.noWork.has(key)) {
      this.work.hidden = true
      img.dataset.key = ''
      return
    }
    this.work.querySelector('figcaption')!.textContent = this.statusText[mode]
    if (img.dataset.key === key)
      return
    img.dataset.key = key
    this.work.hidden = true
    img.onload = () => { if (img.dataset.key === key) this.work.hidden = false }
    img.onerror = () => {
      this.noWork.add(key)
      this.renderWork()
    }
    img.src = `${characterPrefix}/work/${key}`
  }

  private thinking(mode: ChatMode) {
    return mode === 'trpg' ? `${character.name}在想接下來發生什麼…` : `${character.name}在想…`
  }

  /** 防誤觸: a conversation that is only looked at right now (its buttons in the 對話紀錄 included). */
  private lookOnly(mode: ChatMode) {
    const rules = this.rules()
    return !rules.allowed.includes(mode) || rules.readOnly.includes(mode)
  }

  private choose(mode: ChatMode, choice: string) {
    if (this.lookOnly(mode))
      return
    if (mode === 'trpg' && choice === NEW_GAME)
      this.hooks.trpgSetup()
    else
      void this.send(choice, mode)
  }

  /** A candidate book as a card: where it is from, its title and a line about it. Picking it asks for that book. */
  private bookCard(mode: ChatMode, book: BookCard, enabled = true) {
    const card = document.createElement('div')
    card.className = `book-card${book.pick ? ' pick' : ''}`
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'open'
    b.disabled = !enabled
    const part = (tag: string, name: string, text: string) => {
      const el = document.createElement(tag)
      el.className = name
      el.textContent = text
      return el
    }
    const head = part('span', 'meta', book.meta)
    if (book.pick)
      head.append(part('i', 'badge', `${character.name}想講這本`))
    b.append(head, part('strong', 'title', book.title))
    if (book.hook)
      b.append(part('span', 'hook', book.hook))
    b.onclick = () => this.choose(mode, `我想聽《${book.title}》`)
    card.append(b, wishButton(book))
    // 原文: the work's own page, to look it over before asking for it. An idea of her own has none.
    if (book.url?.startsWith('https://')) {
      b.append(heldNote(book.url))
      const a = document.createElement('a')
      a.className = 'card-source'
      a.textContent = '原文'
      a.title = '在新分頁打開原文'
      a.href = book.url
      a.target = '_blank'
      a.rel = 'noopener noreferrer'
      card.classList.add('linked')
      card.append(a)
    }
    return card
  }

  /**
   * The dock: mode tabs, her reply when the subtitle box is busy with a story, her latest choices
   * (plus 開始聽 for a new story), busy state, input.
   */
  private renderDock() {
    // 防誤觸: only the tabs the room allows; the 插話 bar lists the same ones as shortcuts into this dock.
    const rules = this.rules()
    for (const m of CHAT_MODES) {
      // 聊書 also needs a book being talked about.
      const hidden = !rules.allowed.includes(m) || (m === 'discuss' && !this.titles.discuss)
      this.tab(m).hidden = hidden
      const shortcut = document.querySelector<HTMLElement>(`#interject [data-go="${m}"]`)
      if (shortcut)
        shortcut.hidden = hidden
    }
    const title = this.dock.querySelector<HTMLElement>('.discuss-title')!
    title.textContent = this.mode === 'discuss' && this.titles.discuss ? `《${this.titles.discuss}》` : ''
    title.hidden = !title.textContent
    this.renderRange()
    if (this.mode === 'discuss')
      $('#chat-title').textContent = `對話紀錄 · ${title.textContent || DISCUSS_TEXT.tab}`
    this.renderAttachment()
    if (!this.docked)
      return
    const mode = this.mode
    const busy = this.busy[mode]
    // Looked at only: what she is writing shows, nothing can be sent or started from here.
    const readOnly = rules.readOnly.includes(mode)
    this.dock.classList.toggle('read-only', readOnly)
    this.dockInput.disabled = readOnly
    this.renderSheet()
    this.lookBack.hidden = !VOICED_MODES.includes(mode) || !this.said[mode].length
    this.dockInput.placeholder = readOnly ? `正在聽故事。想跟${character.name}點新的故事，先把書放回書架`
      : mode === 'trpg' && this.game?.pending ? '先擲骰；不想做這件事的話，也可以直接改口…' : MODE_INFO[mode].placeholder
    const box = this.dock.querySelector('.dock-choices')!
    box.innerHTML = ''
    // 跑團: the dice and her suggestions sit under the input, like the three-person table's row.
    this.dock.classList.toggle('choices-below', mode === 'trpg')
    const add = (label: string, fn: () => void, kind = '', enabled = !busy) => {
      const b = document.createElement('button')
      b.type = 'button'
      b.className = `text-btn${kind ? ` ${kind}` : ''}`
      b.textContent = label
      b.disabled = !enabled || readOnly
      b.onclick = fn
      box.append(b)
    }
    const reply = this.dock.querySelector<HTMLElement>('.dock-reply')!
    reply.textContent = this.reply[mode]
    reply.hidden = !this.reply[mode]
    const story = this.pendingPlay[mode]
    if (story) {
      add('新故事放上書架了，開始聽', () => {
        this.pendingPlay[mode] = null
        this.hooks.play(story, mode)
        this.renderDock()
      }, 'primary', true)
    }
    const pending = mode === 'trpg' ? this.game?.pending : null
    if (pending)
      add(`🎲 擲骰：${pending.label}（${pending.target}）`, () => void this.roll(), 'primary dice')
    for (const c of this.lastChoices[mode]) add(c, () => this.choose(mode, c))
    this.dock.querySelector('.dock-books')!.replaceChildren(
      ...this.lastBooks[mode].map(book => this.bookCard(mode, book, !busy && !readOnly)))
    if (mode === 'story' && this.folded !== null)
      add(this.unfoldLabel(), () => void this.unfold(), 'unfold', true)
    const status = this.dock.querySelector<HTMLElement>('.dock-status')!
    status.hidden = !busy
    status.querySelector('.label')!.textContent = busy
      ? this.statusText[mode] || this.thinking(mode)
      : ''
    $('#talk-history').classList.toggle('on', this.open)
  }

  /** 跑團: the investigator above the input, numbers first; the skills unfold on a click. */
  private renderSheet() {
    const game = this.mode === 'trpg' ? this.game : null
    this.sheet.hidden = !game
    if (!game)
      return
    const s = game.sheet
    const low = (now: number, max: number) => now <= Math.ceil(max / 3) ? ' low' : ''
    const summary = document.createElement('summary')
    const who = document.createElement('span')
    who.className = 'who'
    who.textContent = `${s.name}・${s.occupation}`
    const hp = document.createElement('span')
    hp.className = `stat${low(s.hp, s.hp_max)}`
    hp.textContent = `HP ${s.hp}/${s.hp_max}`
    const san = document.createElement('span')
    san.className = `stat${low(s.san, s.san_max)}`
    san.textContent = `SAN ${s.san}/${s.san_max}`
    const title = document.createElement('span')
    title.className = 'game'
    title.textContent = `${game.title ? `《${game.title}》` : ''}${game.status === 'ended' ? ' · 已結束' : ''}`
    summary.append(who, hp, san, title)
    const skills = document.createElement('p')
    skills.textContent = s.skills.map(k => `${k.name} ${k.value}`).join('　')
    this.sheet.replaceChildren(summary, skills)
  }

  /** The length picker belongs to 點故事 only. */
  private renderLength() {
    const box = this.dock.querySelector<HTMLElement>('.dock-length')!
    box.hidden = this.mode !== 'story'
    for (const b of box.querySelectorAll<HTMLButtonElement>('[data-length]')) {
      const on = Number(b.dataset.length) === this.storyLength
      b.classList.toggle('on', on)
      b.setAttribute('aria-checked', String(on))
    }
  }

  private updateDots() {
    for (const m of CHAT_MODES)
      this.tab(m).classList.toggle('unread', this.unread.has(m))
    $('#chat-dot').hidden = this.unread.size === 0
  }

  private bubble(mode: ChatMode, who: 'user' | 'hinata' | 'error', { text = '', at, choices, lines, books }: ChatEvent,
    imageUrl?: string) {
    if (who !== 'error')
      this.said[mode].push({ who, text, lines, imageUrl })
    const li = document.createElement('li')
    li.className = `msg ${who}`
    const p = document.createElement('p')
    if (lines?.length) {
      // Voiced: each sentence's subtitle, with the Japanese under it (shown when 顯示日文 is on).
      const spoken = new Set(lines.map(l => l.zh))
      for (const l of lines) {
        const zh = document.createElement('span')
        zh.className = 'zh'
        zh.textContent = l.zh
        const ja = document.createElement('span')
        ja.className = 'ja'
        ja.textContent = l.ja
        p.append(zh, ja)
      }
      const extra = text.split('\n').filter(t => t && !spoken.has(t))
      if (extra.length) {
        const zh = document.createElement('span')
        zh.className = 'zh'
        zh.textContent = extra.join('\n')
        p.append(zh)
      }
      const b = document.createElement('button')
      b.type = 'button'
      b.className = 'say-again'
      b.title = '再聽一次'
      b.innerHTML = SPEAKER
      b.onclick = () => this.hooks.replay(lines)
      li.append(p, b)
    }
    else if (text || !books?.length) {
      p.textContent = text
      if (imageUrl) p.append(chatThumbnail(imageUrl))
      li.append(p)
    }
    if (books?.length) {
      const box = document.createElement('div')
      box.className = 'choices books'
      box.append(...books.map(book => this.bookCard(mode, book)))
      li.append(box)
    }
    const failed = this.unanswered[mode]
    if (who === 'error' && failed && (mode === 'discuss' || mode === 'talk')) {
      const actions = document.createElement('div')
      actions.className = 'choices'
      const retry = document.createElement('button')
      retry.type = 'button'
      retry.className = 'text-btn'
      retry.textContent = '重試'
      retry.onclick = () => void this.send(failed.text ?? '', mode, failed)
      actions.append(retry)
      li.append(actions)
    }
    if (at) {
      const t = document.createElement('time')
      t.textContent = at
      li.append(t)
    }
    if (choices?.length) {
      const box = document.createElement('div')
      box.className = 'choices'
      for (const c of choices) {
        const b = document.createElement('button')
        b.type = 'button'
        b.className = 'text-btn'
        b.textContent = c
        b.onclick = () => this.choose(mode, c)
        box.append(b)
      }
      li.append(box)
    }
    this.logs[mode].append(li)
    if (mode === this.mode)
      this.scroll()
  }

  private offerPlay(id: string, mode: ChatMode) {
    const li = document.createElement('li')
    li.className = 'msg system'
    const b = document.createElement('button')
    b.className = 'text-btn primary'
    b.textContent = '新故事放上書架了，開始聽'
    b.onclick = () => {
      if (this.lookOnly(mode))
        return
      this.pendingPlay[mode] = null
      this.hooks.play(id, mode)
      this.renderDock()
    }
    li.append(b)
    this.logs[mode].append(li)
    this.pendingPlay[mode] = id
    this.scroll()
    if (mode === this.mode)
      this.renderDock()
  }

  private unfoldLabel() {
    return this.folded ? `接回《${this.folded}》那段` : '接回剛才那段'
  }

  /** The conversation was put away: say so, with the button that brings it back. */
  private foldNote(text: string) {
    const li = document.createElement('li')
    li.className = 'msg system'
    const p = document.createElement('span')
    p.textContent = text
    const b = document.createElement('button')
    b.type = 'button'
    b.className = 'text-btn unfold'
    b.textContent = this.unfoldLabel()
    b.onclick = () => {
      if (!this.lookOnly('story'))
        void this.unfold()
    }
    li.append(p, b)
    this.logs.story.append(li)
    if (this.mode === 'story')
      this.scroll()
  }

  private note(mode: ChatMode, text: string) {
    const li = document.createElement('li')
    li.className = 'msg system'
    li.textContent = text
    this.logs[mode].append(li)
    this.reply[mode] = text
    this.scroll()
    if (mode === this.mode)
      this.renderDock()
  }

  private clearChoices(mode: ChatMode) {
    // Only the newest question keeps its buttons.
    for (const el of this.logs[mode].querySelectorAll('.choices')) el.remove()
  }

  private scroll() {
    const log = this.logs[this.mode]
    log.scrollTop = log.scrollHeight
  }

  private fit(input: HTMLTextAreaElement, max: number) {
    input.style.height = 'auto'
    input.style.height = `${Math.min(input.scrollHeight, max)}px`
    input.style.overflowY = input.scrollHeight > max ? 'auto' : 'hidden'
  }
}
