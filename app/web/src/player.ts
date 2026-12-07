import type { AudioMix } from './audio'
import type { CharacterStage } from './stage'

/** Tell the server a recording was played to its end (a book line, or one of her chat lines). */
export function reportHeard(what: { story_id: string, index: number } | { mode: string, key: string }) {
  void fetch('/api/stats/heard', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(what),
  }).catch(() => {})
}

export function isNovel(kind: string): boolean {
  return kind === 'syosetu' || kind === 'kakuyomu' || kind === 'cowrite'
}

export interface Line {
  index: number
  part: number
  ja: string
  zh: string
  emotion: string
  pause: number
  heading: { ja: string, zh: string } | null
  /** The picture of the original on screen while this line is read. */
  figure?: string | null
  key: string
  ready: boolean
}

export interface StoryProgress {
  index?: number
  total?: number
  finished?: boolean
}

/** A finished book has a place to resume only if there are new lines after its old ending. */
export function resumeAt(progress: StoryProgress | null | undefined, total: number): number | null {
  if (!progress?.finished)
    return progress?.index ?? 0
  const heard = progress.total ?? (progress.index === undefined ? total : progress.index + 1)
  return heard < total ? heard : null
}

export interface StoryData {
  id: string
  title: string
  title_ja?: string
  kind: 'original' | 'syosetu' | 'kakuyomu' | 'cowrite' | 'relay'
  status?: 'complete' | 'ongoing'
  genres?: string[]
  summary?: string
  source?: { site?: string, ncode?: string, work_id?: string, title?: string, author?: string, writer?: string, url?: string, chapters_covered?: number[], total_chapters?: number }
  est_minutes: number
  parts: { ja: string, zh: string, part: number, start: number }[]
  /** First part number of each writing session (the first book, then each continuation). */
  batches?: number[]
  items: Line[]
  progress?: StoryProgress | null
}

export type PlayerState = 'idle' | 'loading' | 'speaking' | 'gap' | 'waiting' | 'ended'

export interface PlayerEvents {
  sentenceEnd?: () => Promise<void>
  beforeVoice?: () => Promise<boolean>
  boundary?: (story: StoryData, index: number, ending: boolean) => Promise<void>
  position?: (story: StoryData, index: number) => void
  /** A story was (re)opened to play from `start`. */
  opened?: (story: StoryData, start: number) => void
  isWriting?: () => boolean
  stopped?: () => void
  cancelInterlude?: () => void
  line: (line: Line, story: StoryData) => void
  state: (state: PlayerState, paused: boolean) => void
  ended: (story: StoryData) => void
  reloaded: (story: StoryData) => void
  error: (message: string) => void
}

/** Plays a story line by line: fetch audio, speak, short gap, then the next line (or wait for a click). */
export class Player {
  story?: StoryData
  index = 0
  state: PlayerState = 'idle'
  paused = false
  autoplay = true
  interlude = false
  private token = 0
  private seq = 0
  private urls = new Map<number, Promise<string>>()
  private gapTimer = 0
  /** The line whose end (and any chat stop after it) has already been handled. */
  private settled = -1
  private gapLeft = 0
  private gapStarted = 0
  private abort = new AbortController()

  constructor(private mix: AudioMix, private stage: CharacterStage, private on: PlayerEvents) {
    mix.voice.addEventListener('ended', () => this.onVoiceEnded())
  }

  get line(): Line | undefined {
    return this.story?.items[this.index]
  }

  async open(id: string, start?: number) {
    this.stop()
    this.abort = new AbortController()
    const res = await fetch(`/api/stories/${encodeURIComponent(id)}`)
    if (!res.ok)
      throw new Error(`讀不到故事 ${id}`)
    this.story = await res.json() as StoryData
    this.paused = false
    const resume = resumeAt(this.story.progress, this.story.items.length) ?? 0
    const from = Math.max(0, Math.min(start ?? resume, this.story.items.length - 1))
    this.on.opened?.(this.story, from)
    this.play(from)
  }

  /** Re-read the current story, keeping position. Returns false when it could not be read. */
  async reload(): Promise<boolean> {
    const id = this.story?.id
    if (!id)
      return false
    try {
      const res = await fetch(`/api/stories/${encodeURIComponent(id)}`)
      if (!res.ok || this.story?.id !== id)
        return false
      const old = this.story.items
      this.story = await res.json() as StoryData
      // A rewritten part changes what a line number says; audio fetched for the old words goes.
      const items = this.story.items
      this.dropAudio(i => old[i]?.key !== items[i]?.key)
      this.on.reloaded(this.story)
      return true
    }
    catch {
      return false
    }
  }

