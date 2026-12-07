import { character, characters } from './character'
import type { Character } from './character'
import type { AudioMix } from './audio'
import { ClipCache } from './clips'
import { parseRoll, TUMBLE_MS } from './dice'

/** Playback for AI 跑團. */
export interface PairLine {
  speaker: string
  emotion: string
  ja: string
  zh: string
  key: string
  /** A dice result at the table: shown for a moment, never spoken. */
  dice?: boolean
  recap?: boolean
}
export interface PairTurn { speaker: string, kind: string, lines: PairLine[], place?: string }
export interface PairState {
  id: string
  guest: string
  second?: string
  status: string
  turns: PairTurn[]
  heard: number
  next: { speaker: string, kind: string } | null
}
export interface PairView { state: PairState | null }
/** A line in playback order, with its place and source turn in the game. */
export interface PairPlayLine extends PairLine { place: string, turnIndex: number, lineIndex: number }

export interface PairHooks {
  /** A line starts (or, without one, someone is still writing: `note` says who). */
  show: (line: PairPlayLine | undefined, who: Character, note?: string) => void
  /** Put a player on stage (undefined clears that slot). */
  present: (guest: Character | undefined, slot: 'guest' | 'second') => Promise<void> | void
  /** Who is talking now, for the lit-up speaker and the mouth. */
  speaking: (id: string, emotion?: string) => void
  /** Everything written has been heard and the story is finished. */
  finished: (state: PairState) => void
  /** Playback ran out before the end: the writing was stopped or went wrong. */
  stopped: (state: PairState | null) => void
  changed: () => void
  /** What the box says while the next turn is being written. */
  thinking?: (writer: Character, kind: string) => string
  /** A guest already in the room on a visit: she is not brought in, nor sent home afterwards. */
  visitor?: () => string | undefined
}

const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
const GAP_MS = 350
const DICE_MS = 2200

export abstract class PairPlayer {
  view: PairView = { state: null }
  active = false
  paused = false
  /** The guest standing in the room for a game (stays until a story or a visit takes over). */
  onStage?: Character
  secondOnStage?: Character
  protected serial = 0
  private index = 0
  private nextIndex?: number
  private skipLine?: () => void
  private playing = false
  private loading = false
  private prefetched = new ClipCache()

  constructor(protected mix: AudioMix, protected hooks: PairHooks, protected api: string) {
    void this.refresh()
    setInterval(() => {
      if (this.busy && !this.active) void this.refresh()
    }, 2000)
  }

  get state() { return this.view.state }
  get busy() { return this.state?.status === 'writing' }
  get guest() { return characters.find(c => c.id === this.state?.guest) }
  get second() { return characters.find(c => c.id === this.state?.second) }
  get unheard() { return !!this.state && this.state.heard < this.lines.length }

  get lines(): PairPlayLine[] {
    const out: PairPlayLine[] = []
    const turns = this.state?.turns ?? []
    for (const [turnIndex, turn] of turns.entries()) {
      const place = turn.place ?? ''
      for (const [lineIndex, l] of turn.lines.entries()) out.push({ ...l, speaker: l.speaker ?? turn.speaker, place, turnIndex, lineIndex })
    }
    return out
  }

  /** The line in the box (the next one to hear once listening has stopped). */
  get position() { return this.index }

  /** Where a line's voice is served from. */
  clipUrl(line: PairLine) { return `${this.api}/audio/${line.speaker}/${line.key}` }

  protected async request(path: string, body?: object, method = 'POST') {
    const r = await fetch(path, { method, headers: { 'Content-Type': 'application/json' }, ...(body ? { body: JSON.stringify(body) } : {}) })
      .catch(() => { throw new Error('連不上故事伺服器，這一步還沒送出去。等伺服器回來再按一次。') })
    const data = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(data.detail?.message || data.detail || `跑團暫時連不上（${r.status}）`)
    return data
  }

  abstract refresh(): Promise<void>

  protected take(view: PairView) {
    this.view = view
    this.hooks.changed()
  }

