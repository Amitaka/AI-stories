/**
 * The percentile dice at the 跑團 table: two d10 tumble above the subtitle box and come to rest on
 * the number the server already rolled, to the recorded sound of dice shaken and thrown. Nothing here
 * decides a result; it only shows one.
 */

export interface Roll { rolled: number, verdict: string }

/** How long the dice tumble before the ones die stops, and how long the result stays up after. */
export const TUMBLE_MS = 950
const TENS_MS = 680
const LINGER_MS = 2200
const FLICKER_MS = 70

/** Recordings in `public/sfx/` (Kenney "Casino Audio", CC0):dice shaken in a hand, and one die thrown on a table. */
const SHAKES = ['dice-shake-1', 'dice-shake-2', 'dice-shake-3']
const THROWS = ['die-throw-1', 'die-throw-2', 'die-throw-3', 'die-throw-4']
/** `rest`: seconds into the recording at which the die has stopped rattling. */
interface Clip { buffer: AudioBuffer, rest: number }

/** Where a throw falls quiet: the end of the last stretch above the noise floor. */
function lastKnock(buffer: AudioBuffer): number {
  const data = buffer.getChannelData(0)
  const size = Math.floor(buffer.sampleRate * 0.01)
  const loud: boolean[] = []
  for (let i = 0; i + size <= data.length; i += size) {
    let peak = 0
    for (let j = i; j < i + size; j++) peak = Math.max(peak, Math.abs(data[j]))
    loud.push(peak > 0.02)
  }
  return (loud.lastIndexOf(true) + 1) * 0.01
}

const VERDICTS: Record<string, string> = { 大成功: 'critical', 成功: 'success', 失敗: 'failure', 大失敗: 'fumble' }

/** Reads a result line such as 「🎲 開鎖（40）→ 41　失敗」; other lines (HP, SAN changes) are not rolls. */
export function parseRoll(text: string): Roll | null {
  const m = /^🎲.*→\s*(\d{1,3})\s*(大成功|大失敗|成功|失敗)/.exec(text)
  return m ? { rolled: Number(m[1]), verdict: m[2] } : null
}

/** The part of a result line that can be read before the dice stop: everything up to the arrow. */
export function beforeResult(text: string): string {
  const at = text.indexOf('→')
  return at < 0 ? text : text.slice(0, at + 1)
}

export class DiceTray {
  private readonly el = document.createElement('div')
  private readonly tens = document.createElement('i')
  private readonly ones = document.createElement('i')
  private readonly total = document.createElement('b')
  private serial = 0
  private timers: number[] = []
  private clips?: Promise<{ shakes: Clip[], throws: Clip[] }>
  private sources: AudioBufferSourceNode[] = []
  /** Whether the dice on show have stopped (true when none are showing). */
  settled = true

  constructor(host: HTMLElement, private sound: () => { ctx: AudioContext, out: AudioNode } | undefined) {
    this.el.id = 'dice-tray'
    this.el.hidden = true
    this.el.setAttribute('aria-hidden', 'true')
    this.tens.className = this.ones.className = 'die'
    this.el.append(this.tens, this.ones, this.total)
    host.append(this.el)
  }

  /** Throw the dice for a result that is already decided. `landed` runs when they stop, unless overtaken. */
  roll({ rolled, verdict }: Roll, landed?: () => void) {
    this.clear()
    const serial = ++this.serial
    const { el, tens, ones, total } = this
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches
    this.settled = false
    el.className = ''
    el.hidden = false
    total.textContent = ''
    // Percentile dice: 100 reads 00 and 0.
    const faces = [String(Math.floor(rolled / 10) % 10) + '0', String(rolled % 10)]
    const dice = [tens, ones]
    const stops = still ? [0, 0] : [TENS_MS, TUMBLE_MS]
    dice.forEach((die, i) => {
      die.classList.toggle('tumbling', !still)
      const flicker = still ? 0 : window.setInterval(() => {
        const n = Math.floor(Math.random() * 10)
        die.textContent = i ? String(n) : `${n}0`
      }, FLICKER_MS)
      if (flicker) this.timers.push(flicker)
      this.timers.push(window.setTimeout(() => {
        clearInterval(flicker)
        die.textContent = faces[i]
        die.classList.remove('tumbling')
        // Restart the landing bounce even when the same die lands twice in a row.
        die.classList.remove('landed')
        void die.offsetWidth
        die.classList.add('landed')
      }, stops[i]))
    })
    this.timers.push(window.setTimeout(() => {
      if (serial !== this.serial) return
      this.settled = true
      el.classList.add('settled', VERDICTS[verdict] ?? 'success')
      total.textContent = `${rolled}　${verdict}`
      landed?.()
    }, stops[1]))
    this.timers.push(window.setTimeout(() => this.hide(), stops[1] + LINGER_MS))
    if (!still) void this.clatter(verdict, serial)
  }