  /** Forget fetched audio for the lines `stale` picks; the line on screen keeps its own. */
  private dropAudio(stale: (index: number) => boolean) {
    for (const [i, url] of this.urls) {
      if (stale(i) && i !== this.index) {
        void url.then(URL.revokeObjectURL, () => {})
        this.urls.delete(i)
      }
    }
  }

  stop() {
    this.on.stopped?.()
    this.token++
    this.abort.abort()
    clearTimeout(this.gapTimer)
    this.mix.voice.pause()
    this.mix.setSpeaking(false)
    for (const url of this.urls.values()) void url.then(URL.revokeObjectURL, () => {})
    this.urls.clear()
    this.story = undefined
    this.setState('idle')
  }

  private setState(state: PlayerState) {
    this.state = state
    this.on.state(state, this.paused)
  }

  /** A blob URL for line `i`'s audio; the caller revokes it. */
  async fetchAudio(i: number, signal = this.abort.signal): Promise<string> {
    const r = await fetch(`/api/stories/${encodeURIComponent(this.story!.id)}/audio/${i}`, { signal, cache: 'no-store' })
    if (!r.ok)
      throw new Error((await r.json().catch(() => ({}))).detail ?? `audio ${r.status}`)
    return URL.createObjectURL(await r.blob())
  }

  private audioUrl(i: number): Promise<string> {
    let p = this.urls.get(i)
    if (!p) {
      p = this.fetchAudio(i)
      p.catch(() => this.urls.delete(i))
      this.urls.set(i, p)
    }
    // Keep a small window of decoded lines around the current one.
    for (const [k, v] of this.urls) {
      if (k < i - 3 || k > i + 3) {
        void v.then(URL.revokeObjectURL, () => {})
        this.urls.delete(k)
      }
    }
    return p
  }

  async play(i: number) {
    if (this.interlude) {
      this.on.cancelInterlude?.()
      this.interlude = false
    }
    const story = this.story
    if (!story)
      return
    if (i >= story.items.length) {
      // Claude may still be writing later parts while this one plays; pick them up before ending.
      if (await this.reload() && i < this.story!.items.length) {
        void this.play(i)
        return
      }
      this.finish()
      return
    }
    const token = ++this.token
    clearTimeout(this.gapTimer)
    this.mix.voice.pause()
    this.index = Math.max(0, i)
    this.settled = -1
    const line = story.items[this.index]
    this.stage.setEmotion(line.emotion)
    this.on.line(line, story)
    this.on.position?.(story, this.index)
    this.setState('loading')
    this.saveProgress(this.index, false)
    let url: string
    try {
      url = await this.audioUrl(this.index)
    }
    catch (e) {
      if (token === this.token && !(e instanceof DOMException && e.name === 'AbortError')) {
        this.on.error(String((e as Error).message ?? e))
        this.setState('waiting')
      }
      return
    }
    if (token !== this.token)
      return
    const greeted = await this.duringInterlude(() => this.on.beforeVoice?.() ?? Promise.resolve(false))
    if (token !== this.token) return
    if (greeted) {
      // The chat left her face neutral; the line about to be read puts its own back.
      this.stage.setEmotion(line.emotion)
      this.on.line(line, story)
    }
    if (this.index + 1 < story.items.length)
      void this.audioUrl(this.index + 1).catch(() => {})
    this.mix.voice.src = url
    this.setState('speaking')
    if (!this.paused) {
      this.mix.setSpeaking(true)
      await this.mix.voice.play().catch(() => {})
    }
  }

  private async onVoiceEnded() {
    if (this.interlude) return
    this.mix.setSpeaking(false)
    const line = this.line
    if (!line || this.state !== 'speaking')
      return
    // Heard to its end, not skipped: this is what the room's listening time is made of.
    reportHeard({ story_id: this.story!.id, index: line.index })
    this.setState('gap')
    const token = this.token
    await this.duringInterlude(() => this.on.sentenceEnd?.() ?? Promise.resolve())
    if (token !== this.token) return
    this.gapLeft = line.pause * 1000
    if (!this.paused)
      this.runGap()
  }

