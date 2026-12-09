import type { MusicMode } from './music'
import { MusicPlayer } from './music'
import { NO_AMBIENT } from './ambient'

/** Where the output limiter starts holding the mix back, and how hard. */
const LIMIT_DB = -1.5
const LIMIT_RATIO = 20

/** Voice, lofi music and a recorded ambient bed, mixed in one AudioContext. */
export class AudioMix {
  readonly ctx = new AudioContext()
  readonly voice = new Audio()
  /** A past line replayed from the backlog; shares the voice level and the mouth. */
  readonly replay = new Audio()
  /** The character talking in the chat (閒聊); shares the voice level and the mouth. */
  readonly talk = new Audio()
  readonly music: MusicPlayer
  private readonly voiceGain: GainNode
  /** Short sounds at the table (the dice); follows the voice level. */
  readonly sfx: GainNode
  private readonly musicBus: GainNode
  private readonly duck: GainNode
  private readonly output: GainNode
  private readonly ambientGain: GainNode
  private bed?: { source: AudioBufferSourceNode, gain: GainNode }
  private bedId = ''
  private readonly analyser: AnalyserNode
  private readonly samples: Float32Array<ArrayBuffer>
  private level = 0

  constructor(musicMode: MusicMode) {
    const { ctx } = this
    this.voice.preload = 'auto'
    this.analyser = ctx.createAnalyser()
    this.analyser.fftSize = 1024
    this.samples = new Float32Array(this.analyser.fftSize)
    this.output = ctx.createGain()
    // Voice lines peak near full scale, so a line over a loud bar of music sums past it and the
    // device clips the peak into a crackle, on a different line each time. Hold the sum under it.
    const limiter = ctx.createDynamicsCompressor()
    limiter.threshold.value = LIMIT_DB
    limiter.knee.value = 0
    limiter.ratio.value = LIMIT_RATIO
    limiter.attack.value = 0.002
    limiter.release.value = 0.12
    // The node turns everything up by a fixed make-up gain; take it back so levels under the
    // threshold play as they are.
    const trim = ctx.createGain()
    trim.gain.value = 10 ** (0.6 * LIMIT_DB * (1 - 1 / LIMIT_RATIO) / 20)
    this.output.connect(limiter).connect(trim).connect(ctx.destination)
    this.voiceGain = ctx.createGain()
    softEdges(ctx, this.voice).connect(this.analyser).connect(this.voiceGain).connect(this.output)
    softEdges(ctx, this.replay).connect(this.analyser)
    softEdges(ctx, this.talk).connect(this.analyser)

    this.musicBus = ctx.createGain()
    this.duck = ctx.createGain()
    this.musicBus.connect(this.duck).connect(this.output)
    this.music = new MusicPlayer(ctx, this.musicBus, musicMode)

    this.ambientGain = ctx.createGain()
    this.ambientGain.connect(this.output)

    // GainNodes start at 1; start silent so the first setVolumes() fades in instead of blasting.
    this.sfx = ctx.createGain()
    this.sfx.connect(this.output)

    for (const g of [this.voiceGain, this.sfx, this.musicBus, this.ambientGain])
      g.gain.value = 0
    this.watchOutput()
  }

  /**
   * A pop that is in no recording is the sound device running dry for a few milliseconds: the
   * browser counts those. Report each one to the server log with what the player was doing.
   */
  private watchOutput() {
    type Stats = { underrunEvents: number, underrunDuration: number, averageLatency: number }
    const stats = () => (this.ctx as AudioContext & { playbackStats?: Stats }).playbackStats
    if (!stats())
      return
    let voiceStarted = 0
    for (const el of [this.voice, this.replay, this.talk])
      el.addEventListener('playing', () => { voiceStarted = performance.now() })
    let seen = { events: stats()!.underrunEvents, seconds: stats()!.underrunDuration }
    setInterval(() => {
      const now = stats()!
      if (now.underrunEvents > seen.events) {
        void fetch('/api/audio/underrun', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            events: now.underrunEvents - seen.events,
            ms: (now.underrunDuration - seen.seconds) * 1000,
            since_voice: voiceStarted ? (performance.now() - voiceStarted) / 1000 : null,
            focused: document.hasFocus(),
            visible: document.visibilityState === 'visible',
            latency_ms: now.averageLatency * 1000,
          }),
        }).catch(() => {})
      }
      seen = { events: now.underrunEvents, seconds: now.underrunDuration }
    }, 1000)
  }

  /**
   * Swap the ambient bed: the new recording fades in as the old one fades out. A recording whose
   * load is overtaken by a later pick is dropped.
   */
  async setAmbient(id: string) {
    if (id === this.bedId)
      return
    this.bedId = id
    if (id === NO_AMBIENT) {
      this.fadeOutBed()
      return
    }
    const response = await fetch(`/ambient/${id}.mp3`)
    if (!response.ok || id !== this.bedId)
      return
    const decoded = await this.ctx.decodeAudioData(await response.arrayBuffer())
    if (id !== this.bedId)
      return
    const { ctx } = this
    const source = ctx.createBufferSource()
    source.buffer = seamless(ctx, decoded)
    source.loop = true
    const gain = ctx.createGain()
    gain.gain.value = 0
    source.connect(gain).connect(this.ambientGain)
    source.start()
    gain.gain.setTargetAtTime(1, ctx.currentTime, 0.8)
    this.fadeOutBed()
    this.bed = { source, gain }
  }

  private fadeOutBed() {
    const old = this.bed
    this.bed = undefined
    if (old) {
      old.gain.gain.setTargetAtTime(0, this.ctx.currentTime, 0.6)
      old.source.stop(this.ctx.currentTime + 4)
    }
  }

  async resume() {
    if (this.ctx.state !== 'running')
      await this.ctx.resume()
  }

  private faded = false

  setVolumes(v: { voice: number, music: number, ambient: number }) {
    const t = this.ctx.currentTime
    // The first call eases the beds in over a few seconds; later slider moves follow quickly.
    const bed = this.faded ? 0.2 : 1.2
    this.faded = true
    this.voiceGain.gain.setTargetAtTime(v.voice, t, 0.05)
    this.sfx.gain.setTargetAtTime(v.voice, t, 0.05)
    this.musicBus.gain.setTargetAtTime(v.music * 0.6, t, bed)
    this.ambientGain.gain.setTargetAtTime(v.ambient * 0.5, t, bed)
  }

  /** Music sits a little lower while the character speaks. */
  setSpeaking(speaking: boolean) {
    this.duck.gain.setTargetAtTime(speaking ? 0.55 : 1, this.ctx.currentTime, 0.6)
  }

  private micDucked = false
  private recordingDucked = false

  setMicDucked(ducked: boolean) {
    this.micDucked = ducked
    this.fadeOutput(0.03)
  }

  setRecordingDucked(ducked: boolean) {
    this.recordingDucked = ducked
    this.fadeOutput(ducked ? 0.055 : 0.15)
  }

  private fadeOutput(seconds: number) {
    this.output.gain.setTargetAtTime(this.micDucked ? 0.04 : this.recordingDucked ? 0.2 : 1,
      this.ctx.currentTime, seconds)
  }

  /**
   * Smoothed speech loudness: 0 silent, about 1 in ordinary speech. Loud syllables go past 1
   * rather than being cut there, so the dips between them still show and the mouth can close.
   */
  mouthOpen(): number {
    if (this.voice.paused && this.replay.paused && this.talk.paused)
      return (this.level *= 0.8)
    this.analyser.getFloatTimeDomainData(this.samples)
    let sum = 0
    for (const s of this.samples) sum += s * s
    const rms = Math.sqrt(sum / this.samples.length)
    const target = Math.max(0, (rms - 0.01) * 9)
    this.level += (target - this.level) * (target > this.level ? 0.6 : 0.3)
    return this.level
  }
}

