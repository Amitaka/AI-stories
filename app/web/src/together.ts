import { character, characters } from './character'
import type { Character } from './character'
import type { AudioMix } from './audio'
import type { Player, StoryData } from './player'
import { CharacterStage } from './stage'

export interface TogetherLine { speaker: string, emotion: string, ja: string, zh: string, key: string, turn?: number, ready?: boolean, url?: string }
interface Segment { kind: 'quip' | 'ending' | 'enter' | 'leave' | 'wrap', status: string, lines: TogetherLine[], index?: number }
/** `planning`: parts whose stops the two are still picking, so their chats are not listed yet. */
interface ChapterStatus { chapter_chats?: string[], segments?: Record<string, Segment>, planning?: number[] }
/** `story_id` is the book she is listening to, or last listened to; none while she has only been in the room. */
interface Visit { host: string, guest: string, story_id?: string, heard_from: number, status?: 'arriving' | 'listening' | 'leaving',
  /** Invited to play a game rather than to listen: her arrival speaks of the table, not of a book. */
  purpose?: 'trpg' }
const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.querySelector<T>(id)!
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
const recorded = (s?: Segment) => s?.status === 'ready' && !!s.lines.length && s.lines.every(l => l.ready)
/** The visit's API path: its book, or the room itself while no book has been opened. */
const scope = (story?: string) => `/api/together/${story ? encodeURIComponent(story) : '_room'}`
const hasBothSpeakers = (lines: TogetherLine[]) => lines.some(line => line.speaker !== lines[0].speaker)

/** Stop before the first incomplete turn, even if a later line has already been recorded. */
function recordedOpening(lines: TogetherLine[]) {
  const missing = lines.findIndex(line => !line.ready)
  if (missing < 0) return lines
  const turn = lines[missing].turn
  return lines.slice(0, turn === undefined ? missing : lines.findIndex(line => line.turn === turn))
}
const hasEndingOpening = (lines: TogetherLine[]) => new Set(lines.map(line => line.turn)).size >= 4
/** The host stops after her sentence and waits this long for the arrival lines; the server's own
 *  three-minute fallback normally answers first. */
const ARRIVAL_WAIT = 185_000
const CHAPTER_WAIT = 180_000
const QUIP_WAIT = 30_000
/** often: remarks wherever the two of them choose to speak up, plus the ending; ending_only: just the ending discussion. */
const CHATS = [['often', '想說就說'], ['ending_only', '只聊結尾']] as const
const SINGLE = 'M9 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM1 21v-3c0-5 16-5 16 0v3zM19 7V4h2v3h3v2h-3v3h-2V9h-3V7z'
/** One saved visit per host, kept across refreshes and closing the player. */
const VISIT_KEY = `together-visit:${character.id}`
const PAIR ='M8 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM0 21v-3c0-5 16-5 16 0v3zM17 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 14c5 0 6 2 6 4v3h-6z'

/** One stage slot, shared by visitors and players called in for a table. */
class GuestSprite {
  guest?: Character
  stage?: CharacterStage
  private canvas: HTMLCanvasElement
  private avatar: HTMLImageElement
  private revision = 0
  private speaking = false
  private emotion = 'neutral'

  constructor(private id: string) {
    this.canvas = $(`#${id}`)
    this.avatar = $(`#${id}-avatar`)
  }

  show(guest: Character) {
    if (this.guest?.id !== guest.id) {
      this.canvas.classList.remove('present')
      this.stage?.dispose()
      this.stage = undefined
    }
    this.revision++
    this.guest = guest
    this.avatar.alt = guest.name
    this.avatar.src = `/c/${guest.id}/portrait`
    this.avatar.style.setProperty('--guest-accent', guest.accent)
    this.layout()
  }

  layout() {
    const narrow = innerWidth <= 720 || innerWidth / innerHeight <= 1.2
    this.avatar.hidden = !this.guest || !narrow
    if (!this.guest || narrow) {
      this.canvas.hidden = true
      this.canvas.classList.remove('present')
      this.stage?.dispose()
      this.stage = undefined
      return
    }
    if (!this.stage) {
      const canvas = document.createElement('canvas')
      canvas.id = this.id
      this.canvas.replaceWith(canvas)
      this.canvas = canvas
      const stage = this.stage = new CharacterStage(canvas, `/c/${this.guest.id}`)
      void stage.ready.then(() => requestAnimationFrame(() => {
        if (this.stage !== stage || !this.guest) return
        stage.setEmotion(this.emotion)
        canvas.classList.add('present')
      }), e => console.warn('客人立繪載入失敗', e))
    }
    this.canvas.hidden = false
    this.canvas.classList.toggle('listening', !this.speaking)
  }

