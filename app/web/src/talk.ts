import type { AudioMix } from './audio'
import { ClipCache } from './clips'

/** One sentence the character says in 閒聊: Japanese is spoken, Chinese is the subtitle. */
export interface SpokenLine {
  key: string
  ja: string
  zh: string
  emotion: string
  /** Who says it, when it is not only the host talking: a guest answering a remark made mid-story. */
  speaker?: string
  /** Where the recording is served, when it is not the host's own chat voice. */
  url?: string
  /** At the writing desk: the paragraph of the manuscript this line reads. */
  paragraph?: string
}

export interface TalkHooks {
  /** A sentence starts (or starts loading): show its face and subtitle. */
  line: (line: SpokenLine) => void
  /** Everything queued has been said (`finished`), or it was stopped. */
  done: (finished: boolean) => void
  /** A sentence was played to its end (not stopped or skipped). */
  heard?: (line: SpokenLine) => void
  error: (message: string) => void
}

const GAP_MS = 350

/** Speaks chat replies sentence by sentence through its own audio element. */
export class TalkVoice {
  state: 'idle' | 'loading' | 'speaking' | 'gap' = 'idle'
  current?: SpokenLine
  private queue: SpokenLine[] = []
  private urls = new ClipCache()
  private token = 0
  private timer = 0
  private abort = new AbortController()
  /** Held where she is: the sentence stops mid-word and nothing after it starts until resumed. */
  paused = false

  constructor(private mix: AudioMix, private hooks: TalkHooks) {
    mix.talk.addEventListener('ended', () => this.onEnded(true))
  }

  get active() {
    return this.state !== 'idle'
  }

  /** Queue lines after whatever she is still saying. */
  say(lines: SpokenLine[]) {
    if (!lines.length)
      return
    this.queue.push(...lines)
    // Start downloading early: the server is already recording them.
    for (const l of this.queue.slice(0, 2)) void this.url(l).catch(() => {})
    if (this.state === 'idle')
      void this.next()
  }

  /** Say these lines again from the start, dropping anything in progress. */
  replay(lines: SpokenLine[]) {
    this.stop(false)
    this.say(lines)
  }

  stop(notify = true) {
    const was = this.active
    this.token++
    clearTimeout(this.timer)
    this.abort.abort()
    this.abort = new AbortController()
    this.queue = []
    this.paused = false
    this.mix.talk.pause()
    this.mix.setSpeaking(false)
    this.urls.clear()
    this.state = 'idle'
    this.current = undefined
    if (was && notify)
      this.hooks.done(false)
  }

  /** Hold her where she is; what is queued stays queued. */
  pause() {
    if (!this.active || this.paused)
      return
    this.paused = true
    clearTimeout(this.timer)
    if (this.state === 'speaking') {
      this.mix.talk.pause()
      this.mix.setSpeaking(false)
    }
  }

  /** Go on from where she was held: the rest of the sentence, or the next one. */
  resume() {
    if (!this.paused)
      return
    this.paused = false
    if (this.state === 'speaking') {
      this.mix.setSpeaking(true)
      void this.mix.talk.play().catch(() => this.onEnded())
    }
    else if (this.state === 'gap') {
      void this.next()
    }
  }

  /** Fraction of the current sentence already spoken, for the typewriter subtitle. */
  spoken(): number {
    if (this.state === 'loading')
      return 0
    if (this.state !== 'speaking')
      return 1
    const a = this.mix.talk
    return a.duration ? Math.min(1, (a.currentTime / a.duration) * 1.12) : 0
  }

  private url(line: SpokenLine): Promise<string> {
    return this.urls.get(line.key, line.url ?? `/api/voice/${line.key}`, this.abort.signal)
  }

  private async next() {
    const line = this.queue.shift()
    if (!line) {
      this.state = 'idle'
      this.current = undefined
      this.hooks.done(true)
      return
    }
    const token = ++this.token
    this.current = line
    this.state = 'loading'
    this.hooks.line(line)
    if (this.queue[0])
      void this.url(this.queue[0]).catch(() => {})
    let src: string
    try {
      src = await this.url(line)
    }
    catch (e) {
      if (token !== this.token || (e instanceof DOMException && e.name === 'AbortError'))
        return
      this.hooks.error(String((e as Error).message ?? e))
      this.state = 'gap'
      this.timer = window.setTimeout(() => token === this.token && void this.next(), GAP_MS)
      return
    }
    if (token !== this.token)
      return
    this.urls.forget(line.key)
    this.mix.talk.src = src
    this.state = 'speaking'
    // Held while it was loading: it starts when she is let go on.
    if (this.paused)
      return
    this.mix.setSpeaking(true)
    await this.mix.talk.play().catch(() => this.onEnded())
  }

  private onEnded(heard = false) {
    if (this.state !== 'speaking')
      return
    if (heard && this.current)
      this.hooks.heard?.(this.current)
    this.mix.setSpeaking(false)
    const src = this.mix.talk.src
    if (src.startsWith('blob:'))
      URL.revokeObjectURL(src)
    this.state = 'gap'
    if (this.paused)
      return
    const token = this.token
    this.timer = window.setTimeout(() => token === this.token && void this.next(), GAP_MS)
  }
}