/**
 * A line paused in the middle of a word is cut at whatever height the waveform is at, and picked
 * up again from that height: a click on the way out, and a pop just before she goes on. Fade the
 * element over a few milliseconds instead: `pause()` fades and stops 15 ms later, `play()` from
 * the middle of a line stays silent until the sound is moving and then fades in. A line started
 * from its beginning plays as it is. Callers keep using the element as before.
 */
function softEdges(ctx: AudioContext, el: HTMLAudioElement): AudioNode {
  const gain = ctx.createGain()
  ctx.createMediaElementSource(el).connect(gain)
  const pause = el.pause.bind(el)
  const play = el.play.bind(el)
  const src = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'src')!
  let stopping = 0
  let waiting = 0
  const fade = (to: number, seconds: number) => {
    const t = ctx.currentTime
    gain.gain.cancelScheduledValues(t)
    gain.gain.setTargetAtTime(to, t, seconds)
  }
  const stopNow = () => {
    if (stopping) {
      clearTimeout(stopping)
      stopping = 0
      pause()
    }
  }
  el.pause = () => {
    clearTimeout(waiting)
    if (stopping)
      return
    if (el.paused || el.ended) {
      pause()
      return
    }
    fade(0, 0.003)
    stopping = window.setTimeout(() => { stopping = 0; pause() }, 15)
  }
  el.play = () => {
    if (stopping) {
      // Paused and resumed within the fade: it never stopped, so bring it back up.
      clearTimeout(stopping)
      stopping = 0
      fade(1, 0.003)
      return Promise.resolve()
    }
    if (!el.paused)
      return play()
    clearTimeout(waiting)
    const from = el.currentTime
    const t = ctx.currentTime
    gain.gain.cancelScheduledValues(t)
    if (from > 0 && !el.ended) {
      gain.gain.setValueAtTime(0, t)
      const began = performance.now()
      // Timers, not animation frames: a hidden window still has to get its voice back.
      const tick = () => {
        if (el.currentTime > from || performance.now() - began > 400)
          fade(1, 0.008)
        else
          waiting = window.setTimeout(tick, 4)
      }
      waiting = window.setTimeout(tick, 4)
    }
    else {
      gain.gain.setValueAtTime(1, t)
    }
    return play()
  }
  // A new line arriving inside the fade must not be the one the delayed pause stops.
  Object.defineProperty(el, 'src', {
    configurable: true,
    get: () => src.get!.call(el),
    set: (value: string) => { stopNow(); src.set!.call(el, value) },
  })
  return gain
}

/**
 * Recordings are not cut to loop: fold the last couple of seconds over the opening with an
 * equal-power crossfade, so the loop point has no seam or click.
 */
function seamless(ctx: BaseAudioContext, buffer: AudioBuffer): AudioBuffer {
  const fade = Math.min(Math.floor(buffer.sampleRate * 2), Math.floor(buffer.length / 4))
  const length = buffer.length - fade
  const out = ctx.createBuffer(buffer.numberOfChannels, length, buffer.sampleRate)
  for (let c = 0; c < buffer.numberOfChannels; c++) {
    const data = buffer.getChannelData(c)
    const target = out.getChannelData(c)
    target.set(data.subarray(0, length))
    for (let i = 0; i < fade; i++) {
      const x = i / fade
      target[i] = data[i] * Math.sin(x * Math.PI / 2) + data[length + i] * Math.cos(x * Math.PI / 2)
    }
  }
  return out
}