  private runGap() {
    this.gapStarted = performance.now()
    const token = this.token
    this.gapTimer = window.setTimeout(() => {
      if (token !== this.token)
        return
      if (this.autoplay)
        void this.advance()
      else
        this.setState('waiting')
    }, this.gapLeft)
  }

  async duringInterlude<T>(task: () => Promise<T>): Promise<T> {
    this.interlude = true
    try { return await task() }
    finally { this.interlude = false }
  }

  private async advance() {
    const token = this.token
    const index = this.index
    if (!this.story) return
    // Keep progress on the last story sentence while the guest speaks or the writer finishes.
    while (index + 1 >= this.story.items.length && this.story.status === 'ongoing' && this.on.isWriting?.()) {
      await new Promise(resolve => setTimeout(resolve, 1000))
      if (token !== this.token) return
      await this.reload()
    }
    if (index + 1 >= this.story.items.length) await this.reload()
    if (token !== this.token || !this.story) return
    const ending = index + 1 >= this.story.items.length
    await this.duringInterlude(async () => {
      await this.on.sentenceEnd?.()
      if (token === this.token && this.story)
        await this.on.boundary?.(this.story, index, ending)
    })
    if (token !== this.token) return
    this.settled = index
    if (this.paused) { this.setState('waiting'); return }
    if (ending) this.finish()
    else void this.play(index + 1)
  }

  togglePause() {
    if (this.state === 'idle' || this.state === 'ended')
      return
    this.paused = !this.paused
    if (this.paused) {
      this.mix.voice.pause()
      this.mix.setSpeaking(false)
      if (this.state === 'gap') {
        clearTimeout(this.gapTimer)
        this.gapLeft = Math.max(0, this.gapLeft - (performance.now() - this.gapStarted))
      }
    }
    else if (this.state === 'speaking') {
      // A chat in between leaves her neutral; the line being resumed has its own face.
      if (this.line) this.stage.setEmotion(this.line.emotion)
      this.mix.setSpeaking(true)
      void this.mix.voice.play().catch(() => {})
    }
    else if (this.state === 'gap') {
      this.runGap()
    }
    else if (this.state === 'waiting') {
      void this.play(this.index + 1)
    }
    this.on.state(this.state, this.paused)
  }

  /** Leave a pause after the listener cut in: the sentence that was cut off starts over. */
  resume() {
    if (!this.paused)
      return
    if (this.state === 'speaking')
      this.mix.voice.currentTime = 0
    this.togglePause()
  }

  next() {
    if (!this.story)
      return
    this.paused = false
    // Skipping a line ends it as if heard out, so a chat stop after it still comes up;
    // the chat itself has its own skip.
    if (!this.interlude && this.settled !== this.index && ['loading', 'speaking', 'gap', 'waiting'].includes(this.state)) {
      ++this.token
      clearTimeout(this.gapTimer)
      this.mix.voice.pause()
      this.mix.setSpeaking(false)
      this.setState('gap')
      void this.advance()
      return
    }
    void this.play(this.index + 1)
  }

  prev() {
    if (!this.story)
      return
    this.paused = false
    // Like a music player: the first press restarts the line, a quick second one goes back.
    const t = this.mix.voice.currentTime
    void this.play(this.state === 'speaking' && t > 2 ? this.index : this.index - 1)
  }

  /** Fraction of the current line already spoken, for the typewriter subtitle. */
  spoken(): number {
    if (this.state === 'loading')
      return 0
    if (this.state !== 'speaking')
      return 1
    const v = this.mix.voice
    return v.duration ? Math.min(1, (v.currentTime / v.duration) * 1.12) : 0
  }

  private finish() {
    const story = this.story!
    this.token++
    this.setState('ended')
    this.saveProgress(story.items.length - 1, true)
    this.stage.setEmotion('neutral')
    this.on.ended(story)
  }

  private saveProgress(index: number, finished: boolean) {
    const story = this.story!
    void fetch(`/api/stories/${encodeURIComponent(story.id)}/progress`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // seq lets the server drop a stale update that arrives after a newer one.
      body: JSON.stringify({ index, total: story.items.length, finished, seq: Date.now() * 1000 + (++this.seq % 1000) }),
    }).catch(() => {})
  }
}