  async hide(animate: boolean) {
    const revision = ++this.revision
    this.guest = undefined
    this.canvas.classList.remove('present')
    this.avatar.hidden = true
    if (animate) await wait(600)
    if (revision !== this.revision) return
    this.stage?.dispose()
    this.stage = undefined
    this.canvas.hidden = true
  }

  setSpeaker(id: string, emotion?: string) {
    this.speaking = id === this.guest?.id
    this.emotion = this.speaking ? emotion ?? 'neutral' : 'neutral'
    this.canvas.classList.toggle('listening', !this.speaking)
    this.avatar.classList.toggle('listening', !this.speaking)
    this.avatar.classList.toggle('speaking', this.speaking)
    this.stage?.setEmotion(this.emotion)
  }

  frame(mouth: number) {
    if (this.stage) this.stage.mouth = this.speaking ? mouth : 0
  }
}

/** Owns the shared voice only inside Player's asynchronous sentence/boundary hooks. */
export class Together {
  private guestSprite = new GuestSprite('guest')
  private secondSprite = new GuestSprite('guest2')
  get guest() { return this.guestSprite.guest }
  speaker = character.id
  active = false
  private visit?: Visit
  private reported = new Set<string>()
  private replayThrough = -1
  private polling = false
  private chat = CHATS.find(([value]) => value === localStorage.getItem('together-chat'))?.[0] ?? 'often'
  /** Where the server stops for a chat in the open story: id -> kind and the line it follows. */
  private points: Record<string, { kind: string, index: number }> = {}
  private pointsStory = ''
  private button = $<HTMLButtonElement>('#btn-invite')
  private pop = $('#invite-popover')
  private chip = document.createElement('button')
  private controller?: AbortController
  private serial = 0
  private skipLine?: () => void
  private lineIndex = 0
  private nextIndex?: number
  private paused = false
  private restored = false
  private restoring?: Promise<void>
  private storyId = ''
  private preparedChapter?: { visit: Visit, story: string, part: number }
  private playingLine = false
  /** Set when the listener skipped waiting for an arrival: the story goes on and she enters later. */
  private arrivalSkipped = false
  /** What the next invitation made with no book open is for; set anew each time the popover opens. */
  private purpose: 'story' | 'trpg' = 'story'
  get isPaused() { return this.paused }