  hide() {
    this.clear()
    this.serial++
    this.settled = true
    this.el.hidden = true
  }

  private clear() {
    for (const t of this.timers) { clearTimeout(t); clearInterval(t) }
    this.timers = []
    for (const s of this.sources) { try { s.stop() } catch { /* already over */ } }
    this.sources = []
  }

  /** Fetch the recordings ahead of the first roll, once there is an audio context to decode them. */
  async preload() {
    const bus = this.sound()
    if (!bus || this.clips) return
    const load = (names: string[]) => Promise.all(names.map(async (name) => {
      const response = await fetch(`/sfx/${name}.ogg`)
      if (!response.ok) throw new Error(`${name}: ${response.status}`)
      const buffer = await bus.ctx.decodeAudioData(await response.arrayBuffer())
      return { buffer, rest: lastKnock(buffer) }
    }))
    const clips = this.clips = Promise.all([load(SHAKES), load(THROWS)]).then(([shakes, throws]) => ({ shakes, throws }))
    // A failed load is tried again at the next roll.
    clips.catch((e) => { console.warn(e); this.clips = undefined })
    await clips.catch(() => {})
  }

  /** The dice rattling in a hand, then each one thrown so that it falls quiet as it stops. */
  private async clatter(verdict: string, serial: number) {
    const bus = this.sound()
    if (!bus || bus.ctx.state !== 'running') return
    const { ctx, out } = bus
    const asked = ctx.currentTime
    void this.preload()
    const clips = await this.clips?.catch(() => undefined)
    // Recordings that arrive after the dice are well on their way would only sound late.
    if (!clips || serial !== this.serial || ctx.currentTime - asked > 0.15) return
    const start = ctx.currentTime + 0.02
    const pick = <T>(list: T[]) => list[Math.floor(Math.random() * list.length)]
    const play = (buffer: AudioBuffer, at: number, level: number, fadeFrom?: number) => {
      const src = ctx.createBufferSource()
      src.buffer = buffer
      const gain = ctx.createGain()
      gain.gain.setValueAtTime(level, at)
      if (fadeFrom !== undefined) {
        gain.gain.setValueAtTime(level, fadeFrom)
        gain.gain.linearRampToValueAtTime(0, fadeFrom + 0.15)
      }
      src.connect(gain).connect(out)
      src.start(at)
      this.sources.push(src)
      src.onended = () => { this.sources = this.sources.filter(s => s !== src) }
    }
    play(pick(clips.shakes).buffer, start, 0.7, start + TENS_MS / 1000 - 0.3)
    // Two different throws, so the dice do not sound like one die twice.
    const first = pick(clips.throws)
    const second = pick(clips.throws.filter(c => c !== first))
    play(first.buffer, Math.max(start, start + TENS_MS / 1000 - first.rest), 1)
    play(second.buffer, Math.max(start, start + TUMBLE_MS / 1000 - second.rest), 1)

    // A small chime for the two extremes, once both dice are down.
    const notes = verdict === '大成功' ? [880, 1318.5] : verdict === '大失敗' ? [196, 138.6] : []
    notes.forEach((freq, i) => {
      const at = start + TUMBLE_MS / 1000 + 0.12 + i * 0.11
      const osc = ctx.createOscillator()
      osc.type = verdict === '大成功' ? 'sine' : 'triangle'
      osc.frequency.value = freq
      const gain = ctx.createGain()
      gain.gain.setValueAtTime(0.0001, at)
      gain.gain.exponentialRampToValueAtTime(0.16, at + 0.02)
      gain.gain.exponentialRampToValueAtTime(0.001, at + 0.6)
      osc.connect(gain).connect(out)
      osc.start(at)
      osc.stop(at + 0.65)
    })
  }
}