  async stopWriting() { this.take(await this.request(`${this.api}/stop`)) }
  async discard() {
    this.interrupt()
    this.take(await this.request(this.api, undefined, 'DELETE'))
  }

  /** Listen from a line (by default where the listener left off). */
  async play(from = this.state?.heard ?? 0) {
    if (!this.state) return
    const serial = ++this.serial
    this.skipLine?.()
    this.index = Math.max(0, Math.min(from, this.lines.length))
    this.active = true
    this.paused = false
    // A guest on a visit is already standing there; only a partner called in for this is staged.
    this.onStage = this.hooks.visitor?.() === this.guest?.id ? undefined : this.guest
    const hadSecond = this.secondOnStage
    this.secondOnStage = this.second
    if (this.onStage || this.secondOnStage || hadSecond) {
      await Promise.all([
        this.onStage && this.hooks.present(this.onStage, 'guest'),
        (this.secondOnStage || hadSecond) && this.hooks.present(this.secondOnStage, 'second'),
      ])
    }
    // Coming back with everything heard and nobody writing (a reload while the game waits for the
    // listener): the box takes up the last line again instead of staying empty.
    const said = this.lines
    const last = said.at(-1)
    const lastWho = last?.speaker === 'user' ? { ...character, id: 'user', name: '你' } : characters.find(c => c.id === last?.speaker)
    if (serial === this.serial && last && lastWho && this.index >= said.length && !this.busy)
      this.hooks.show(last, lastWho)
    let finished = false
    let back = false
    try {
      while (serial === this.serial) {
        const lines = this.lines
        const line = lines[this.index]
        const who = line?.speaker === 'user' ? { ...character, id: 'user', name: '你' } : characters.find(c => c.id === line?.speaker)
        // A recap is there to remind the listener who is coming back to a game still being played.
        // Once it has been heard past (listening again, a game called back from the records) it is
        // stepped over, in whichever direction the listener was going.
        if (line?.recap && this.index < this.state.heard) {
          this.index += back && this.index > 0 ? -1 : 1
          continue
        }
        if (line && who) {
          this.nextIndex = undefined
          const done = await this.playOne(line, who, lines[this.index + 1], serial)
          if (serial !== this.serial) break
          back = this.nextIndex !== undefined && this.nextIndex < this.index
          this.index = this.nextIndex ?? this.index + 1
          if (done || this.nextIndex !== undefined) void this.report(this.index)
          continue
        }
        if (this.busy) {
          const writer = characters.find(c => c.id === this.state?.next?.speaker) ?? character
          this.hooks.speaking(writer.id, 'think')
          const kind = this.state?.next?.kind ?? ''
          this.hooks.show(undefined, writer, this.hooks.thinking?.(writer, kind)
            ?? `${writer.name}在想接下來發生什麼…`)
          await wait(900)
          if (serial === this.serial) await this.refresh()
          continue
        }
        finished = this.state?.status === 'done'
        break
      }
    }
    catch (e) { console.warn(e) }
    finally {
      if (serial === this.serial) {
        this.active = false
        this.mix.talk.pause()
        this.mix.setSpeaking(false)
        this.hooks.speaking(character.id)
        if (finished && this.state) this.hooks.finished(this.state)
        else this.hooks.stopped(this.state)
        this.hooks.changed()
      }
    }
  }

  /** Stop listening (the writing goes on); the place is kept for 繼續聽. */
  interrupt() {
    this.serial++
    if (!this.active) return
    this.skipLine?.()
    this.active = false
    this.mix.talk.pause()
    this.mix.setSpeaking(false)
    this.hooks.speaking(character.id)
    this.hooks.changed()
  }

  /** A story or a visiting guest takes the room back. */
  async release() {
    this.interrupt()
    const guest = this.onStage
    const second = this.secondOnStage
    this.onStage = this.secondOnStage = undefined
    await Promise.all([
      guest && guest.id !== this.hooks.visitor?.() && this.hooks.present(undefined, 'guest'),
      second && this.hooks.present(undefined, 'second'),
    ])
  }

