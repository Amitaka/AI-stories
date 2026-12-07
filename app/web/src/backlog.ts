import type { AudioMix } from './audio'
import type { Player } from './player'
import type { CharacterStage } from './stage'
import type { TogetherLine } from './together'
import { characters } from './character'

const SPEAKER = '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3A4.5 4.5 0 0 0 14 7.97v8.05A4.47 4.47 0 0 0 16.5 12z"/></svg>'

/**
 * Story scroll-back inside the subtitle box. Scrolling up unrolls the lines already told above the
 * current one, in a dim amber; scrolling down past the newest line rolls it back up. Each past line
 * has a speaker button to hear it again while the story is quiet.
 */
export class Backlog {
  private readonly wrap: HTMLElement
  private readonly list: HTMLOListElement
  private replaying?: { li: HTMLElement, url?: string, abort: AbortController }
  /** Which story is drawn, and how far: lines before `upTo`, plus the heading at `upTo`. */
  private drawn?: { id: string, upTo: number }
  /** Lines said around the story: `before` ones were said ahead of line `at` (a re-read opening, a
   *  guest's chapter talk), the rest after it. */
  private interludes: { story: string, at: number, before: boolean, line: TogetherLine, url: string }[] = []

  addInterlude(line: TogetherLine, url: string, before = false) {
    const story = this.player.story
    if (!story) return
    this.interludes.push({ story: story.id, at: this.player.index, before, line, url })
    this.drawn = undefined
    if (this.open) this.sync()
  }

  constructor(private box: HTMLElement, private player: Player, private mix: AudioMix, private stage: CharacterStage,
    private speaker?: (id?: string, emotion?: string) => void, private interludePaused?: () => boolean) {
    this.wrap = box.querySelector('#history')!
    this.list = this.wrap.querySelector('ol')!
    mix.replay.addEventListener('ended', () => this.stop())
    // Clicks in the history are for reading and replaying, never for advancing the story.
    this.wrap.addEventListener('click', e => e.stopPropagation())
  }

  get open(): boolean {
    return this.box.classList.contains('history')
  }

  /** Replays only make sense while the story itself is quiet. */
  get canReplay(): boolean {
    const { player } = this
    if (player.interlude) return this.interludePaused?.() ?? false
    return player.paused || player.state === 'waiting' || player.state === 'ended'
  }

  get atBottom(): boolean {
    const l = this.list
    return l.scrollTop + l.clientHeight >= l.scrollHeight - 2
  }

  show() {
    if (this.open)
      return
    this.drawn = undefined
    this.box.classList.add('history')
    this.sync()
    this.list.scrollTop = this.list.scrollHeight
  }

  hide() {
    if (!this.open)
      return
    this.stop()
    this.box.classList.remove('history')
  }

  scroll(dy: number) {
    this.list.scrollTop += dy
  }

  /** Draw every line told before the current one (the current one is the box's own line). */
  sync() {
    const story = this.player.story
    const upTo = story ? Math.min(this.player.index, story.items.length - 1) : -1
    if (this.drawn?.id === story?.id && this.drawn?.upTo === upTo)
      return
    this.stop()
    const stick = this.atBottom
    const top = this.list.scrollTop
    this.list.innerHTML = ''
    this.drawn = story && { id: story.id, upTo }
    for (const line of story?.items.slice(0, upTo + 1) ?? []) {
      this.appendInterludes(story!.id, line.index, true)
      if (line.heading) {
        const h = document.createElement('li')
        h.className = 'heading'
        h.textContent = line.heading.zh
        this.list.append(h)
      }
      if (line.index === upTo) {
        this.appendInterludes(story!.id, line.index, false)
        break
      }
      const li = document.createElement('li')
      li.className = 'line'
      li.innerHTML = `<div><p class="zh"></p><p class="ja"></p></div><button class="replay" title="再聽一次">${SPEAKER}</button>`
      li.querySelector('.zh')!.textContent = line.zh
      li.querySelector('.ja')!.textContent = line.ja
      li.querySelector('button')!.onclick = () => void this.replay(line.index, li)
      this.list.append(li)
      this.appendInterludes(story!.id, line.index, false)
    }
    if (!this.list.querySelector('.line')) {
      const note = document.createElement('li')
      note.className = 'note'
      note.textContent = story ? '這是故事的第一句。' : '還沒有選故事。'
      this.list.prepend(note)
    }
    this.update()
    this.list.scrollTop = stick ? this.list.scrollHeight : top
  }

  private appendInterludes(story: string, at: number, before: boolean) {
    for (const entry of this.interludes.filter(e => e.story === story && e.at === at && e.before === before)) {
      const { line } = entry
      const who = characters.find(c => c.id === line.speaker)!
      const li = document.createElement('li'); li.className = 'line interlude'
      li.innerHTML = `<div><small></small><p class="zh"></p><p class="ja"></p></div><button class="replay" title="再聽一次">${SPEAKER}</button>`
      li.querySelector('small')!.textContent = who.name
      li.querySelector('small')!.style.color = who.accent
      li.querySelector('.zh')!.textContent = line.zh
      li.querySelector('.ja')!.textContent = line.ja
      li.querySelector('button')!.onclick = () => void this.replay(at, li, entry)
      this.list.append(li)
    }
  }

  /** Enable the speakers only while the story is paused; stop a replay when it resumes. */
  update() {
    const ok = this.canReplay
    for (const b of this.list.querySelectorAll('button')) b.disabled = !ok
    if (!ok)
      this.stop()
  }

  private async replay(index: number, li: HTMLElement, entry?: { line: TogetherLine, url: string }) {
    if (!this.canReplay)
      return
    const again = this.replaying?.li === li
    this.stop()
    if (again)
      return // a second press on the playing line stops it
    const current = { li, abort: new AbortController() } as NonNullable<typeof this.replaying>
    this.replaying = current
    li.classList.add('loading')
    try {
      if (entry) {
        const response = await fetch(entry.url, { signal: current.abort.signal, cache: 'no-store' })
        if (!response.ok) throw new Error('語音讀取失敗')
        current.url = URL.createObjectURL(await response.blob())
      } else current.url = await this.player.fetchAudio(index, current.abort.signal)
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
    this.speaker?.(entry?.line.speaker, entry?.line.emotion)
    if (!entry) this.stage.setEmotion(this.player.story!.items[index].emotion)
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
    this.speaker?.()
    // Hand the face back to the line the story is paused on.
    const line = this.player.line
    if (line)
      this.stage.setEmotion(line.emotion)
  }
}