  constructor(private player: Player, private mix: AudioMix,
    private display: (line: TogetherLine | undefined, who: Character, waiting?: boolean, note?: string, label?: string) => void,
    /** `before`: said ahead of the player's current line, which is not voiced yet. */
    private history: (line: TogetherLine, url: string, before: boolean) => void,
    /** True while more of the story is being written, so its current last line is not the end yet. */
    private writing: () => boolean = () => false,
    private transitionEnded: () => void = () => {},
    /** True while the room is in the middle of something a guest should not walk in on. */
    private busy: () => boolean = () => false,
    /** A chat has been said to the end: the host stops holding the face of her last line and takes
     *  the one given, the story line she reads next; with none she relaxes to neutral. */
    private rest: (emotion?: string) => void = () => {},
    /** True while the listener is looking at the games (the 跑團 shelf): a guest invited now is likely one to play with. */
    private atGames: () => boolean = () => false,
    private takeRoom: () => void = () => {}) {
    try {
      const saved = JSON.parse(localStorage.getItem(VISIT_KEY) || 'null') as Visit | null
      // A guest who was on her way out when the player closed has gone home.
      if (saved?.host === character.id && characters.some(c => c.id === saved.guest) && saved.status !== 'leaving') this.visit = saved
      else {
        localStorage.removeItem(VISIT_KEY)
        // The server keeps each host's room while the player shows another one: end her leaving there too.
        if (saved?.status === 'leaving') void fetch('/api/together/visit', { method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ now: true }) }).catch(() => {})
      }
    } catch { try { localStorage.removeItem(VISIT_KEY) } catch {} }
    this.chip.id = 'visit-chip'
    this.chip.hidden = true
    this.chip.onclick = () => this.toggle()
    $('#char-current').after(this.chip)
    this.button.onclick = () => this.toggle()
    this.pop.addEventListener('keydown', e => {
      e.stopPropagation()
      const buttons = [...this.pop.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')]
      const i = buttons.indexOf(document.activeElement as HTMLButtonElement)
      if (e.key === 'Escape') { this.close(); this.button.focus() }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault()
        buttons[(i + (e.key === 'ArrowDown' ? 1 : buttons.length - 1)) % buttons.length]?.focus()
      }
    })
    document.addEventListener('pointerdown', e => {
      if (!this.pop.contains(e.target as Node) && !this.button.contains(e.target as Node) && !this.chip.contains(e.target as Node)) this.close()
    })
    addEventListener('resize', () => { this.guestSprite.layout(); this.secondSprite.layout() })
    // Refresh, closing the player and switching to another character all retain the visit.
    setInterval(() => void this.pollVisit(), 700)
    this.update()
  }

  private async request(path: string, body?: object, method = 'POST', signal?: AbortSignal) {
    const response = await fetch(path, { method, signal, headers: { 'Content-Type': 'application/json' },
      ...(body ? { body: JSON.stringify(body) } : {}) })
    const result = await response.json()
    if (!response.ok) throw Object.assign(new Error(result.detail || '一起聽暫時無法連線'), { status: response.status })
    return result
  }

  /** The visiting guest's name while a visit lasts (a game partner on stage is not a visit). */
  get visiting() {
    return this.visit ? characters.find(c => c.id === this.visit?.guest)?.name ?? this.visit.guest : undefined
  }

  /** The guest who has arrived and settled in the room (not on her way in or out). */
  get settled() {
    return this.visit && (this.visit.status ?? 'listening') === 'listening' ? characters.find(c => c.id === this.visit?.guest) : undefined
  }

  update() {
    const who = characters.find(c => c.id === this.visit?.guest)
    const phase = this.visit?.status
    const label = who ? phase === 'arriving' ? `${who.name} 正在過來…` : phase === 'leaving' ? `${who.name} 準備回去…`
      : `${who.name} ${this.player.story && this.player.state !== 'ended' ? '正在一起聽' : '正在來訪'}` : ''
    const pending = phase === 'arriving' || phase === 'leaving'
    this.button.title = label || (this.player.story ? '邀請朋友一起聽 (I)' : `邀請朋友來${character.room} (I)`)
    this.button.setAttribute('aria-label', this.button.title)
    this.button.querySelector('path')!.setAttribute('d', who ? PAIR : SINGLE)
    this.chip.hidden = !who
    this.chip.replaceChildren()
    const chipDot = document.createElement('i')
    chipDot.className = `visit-dot${pending ? ' visit-pending' : ''}`
    chipDot.style.background = who?.accent || ''
    this.chip.append(chipDot, pending ? label : who ? `${who.name} 來訪` : '')
    this.chip.style.color = who?.accent || ''
  }

  toggle() {
    if (!this.pop.hidden) { this.close(); return }
    this.takeRoom()
    if (!this.visit) this.purpose = this.atGames() ? 'trpg' : 'story'
    this.render()
    this.pop.hidden = false
    this.button.setAttribute('aria-expanded', 'true')
    ;(this.pop.querySelector<HTMLElement>('.invite-person') ?? this.pop.querySelector('button'))?.focus()
  }

  private close() { this.pop.hidden = true; this.button.setAttribute('aria-expanded', 'false') }

  private render() {
    this.pop.replaceChildren()
    const title = document.createElement('h3')
    title.textContent = this.visit ? this.button.title : `邀請誰來${character.room}？`
    this.pop.append(title)
    const button = (text: string, action: () => void, cls = '') => {
      const b = document.createElement('button'); b.type = 'button'; b.className = cls; b.textContent = text
      b.onclick = action; this.pop.append(b); return b
    }
    if (!this.visit) {
      // With a book open she comes to listen to it; otherwise what she is asked over for is a choice.
      if (!this.player.story) {
        const ask = document.createElement('p'); ask.textContent = '請她來做什麼'; this.pop.append(ask)
        for (const [value, name] of [['story', '聽故事'], ['trpg', '跑團']] as const) {
          const b = button(name, () => { this.purpose = value; this.render() }, 'text-btn')
          b.setAttribute('aria-pressed', String(this.purpose === value))
        }
      }
      for (const c of characters.filter(c => c.id !== character.id)) {
        const b = button('', () => { this.close(); void this.invite(c) }, 'invite-person')
        const dot = document.createElement('i'); dot.style.background = c.accent
        const name = document.createElement('b'); name.textContent = c.name
        const room = document.createElement('span'); room.textContent = c.room
        const label = document.createElement('small'); label.textContent = character.relations?.[c.id] || ''
        b.append(dot, name, room, label)
      }
    }
    const label = document.createElement('p'); label.textContent = '中途聊天'; this.pop.append(label)
    for (const [value, name] of CHATS) {
      const b = button(name, () => {
        this.chat = value; localStorage.setItem('together-chat', value)
        if (this.player.story) void this.position(this.player.story, this.player.index)
        this.render()
      }, 'text-btn')
      b.setAttribute('aria-pressed', String(this.chat === value))
    }
    if (this.visit) {
      if (this.active) button('跳過這段聊天', () => { this.skip(); this.close() }, 'text-btn')
      button(this.visit.status === 'leaving' || this.visit.status === 'arriving' ? '直接離開' : '請她回去', () => {
        this.close()
        void this.depart(this.visit?.status === 'leaving' || this.visit?.status === 'arriving')
      }, 'text-btn')
    }
  }

  async invite(guest: Character) {
    if (this.visit) return
    this.takeRoom()
    // With no book open she comes to the room, and stays for whichever book is opened next.
    const story = this.player.story
    const index = story ? this.player.index : 0
    const visit: Visit = { host: character.id, guest: guest.id, story_id: story?.id, heard_from: index, status: 'arriving',
      ...(!story && this.purpose === 'trpg' ? { purpose: 'trpg' } : {}) }
    this.visit = visit; this.restored = true; this.reported.clear(); this.arrivalSkipped = false; this.save()
    try {
      const body = { guest: guest.id, story_id: story?.id ?? null, purpose: visit.purpose,
        index, mid_story: !!story && (index > 0 || this.player.state === 'speaking'), chat: this.chat }
      const result = await this.request('/api/together/visit', body).catch(async (e) => {
        if ((e as { status?: number }).status !== 409) throw e
        // The server still has a guest this player does not show (invited from another window, or
        // left over from one): nobody here can send her home, so she goes now and the invitation stands.
        await this.request('/api/together/visit', { now: true }, 'DELETE')
        return this.request('/api/together/visit', body)
      })
      if (this.visit !== visit) return
      this.visit.status = result.status
      this.save()
      await this.pollVisit()
    } catch (e) { if (this.visit === visit) { this.visit = undefined; this.save(); this.error(e) } }
  }

  async depart(now = false, animate = false) {
    if (this.visit) this.takeRoom()
    if (!this.restored && this.visit) await this.restore()
    if (!this.visit) return
    const visit = this.visit
    const phase = visit.status
    this.skip()
    visit.status = now ? visit.status : 'leaving'; this.save()
    try {
      const result = await this.request('/api/together/visit', { now }, 'DELETE')
      if (this.visit !== visit) return
      if (now || result.status === 'left') {
        this.cancel(); this.visit = undefined; this.save(); await this.hideGuest(animate)
      } else await this.pollVisit()
    } catch (e) {
      if (this.visit !== visit) return
      visit.status = phase; this.save(); this.error(e)
    }
  }

  /** Ask the guest to go home, and wait until she has said goodbye and left. One who is still
   *  here after `limit` leaves without another word, and one who had not come in yet turns back. */
  async sendHome(limit = 90_000) {
    if (!this.visit) return
    if (this.visit.status === 'arriving') return this.depart(true)
    if (this.visit.status !== 'leaving') await this.depart()
    const start = performance.now()
    while (this.visit && performance.now() - start < limit) await wait(300)
    if (this.visit) await this.depart(true, true)
  }

  private async pollVisit() {
    const visit = this.visit
    // A guest settled in a room with no book open has nothing to wait for.
    if (!visit || !this.restored || this.polling || (!this.player.story && (visit.status ?? 'listening') === 'listening')) return
    this.polling = true
    try {
      const phase = visit.status
      const storyId = visit.story_id
      const data = await this.request(`${scope(storyId)}/segments?guest=${visit.guest}`, undefined, 'GET')
      if (this.visit !== visit || visit.story_id !== storyId || visit.status !== phase) return
      if (phase !== 'leaving') visit.status = data.status || phase
      this.save()
      if (!this.active && !this.player.interlude && ['idle', 'waiting', 'ended'].includes(this.player.state)) {
        const played = await this.player.duringInterlude(() => this.sentenceEnd())
        if (played && !this.player.interlude) this.transitionEnded()
      }
    } catch (e) { console.warn(e) }
    finally { this.polling = false }
  }

  private error(error: unknown) {
    console.warn(error)
    this.display({ speaker: character.id, emotion: 'worry', ja: '', zh: '一起聽暫時連不上，故事會繼續播放。', key: '' }, character)
  }

  async restore(storyId?: string, index?: number) {
    const visit = this.visit
    if (!visit || this.restored) return
    this.restoring ??= this.restoreVisit(visit, storyId ?? visit.story_id, index)
    await this.restoring
  }

  private async restoreVisit(visit: Visit, storyId?: string, index?: number) {
    try {
      const restored = await this.request('/api/together/visit', { guest: visit.guest, story_id: storyId ?? null,
        index, idle: index === undefined, heard_from: visit.story_id === storyId ? visit.heard_from : index,
        status: visit.status, chat: this.chat, purpose: visit.purpose, restore: true })
      if (this.visit !== visit) return
      visit.story_id = restored.story_id ?? undefined
      visit.heard_from = restored.heard_from
      visit.status = restored.status
      if (visit.status !== 'arriving') await this.showGuest(characters.find(c => c.id === visit.guest)!)
      this.save()
    } catch (e) {
      if (this.visit === visit) { this.visit = undefined; this.save(); this.error(e) }
    } finally { this.restored = true }
  }

  async position(story: StoryData, index: number) {
    this.update()
    if (this.storyId !== story.id) {
      this.cancel()
      this.storyId = story.id
    }
    if (this.visit && !this.restored) await this.restore(story.id, index)
    if (this.storyId !== story.id) return
    if (this.visit) {
      if (this.visit.story_id !== story.id) {
        this.visit.story_id = story.id; this.visit.heard_from = index; this.save()
      }
      // Settled: the server may start the ending discussion before the last line of an ongoing book.
      try { this.remember(story.id, await this.request(`/api/together/${encodeURIComponent(story.id)}/position`, { index, chat: this.chat, settled: !this.writing() })) }
      catch (e) { this.error(e) }
    }
  }

  async sentenceEnd() {
    const story = this.player.story
    const visit = this.visit
    if (!this.restored || !visit || visit.status === 'listening' || !visit.status) return false
    const storyId = visit.story_id
    const ident = visit.status === 'arriving' ? 'enter' : 'leave'
    // In a room with no book open she comes in once the room is quiet.
    if (ident === 'enter' && !story && this.busy()) return false
    const serial = this.serial
    try {
      const data = await this.request(`${scope(storyId)}/segments?guest=${visit.guest}`, undefined, 'GET')
      if (this.visit !== visit) return false
      let segment: Segment | undefined = data.segments[ident]
      // A guest on her way: the host pauses after this sentence until both openings are recorded.
      // With no story to hold up, the room simply carries on until she is ready.
      if (!recorded(segment) && ident === 'enter' && story && !this.arrivalSkipped)
        segment = await this.awaitArrival(storyId, visit)
      if (this.visit !== visit || visit.story_id !== storyId || serial !== this.serial || !recorded(segment)) return false
      if (ident === 'enter') {
        const heard = story ? this.player.index + (this.player.state === 'loading' ? 0 : 1) : visit.heard_from
        await this.request(`${scope(storyId)}/position`, {
          index: heard, entered: true, chat: this.chat, settled: !this.writing(),
        })
        if (this.visit !== visit || serial !== this.serial) return false
        visit.heard_from = heard; visit.status = 'listening'; this.save()
        await this.showGuest(characters.find(c => c.id === visit.guest)!)
        // She should be on stage before her first line: wait for the rig, then the slide-in.
        if (this.guestSprite.stage) {
          await Promise.race([this.guestSprite.stage.ready.catch(() => {}), wait(8000)])
          await wait(650)
        }
        if (this.visit !== visit || serial !== this.serial) return false
      }
      await this.playLines(ident, storyId)
      if (ident === 'leave' && this.visit === visit && serial === this.serial) await this.depart(true, true)
      return true
    } catch (e) { this.error(e); return false }
  }

  private async awaitArrival(story: string | undefined, visit: Visit): Promise<Segment | undefined> {
    const who = characters.find(c => c.id === visit.guest)!
    const controller = this.controller = new AbortController()
    const start = performance.now()
    this.active = true; this.paused = false
    try {
      while (!controller.signal.aborted && this.visit === visit && performance.now() - start < ARRIVAL_WAIT) {
        this.display(undefined, who, true, `${who.name} 正在過來…`)
        const segment = await this.segment(story, 'enter', controller.signal)
        if (recorded(segment)) return segment
        await wait(500)
      }
    } catch (e) { if (!controller.signal.aborted) throw e }
    finally { this.active = false }
    this.arrivalSkipped = true
    return undefined
  }

  async beforeVoice() {
    this.ahead = true
    try {
      if (!this.restored && this.restoring) await this.restoring
      const greeted = await this.sentenceEnd()
      return greeted || await this.waitForChapter() || await this.reread()
    } finally { this.ahead = false }
  }

  /** True while lines play before the player's current line is voiced, so the history puts them ahead of it. */
  private ahead = false

  /** The story the player just opened at its first line; its re-read opening is still to come. */
  private rereadFor = ''
  opened(story: StoryData, start: number) { this.rereadFor = start === 0 ? story.id : '' }

  /** Before telling a book she told before from the top, the host says her fixed line about it.
   *  With a guest in the room the visit's own lines already cover it. */
  private async reread() {
    const story = this.player.story
    if (!story || this.rereadFor !== story.id || this.player.index !== 0) return false
    this.rereadFor = ''
    if (this.visit) return false
    const serial = this.serial
    const controller = this.controller = new AbortController()
    this.active = true; this.paused = this.player.paused
    let shown = false
    // The answer is immediate; the note only shows when the server is slow to reply.
    const note = setTimeout(() => { shown = true; this.display(undefined, character, true, `${character.name}翻開這本書…`) }, 400)
    let lines: TogetherLine[] = []
    try {
      const data = await this.request(`/api/stories/${encodeURIComponent(story.id)}/reread`, {}, 'POST', controller.signal)
      lines = (data.lines ?? []).map((line: TogetherLine) => ({ ...line, speaker: character.id, url: `/api/voice/${line.key}` }))
    } catch (e) { if (!controller.signal.aborted) console.warn(e) }
    finally { clearTimeout(note) }
    try {
      if (controller.signal.aborted || serial !== this.serial || this.player.story !== story || !lines.length) return shown
      this.paused = this.player.paused; this.replayThrough = lines.length
      for (this.lineIndex = 0; !controller.signal.aborted && this.lineIndex < lines.length;) {
        this.nextIndex = undefined
        await this.playOne(lines[this.lineIndex], controller.signal, 'reread', this.lineIndex, false)
        this.lineIndex = this.nextIndex ?? this.lineIndex + 1
      }
      return true
    } finally {
      if (serial === this.serial) { this.active = false; this.mix.setSpeaking(false); this.setSpeaker() }
    }
  }

  private async waitForChapter() {
    const { story, index } = this.player
    const visit = this.visit
    const guest = this.guest
    const part = story?.items[index]?.part
    if (!story || !guest || !visit || visit.status !== 'listening' || part === undefined || story.items[index - 1]?.part === part)
      return false
    const prepared = this.preparedChapter
    if (prepared?.visit === visit && prepared.story === story.id && prepared.part === part) return false
    this.preparedChapter = { visit, story: story.id, part }
    const serial = this.serial
    const controller = this.controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(CHAPTER_WAIT)])
    const started = performance.now()
    this.active = true; this.paused = this.player.paused
    let shown = false
    try {
      let data: ChapterStatus = await this.request(`/api/together/${encodeURIComponent(story.id)}/position`,
        { index, chat: this.chat, settled: !this.writing() }, 'POST', signal)
      this.remember(story.id, data)
      const note = () => {
        if (!shown) this.display(undefined, guest, true, `${character.name} 和 ${guest.name} 正在小聲商量這一章要聊什麼…`)
        shown = true
      }
      const waiting = () => !signal.aborted && this.visit === visit && performance.now() - started < CHAPTER_WAIT
      // The two of them first pick where in this part they will speak up; its stops are known only then.
      while (waiting() && data.planning?.includes(part)) {
        note()
        await wait(500)
        if (!waiting()) break
        data = await this.request(`/api/together/${encodeURIComponent(story.id)}/segments?guest=${visit.guest}`, undefined, 'GET', signal)
        this.remember(story.id, data)
      }
      // The server writes the whole 集 ahead; a new part waits only for its own first chat.
      const ident = data.chapter_chats?.find(id => story.items[data.segments?.[id]?.index ?? -1]?.part === part)
      if (!ident) return shown
      let segment = data.segments?.[ident]
      while (waiting()) {
        if (recorded(segment) || segment?.status === 'failed'
            || (ident === 'end' && hasEndingOpening(recordedOpening(segment?.lines ?? [])))) break
        note()
        if (signal.aborted) break
        await wait(500)
        if (signal.aborted || performance.now() - started >= CHAPTER_WAIT) break
        segment = await this.segment(story.id, ident, signal)
      }
    } catch (e) {
      if (!signal.aborted) console.warn(e)
    } finally {
      if (serial === this.serial) this.active = false
    }
    return shown
  }

  private save() {
    try {
      if (this.visit) localStorage.setItem(VISIT_KEY, JSON.stringify(this.visit))
      else localStorage.removeItem(VISIT_KEY)
    } catch {}
    this.update()
  }

  async showGuest(guest: Character) {
    this.guestSprite.show(guest)
    this.setSpeaker(this.speaker)
    this.update()
  }

  async hideGuest(animate = true) {
    const hiding = this.guestSprite.hide(animate)
    if (this.speaker !== this.secondSprite.guest?.id) this.setSpeaker()
    await hiding
    this.update()
  }

  /** The extra player has a sprite but no visit state. */
  async presentSecond(guest?: Character) {
    if (guest) {
      this.secondSprite.show(guest)
      this.setSpeaker(this.speaker)
    } else {
      const hiding = this.secondSprite.hide(true)
      if (this.speaker !== this.guest?.id) this.setSpeaker()
      await hiding
    }
  }

  setSpeaker(id = character.id, emotion?: string) {
    this.speaker = id
    const guestSpeaking = id === this.guest?.id || id === this.secondSprite.guest?.id
    $('#character').classList.toggle('listening', guestSpeaking)
    this.guestSprite.setSpeaker(id, emotion)
    this.secondSprite.setSpeaker(id, emotion)
  }

  frame(mouth: number) {
    this.guestSprite.frame(mouth)
    this.secondSprite.frame(mouth)
    return this.speaker === character.id ? mouth : 0
  }

  cancel() {
    this.serial++
    this.controller?.abort(); this.skipLine?.()
    if (this.active) { this.mix.voice.pause(); this.mix.setSpeaking(false) }
    this.active = false
    this.setSpeaker()
  }

  skip() { this.controller?.abort(); this.skipLine?.() }

  controls(action: 'pause' | 'next' | 'prev') {
    if (!this.active) return false
    if (action === 'pause') {
      this.paused = !this.paused
      this.player.paused = this.paused
      if (this.paused) { this.mix.voice.pause(); this.mix.setSpeaking(false) }
      else if (this.playingLine) { this.mix.setSpeaking(true); void this.mix.voice.play().catch(() => this.skipLine?.()) }
      $('#btn-play').classList.toggle('paused', this.paused)
    } else {
      if (!this.playingLine) { if (action === 'next') this.skip(); return true }
      if (action === 'prev') this.replayThrough = Math.max(this.replayThrough, this.lineIndex)
      this.nextIndex = Math.max(0, this.lineIndex + (action === 'next' ? 1 : -1))
      this.skipLine?.()
    }
    return true
  }

  private remember(story: string, data: { segments?: Record<string, { kind?: string, index?: number }> } | undefined) {
    if (!data?.segments) return
    this.points = Object.fromEntries(Object.entries(data.segments)
      .filter(([, p]) => typeof p.index === 'number' && typeof p.kind === 'string')
      .map(([id, p]) => [id, { kind: p.kind!, index: p.index! }]))
    this.pointsStory = story
  }

  async boundary(story: StoryData, index: number, ending: boolean) {
    if (!this.guest || !this.visit || (this.visit.status && this.visit.status !== 'listening') || index < this.visit.heard_from) return
    let ident = ''
    if (ending) ident = 'end'
    else if (this.chat !== 'ending_only') {
      if (this.pointsStory !== story.id) {
        try { this.remember(story.id, await this.request(`/api/together/${encodeURIComponent(story.id)}/segments?guest=${this.visit.guest}`, undefined, 'GET')) }
        catch { return }
      }
      const found = Object.entries(this.points).find(([, p]) => p.index === index && p.kind !== 'ending')
      if (found) ident = found[0]
    }
    if (!ident) return
    const controller = this.controller = new AbortController()
    const serial = this.serial
    this.active = true; this.paused = false; this.replayThrough = -1
    // A quick remark stays inside the chapter; only the ending discussion gets its own label.
    if (ending) $('#story-part').textContent = '讀後心得'
    try {
      await this.request(`/api/together/${encodeURIComponent(story.id)}/position`, { index, chat: this.chat, settled: ending || !this.writing() }, 'POST', controller.signal)
      const start = performance.now()
      let segment: Segment | undefined
      let partialLength: number | undefined
      do {
        segment = await this.segment(story.id, ident, controller.signal)
        if (recorded(segment)) break
        const lines = segment?.lines ?? []
        const opening = recordedOpening(lines)
        const failed = segment?.status === 'failed'
        if (ending && !failed && hasEndingOpening(opening)) break
        const timedOut = performance.now() - start >= (ending ? 60_000 : QUIP_WAIT)
        if ((failed || timedOut) && ((ending && failed) || hasBothSpeakers(opening))) {
          partialLength = opening.length
          break
        }
        if (timedOut || (failed && !hasBothSpeakers(lines))) return
        this.display(undefined, this.guest, true)
        await wait(250)
      } while (!controller.signal.aborted)
      if (controller.signal.aborted) return
      let next = 0
      let waitingSince = performance.now()
      while (!controller.signal.aborted && serial === this.serial) {
        segment = await this.segment(story.id, ident, controller.signal)
        const lines = segment?.lines ?? []
        const partial = partialLength !== undefined || segment?.status === 'failed'
        const available = partial ? recordedOpening(lines) : lines
        const line = next < (partialLength ?? Infinity) ? available[next] : undefined
        if (line) {
          this.lineIndex = next; this.nextIndex = undefined
          await this.playOne(line, controller.signal, ident, next, next > this.replayThrough)
          next = this.nextIndex ?? next + 1
          waitingSince = performance.now()
        } else if (!partial && segment?.status === 'ready') break
        else {
          if (partial || performance.now() - waitingSince >= 20_000) {
            if (ending) {
              const wrap = await this.segment(story.id, 'wrap', controller.signal)
              for (const [i, line] of (wrap?.lines || []).entries()) await this.playOne(line, controller.signal, 'wrap', i)
            }
            break
          }
          this.display(undefined, this.guest, true); await wait(250)
        }
      }
    } catch (e) { if (!controller.signal.aborted) this.error(e) }
    finally {
      if (serial === this.serial) {
        this.active = false; this.mix.voice.pause(); this.mix.setSpeaking(false); this.setSpeaker()
        // Going straight on with the story: a neutral face in between would only flash by.
        this.rest(ending ? undefined : this.player.story?.items[index + 1]?.emotion)
        await this.request(`/api/together/${encodeURIComponent(story.id)}/position`, { index: index + 1, played: ident }).catch(() => {})
        await this.sentenceEnd()
      }
    }
  }

  private async segment(story: string | undefined, ident: string, signal: AbortSignal): Promise<Segment | undefined> {
    return (await this.request(`${scope(story)}/segments?guest=${this.visit!.guest}`, undefined, 'GET', signal)).segments[ident]
  }

  private async playLines(ident: string, storyId?: string) {
    const controller = this.controller = new AbortController()
    const serial = this.serial
    this.active = true; this.paused = false; this.replayThrough = -1
    let waitingSince = performance.now()
    try {
      for (this.lineIndex = 0; !controller.signal.aborted;) {
        const segment = await this.segment(storyId, ident, controller.signal)
        const line = segment?.lines[this.lineIndex]
        if (!line) {
          if (segment?.status === 'ready' || performance.now() - waitingSince >= (ident === 'enter' ? ARRIVAL_WAIT : 30_000)) break
          await wait(250); continue
        }
        this.nextIndex = undefined
        await this.playOne(line, controller.signal, ident, this.lineIndex, this.lineIndex > this.replayThrough, storyId)
        this.lineIndex = this.nextIndex ?? this.lineIndex + 1
        waitingSince = performance.now()
      }
    } catch (e) { if (!controller.signal.aborted) throw e }
    finally {
      this.active = false; this.mix.setSpeaking(false); this.setSpeaker()
      // Cancelled means the story already took the stage back, with its own face.
      if (serial === this.serial) this.rest(this.storyFace())
    }
  }

  /** The face of the story line the host reads once the room's own lines are over: the one about
   *  to be voiced, or the next when the story carries on by itself. None with no book open. */
  private storyFace() {
    const p = this.player
    const stays = this.ahead || p.state === 'loading' || !p.autoplay || p.paused
    return p.story?.items[p.index + (stays ? 0 : 1)]?.emotion
  }

  private async playOne(line: TogetherLine, signal: AbortSignal, segment: string, index: number, report = true,
    storyId = this.player.story?.id) {
    if (signal.aborted) return
    const audioUrl = line.url ?? `${scope(storyId)}/audio/${line.speaker}/${line.key}`
    const loading = new AbortController()
    const abort = () => loading.abort()
    signal.addEventListener('abort', abort, { once: true })
    this.playingLine = true
    this.skipLine = abort
    const who = characters.find(c => c.id === line.speaker)!
    this.setSpeaker(who.id, line.emotion)
    this.display(line, who, false, undefined, segment === 'reread' ? '開場' : undefined)
    let url: string | undefined
    let finished = false
    try {
      const response = await fetch(audioUrl, { signal: loading.signal, cache: 'no-store' })
      if (!response.ok) throw new Error('對話語音暫時無法播放')
      url = URL.createObjectURL(await response.blob())
      if (signal.aborted || loading.signal.aborted) return
      await new Promise<void>((resolve) => {
        const ended = () => { finished = true; done() }
        const done = () => {
          this.playingLine = false
          this.mix.voice.removeEventListener('ended', ended)
          this.mix.voice.removeEventListener('error', done)
          signal.removeEventListener('abort', done)
          this.skipLine = undefined
          this.mix.voice.pause(); this.mix.setSpeaking(false); resolve()
        }
        this.skipLine = done
        signal.addEventListener('abort', done, { once: true })
        this.mix.voice.addEventListener('ended', ended, { once: true })
        this.mix.voice.addEventListener('error', done, { once: true })
        this.mix.voice.src = url!
        if (!this.paused) { this.mix.setSpeaking(true); void this.mix.voice.play().catch(done) }
      })
      if (finished) {
        this.history(line, audioUrl, this.ahead)
        const key = `${storyId}:${segment}:${index}`
        if (report && !this.reported.has(key)) {
          await this.request(`${scope(storyId)}/played`, { segment, line: index })
          this.reported.add(key)
        }
      }
    } catch (error) {
      if (!loading.signal.aborted) throw error
    } finally {
      this.playingLine = false
      this.skipLine = undefined
      signal.removeEventListener('abort', abort)
      if (url) URL.revokeObjectURL(url)
    }
  }
}