  controls(action: 'pause' | 'next' | 'prev') {
    if (!this.active) return false
    if (action === 'pause') {
      this.paused = !this.paused
      if (this.paused) { this.mix.talk.pause(); this.mix.setSpeaking(false) }
      else if (this.playing) { this.mix.setSpeaking(true); void this.mix.talk.play().catch(() => this.skipLine?.()) }
      document.querySelector('#btn-play')?.classList.toggle('paused', this.paused)
    }
    else {
      this.nextIndex = Math.max(0, this.index + (action === 'next' ? 1 : -1))
      this.skipLine?.()
    }
    return true
  }

  /** Fraction of the current line already spoken, for the typewriter subtitle. */
  spoken() {
    const a = this.mix.talk
    if (!this.playing) return this.loading ? 0 : 1
    return a.duration ? Math.min(1, (a.currentTime / a.duration) * 1.12) : 0
  }

  private async report(heard: number) {
    if (!this.state || heard <= this.state.heard) return
    this.state.heard = heard
    await this.request(`${this.api}/heard`, { heard }).catch(() => {})
  }

  private hold(paused: boolean) {
    this.paused = paused
    document.querySelector('#btn-play')?.classList.toggle('paused', paused)
  }

  private url(line: PairLine) {
    return this.prefetched.get(`${line.speaker}/${line.key}`, this.clipUrl(line))
  }

  /** Returns whether the line was heard to the end. */
  private async playOne(line: PairPlayLine, who: Character, next: PairLine | undefined, serial: number) {
    this.hooks.speaking(who.id === 'user' ? character.id : who.id, line.emotion)
    this.hooks.show(line, who)
    if (line.recap) {
      // Read, not heard, and at the listener's own pace: it waits like a pause until play is
      // pressed. Stepping to another line lets go of the pause with it.
      let skipped = false
      this.skipLine = () => { skipped = true }
      this.hold(true)
      while (this.paused && !skipped && serial === this.serial) await wait(100)
      this.skipLine = undefined
      if (skipped && serial === this.serial) this.hold(false)
      return !skipped
    }
    if (line.dice) {
      // Nothing to hear: the result stays up for a moment, or until it is skipped.
      // A roll is watched first: the dice tumble, then the result is read.
      const skipped = await Promise.race([wait(parseRoll(line.zh) ? TUMBLE_MS + DICE_MS : DICE_MS).then(() => false), new Promise<boolean>((resolve) => { this.skipLine = () => resolve(true) })])
      this.skipLine = undefined
      while (this.paused && !skipped && serial === this.serial) await wait(200)
      return !skipped
    }
    let skipped = false
    // Skipping must not wait for a line still being recorded.
    const skip = new Promise<undefined>((resolve) => {
      this.skipLine = () => { skipped = true; resolve(undefined) }
    })
    let src: string
    this.loading = true
    try {
      const pending = this.url(line)
      const got = await Promise.race([pending, skip])
      if (!got) {
        void pending.then(URL.revokeObjectURL, () => {})
        return false
      }
      src = got
    }
    catch (e) {
      console.warn(e)
      await wait(GAP_MS * 3)
      return false
    }
    finally {
      this.loading = false
      this.prefetched.forget(`${line.speaker}/${line.key}`)
    }
    if (next && !next.dice) void this.url(next).catch(() => {})
    if (skipped || serial !== this.serial) { URL.revokeObjectURL(src); return false }
    const audio = this.mix.talk
    const heard = await new Promise<boolean>((resolve) => {
      const finish = (ok: boolean) => {
        audio.removeEventListener('ended', ended)
        audio.removeEventListener('error', failed)
        this.playing = false
        this.skipLine = undefined
        audio.pause()
        this.mix.setSpeaking(false)
        resolve(ok)
      }
      const ended = () => finish(true)
      const failed = () => finish(false)
      this.skipLine = () => finish(false)
      audio.addEventListener('ended', ended, { once: true })
      audio.addEventListener('error', failed, { once: true })
      audio.src = src
      this.playing = true
      if (!this.paused) { this.mix.setSpeaking(true); void audio.play().catch(failed) }
    })
    URL.revokeObjectURL(src)
    if (heard && serial === this.serial) await wait(GAP_MS)
    return heard
  }
}

