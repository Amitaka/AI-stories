/** Background music from the music/ folder: track list, shuffle / loop-all / repeat-one, crossfades. */

export type MusicMode = 'shuffle' | 'loop' | 'one'

export interface Track {
  file: string
  title: string
  artist: string
  album: string
}

const CROSSFADE = 3

/** "lo-fi_and_chill_lofi_collection_2/07 HoliznaCC0 - Glad To Be Stuck Inside.mp3.mp3" */
export function parseTrack(file: string): Track {
  const parts = file.split('/')
  const name = parts.pop()!
    .replace(/(\.(mp3|ogg|m4a|opus|flac|wav|webm))+$/i, '')
    .replace(/^\d+[\s._-]+/, '')
  const dash = name.indexOf(' - ')
  const album = parts.length ? parts.join(' / ').replace(/[_]+/g, ' ') : '未分類'
  return dash > 0
    ? { file, artist: name.slice(0, dash).trim(), title: name.slice(dash + 3).trim(), album }
    : { file, artist: '', title: name, album }
}

function shuffle<T>(a: T[]): T[] {
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]]
  }
  return a
}

export class MusicPlayer {
  tracks: Track[] = []
  current?: Track
  paused = false
  /** Called whenever the track, mode, pause state or list changes. */
  onChange = () => {}
  private order: string[] = []
  private readonly els = [new Audio(), new Audio()]
  private readonly gains: GainNode[]
  private active = 0

  constructor(private ctx: AudioContext, out: AudioNode, public mode: MusicMode = 'shuffle') {
    this.gains = this.els.map((el) => {
      el.preload = 'auto'
      const g = ctx.createGain()
      g.gain.value = 0
      ctx.createMediaElementSource(el).connect(g).connect(out)
      el.addEventListener('ended', () => {
        if (el === this.element)
          this.onEnded()
      })
      return g
    })
  }

  /** The element playing the current track (for the progress bar). */
  get element() {
    return this.els[this.active]
  }

  async refresh() {
    let files: string[]
    try {
      files = await (await fetch('/api/music')).json()
    }
    catch {
      return
    }
    const before = new Set(this.tracks.map(t => t.file))
    this.tracks = files.map(parseTrack)
    const now = new Set(files)
    if (this.mode === 'shuffle') {
      // Keep the shuffle already heard; slip new tracks somewhere after the current one.
      this.order = this.order.filter(f => now.has(f))
      const at = this.current ? this.order.indexOf(this.current.file) : -1
      for (const f of shuffle(files.filter(f => !before.has(f) && !this.order.includes(f))))
        this.order.splice(at + 1 + Math.floor(Math.random() * (this.order.length - at)), 0, f)
    }
    else {
      this.order = [...files]
    }
    if (this.current && !now.has(this.current.file))
      this.current = undefined
    if (!this.current && this.order.length && !this.paused)
      this.play(this.order[0])
    this.onChange()
  }

  play(file: string) {
    const track = this.tracks.find(t => t.file === file)
    if (!track)
      return
    this.current = track
    this.paused = false
    const prev = this.active
    this.active = 1 - this.active
    const el = this.els[this.active]
    el.src = `/music/${file.split('/').map(encodeURIComponent).join('/')}`
    void el.play().catch(() => {})
    const t = this.ctx.currentTime
    // Crossfade so tracks melt into each other instead of cutting.
    this.gains[this.active].gain.cancelScheduledValues(t)
    this.gains[this.active].gain.setValueAtTime(0, t)
    this.gains[this.active].gain.linearRampToValueAtTime(1, t + CROSSFADE)
    this.gains[prev].gain.cancelScheduledValues(t)
    this.gains[prev].gain.setValueAtTime(this.gains[prev].gain.value, t)
    this.gains[prev].gain.linearRampToValueAtTime(0, t + CROSSFADE)
    const old = this.els[prev]
    setTimeout(() => {
      if (this.els[this.active] !== old)
        old.pause()
    }, CROSSFADE * 1000 + 200)
    this.onChange()
  }

  next() {
    if (!this.order.length)
      return
    let i = this.current ? this.order.indexOf(this.current.file) : -1
    if (i + 1 >= this.order.length) {
      if (this.mode === 'shuffle') {
        // A fresh shuffle each round, without repeating the track that just ended.
        const last = this.current?.file
        shuffle(this.order)
        if (this.order.length > 1 && this.order[0] === last)
          [this.order[0], this.order[1]] = [this.order[1], this.order[0]]
      }
      i = -1
    }
    this.play(this.order[i + 1])
  }

  prev() {
    if (!this.order.length)
      return
    // Like any music player: a few seconds in, "previous" restarts the track.
    if (this.current && this.element.currentTime > 3) {
      this.element.currentTime = 0
      return
    }
    const i = this.current ? this.order.indexOf(this.current.file) : 0
    this.play(this.order[(i - 1 + this.order.length) % this.order.length])
  }

  toggle() {
    if (!this.current) {
      this.paused = false
      this.next()
      return
    }
    this.paused = !this.paused
    if (this.paused)
      this.element.pause()
    else
      void this.element.play().catch(() => {})
    this.onChange()
  }

  setMode(mode: MusicMode) {
    this.mode = mode
    const files = this.tracks.map(t => t.file)
    if (mode === 'shuffle') {
      this.order = shuffle(files.filter(f => f !== this.current?.file))
      if (this.current)
        this.order.unshift(this.current.file)
    }
    else {
      this.order = files
    }
    this.onChange()
  }

  private onEnded() {
    if (this.mode === 'one' && this.current) {
      this.element.currentTime = 0
      void this.element.play().catch(() => {})
      return
    }
    this.next()
  }
}
