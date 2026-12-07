import type { MusicMode } from './music'
import { MusicPlayer } from './music'
import { NO_AMBIENT } from './ambient'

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
    this.output.connect(ctx.destination)
    this.voiceGain = ctx.createGain()
    ctx.createMediaElementSource(this.voice).connect(this.analyser).connect(this.voiceGain).connect(this.output)
    ctx.createMediaElementSource(this.replay).connect(this.analyser)
    ctx.createMediaElementSource(this.talk).connect(this.analyser)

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
