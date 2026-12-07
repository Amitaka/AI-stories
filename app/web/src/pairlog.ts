import type { AudioMix } from './audio'
import { characters } from './character'
import type { PairPlayLine } from './pairplay'

const SPEAKER = '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3A4.5 4.5 0 0 0 14 7.97v8.05A4.47 4.47 0 0 0 16.5 12z"/></svg>'

/** What the two have said so far, for the scroll-back. */
export interface PairPast {
  /** The game the lines belong to. */
  key: string
  /** Every line before the one in the box, in the order it was heard. */
  lines: PairPlayLine[]
  /** Headings by line number (an episode begins there). */
  heads: Record<number, string>
  /** Where a line's voice is fetched from. */
  clip: (line: PairPlayLine) => string
  /** Nobody is talking right now, so a past line can be heard again. */
  quiet: boolean
}

/**
 * The scroll-back of an AI 跑團, in the same place as a story's: the box unrolls
 * upward with every line the two have said, each under its speaker's name, and each spoken line
 * can be heard again in her own voice while the playback is paused.
 */
export class PairLog {
  private readonly list: HTMLOListElement
  private drawn = ''
  private replaying?: { li: HTMLElement, url?: string, abort: AbortController }

  constructor(private box: HTMLElement, private mix: AudioMix, private past: () => PairPast | undefined,
    /** Light up who is heard again; without an id, hand the room back to the line in the box. */
    private speaker: (id?: string, emotion?: string) => void) {
    this.list = box.querySelector('#history ol')!
    mix.replay.addEventListener('ended', () => this.stop())
  }

  get open(): boolean {
    return this.box.classList.contains('pair-log')
  }

  get atBottom(): boolean {
    const l = this.list
    return l.scrollTop + l.clientHeight >= l.scrollHeight - 2
  }

  show() {
    if (this.open)
      return
    this.box.classList.add('pair-log')
    this.drawn = ''
    this.sync()
    this.list.scrollTop = this.list.scrollHeight
  }

  hide() {
    if (!this.open)
      return
    this.stop()
    this.box.classList.remove('pair-log')
    this.list.innerHTML = ''
  }

  scroll(dy: number) {
    this.list.scrollTop += dy
  }

  /** Redraw when the playback has moved on; stays at the newest line if it was there. */
  sync() {
    if (!this.open)
      return
    const past = this.past()
    const key = past ? `${past.key}|${past.lines.length}` : ''
    if (key === this.drawn)
      return this.update()
    this.stop()
    const stick = !this.drawn || this.atBottom
    const top = this.list.scrollTop
    this.drawn = key
    this.list.innerHTML = ''
    past?.lines.forEach((line, n) => {
      const head = past.heads[n]
      if (head) {
        const h = document.createElement('li')
        h.className = 'heading'
        h.textContent = head
        this.list.append(h)
      }
      const who = characters.find(c => c.id === line.speaker)
      const li = document.createElement('li')
      li.className = `line pair${line.dice ? ' dice' : ''}`
      li.innerHTML = '<div><small></small><p class="zh"></p><p class="ja"></p></div>'
      const name = li.querySelector('small')!
      name.textContent = line.speaker === 'user' ? '你' : who?.name ?? line.speaker
      name.style.color = who?.accent ?? ''
      li.querySelector('.zh')!.textContent = line.zh
      li.querySelector('.ja')!.textContent = line.dice ? '' : line.ja
      // A dice result was never spoken.
      if (!line.dice) {
        const again = document.createElement('button')
        again.type = 'button'
        again.className = 'replay'
        again.title = '再聽一次'
        again.innerHTML = SPEAKER
        again.onclick = () => void this.replay(line, li, past.clip(line))
        li.append(again)
      }
      this.list.append(li)
    })
    if (!this.list.querySelector('.line')) {
      const note = document.createElement('li')
      note.className = 'note'
      note.textContent = '這是第一句。'
      this.list.append(note)
    }
    this.update()
    this.list.scrollTop = stick ? this.list.scrollHeight : top
  }

  /** The speakers work only while nobody is talking; a replay stops when the playback goes on. */
  update() {
    if (!this.open)
      return
    const ok = !!this.past()?.quiet
    for (const b of this.list.querySelectorAll('button')) b.disabled = !ok
    if (!ok)
      this.stop()
  }

  private async replay(line: PairPlayLine, li: HTMLElement, url: string) {
    if (!this.past()?.quiet)
      return
    const again = this.replaying?.li === li
    this.stop()
    if (again)
      return // a second press on the playing line stops it
    const current = { li, abort: new AbortController() } as NonNullable<typeof this.replaying>
    this.replaying = current
    li.classList.add('loading')
    try {
      const response = await fetch(url, { signal: current.abort.signal, cache: 'no-store' })
      if (!response.ok) throw new Error('語音讀取失敗')
      current.url = URL.createObjectURL(await response.blob())
    }
    catch {
      if (this.replaying === current)
        this.stop()
      return
    }
    if (this.replaying !== current) {
      URL.revokeObjectURL(current.url)
      return
    }
    li.classList.replace('loading', 'playing')
    this.speaker(line.speaker, line.emotion)
    this.mix.replay.src = current.url
    this.mix.setSpeaking(true)
    await this.mix.replay.play().catch(() => this.stop())
  }

  stop() {
    const r = this.replaying
    if (!r)
      return
    this.replaying = undefined
    r.abort.abort()
    r.li.classList.remove('loading', 'playing')
    this.mix.replay.pause()
    this.mix.replay.removeAttribute('src')
    if (r.url)
      URL.revokeObjectURL(r.url)
    this.mix.setSpeaking(false)
    this.speaker()
  }
}
