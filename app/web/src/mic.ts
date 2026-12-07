const WAV_RATE = 16000
const MAX_SECONDS = 60
const MIN_MS = 300
const SETTINGS_KEY = 'ai-mic-settings'

/** Average channels, then average sample intervals when reducing the rate. */
export function resampleMono(channels: readonly Float32Array[], sourceRate: number, targetRate = WAV_RATE) {
  if (!channels.length || !channels[0].length)
    return new Float32Array(0)
  const mono = new Float32Array(channels[0].length)
  for (const channel of channels)
    for (let i = 0; i < mono.length; i++)
      mono[i] += channel[i] / channels.length
  if (sourceRate === targetRate)
    return mono
  const ratio = sourceRate / targetRate
  const out = new Float32Array(Math.floor(mono.length / ratio))
  for (let i = 0; i < out.length; i++) {
    const start = i * ratio
    const index = Math.floor(start)
    if (ratio < 1) {
      const next = mono[Math.min(index + 1, mono.length - 1)]
      out[i] = mono[index] + (next - mono[index]) * (start - index)
      continue
    }
    const end = Math.min((i + 1) * ratio, mono.length)
    let sum = 0
    for (let j = index; j < end; j++)
      sum += mono[j] * (Math.min(j + 1, end) - Math.max(j, start))
    out[i] = sum / ratio
  }
  return out
}

export function encodeWav(samples: Float32Array) {
  const bytes = new ArrayBuffer(44 + samples.length * 2)
  const wav = new DataView(bytes)
  const tag = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++)
      wav.setUint8(offset + i, text.charCodeAt(i))
  }
  tag(0, 'RIFF')
  wav.setUint32(4, bytes.byteLength - 8, true)
  tag(8, 'WAVE')
  tag(12, 'fmt ')
  wav.setUint32(16, 16, true)
  wav.setUint16(20, 1, true)
  wav.setUint16(22, 1, true)
  wav.setUint32(24, WAV_RATE, true)
  wav.setUint32(28, WAV_RATE * 2, true)
  wav.setUint16(32, 2, true)
  wav.setUint16(34, 16, true)
  tag(36, 'data')
  wav.setUint32(40, bytes.byteLength - 44, true)
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    wav.setInt16(44 + i * 2, Math.round(s * (s < 0 ? 32768 : 32767)), true)
  }
  return bytes
}

const WORD_START = /^[\p{Script=Latin}\p{Number}]/u
const WORD_OR_PUNCT_END = /[\p{Script=Latin}\p{Number}.,!?;:]$/u

export function insertTranscript(value: string, start: number, end: number, text: string, maxLength = -1) {
  const before = value.slice(0, start)
  const after = value.slice(end)
  const room = maxLength < 0 ? Infinity : maxLength - before.length - after.length
  const spoken = text.replace(/\r\n?/g, '\n').trim()
  const prefix = WORD_OR_PUNCT_END.test(before) && WORD_START.test(spoken) ? ' ' : ''
  const body = spoken.slice(0, Math.max(0, room - prefix.length)).replace(/[\uD800-\uDBFF]$/u, '').trimEnd()
  if (!body)
    return { value, caret: start }
  const suffix = WORD_OR_PUNCT_END.test(body) && WORD_START.test(after) && prefix.length + body.length < room ? ' ' : ''
  const inserted = prefix + body + suffix
  return { value: before + inserted + after, caret: start + inserted.length }
}

type Language = 'zh' | 'ja' | 'auto'
type Mode = 'hold' | 'toggle'
const settings = { enabled: true, deviceId: '', language: 'zh' as Language, mode: 'hold' as Mode }
let duckAudio: (ducked: boolean) => void = () => {}
let refreshDevices: () => Promise<void> = async () => {}

export function initMicSettings(setDucked: (ducked: boolean) => void) {
  duckAudio = setDucked
  try {
    const saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? '{}')
    settings.enabled = saved.enabled !== false
    if (typeof saved.deviceId === 'string') settings.deviceId = saved.deviceId
    if (saved.language === 'ja' || saved.language === 'auto') settings.language = saved.language
    if (saved.mode === 'toggle') settings.mode = saved.mode
  }
  catch {}

  const enabled = document.querySelector<HTMLInputElement>('#mic-enabled')!
  const device = document.querySelector<HTMLSelectElement>('#mic-device')!
  const language = document.querySelector<HTMLSelectElement>('#mic-language')!
  const mode = document.querySelector<HTMLSelectElement>('#mic-mode')!
  const note = document.querySelector<HTMLElement>('#mic-device-note')!
  const defaultDevice = device.options[0]
  enabled.checked = settings.enabled
  language.value = settings.language
  mode.value = settings.mode

  let enumeration = 0
  refreshDevices = async () => {
    const request = ++enumeration
    const devices = await navigator.mediaDevices?.enumerateDevices().catch(() => [])
    if (request !== enumeration) return
    const inputs = (devices ?? []).filter(d => d.kind === 'audioinput' && d.deviceId && d.deviceId !== 'default')
    const options = inputs.map((d, i) => {
      const option = new Option(d.label || `麥克風 ${i + 1}`, d.deviceId)
      if (d.label) option.dataset.keepScript = ''
      return option
    })
    if (settings.deviceId && !inputs.some(d => d.deviceId === settings.deviceId))
      options.push(new Option('之前選的麥克風（現在沒接上）', settings.deviceId))
    device.replaceChildren(defaultDevice, ...options)
    device.value = settings.deviceId
    note.hidden = inputs.some(d => !!d.label)
  }
  const apply = () => {
    document.documentElement.toggleAttribute('data-mic-off', !settings.enabled)
    document.documentElement.toggleAttribute('data-mic-toggle', settings.mode === 'toggle')
    device.disabled = language.disabled = mode.disabled = !settings.enabled
  }
  const save = () => {
    try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings)) }
    catch {}
  }
  enabled.onchange = () => {
    settings.enabled = enabled.checked
    if (!settings.enabled) active?.cancel()
    apply()
    save()
  }
  device.onchange = () => {
    settings.deviceId = device.value
    save()
  }
  language.onchange = () => {
    settings.language = language.value as Language
    save()
  }
  mode.onchange = () => {
    settings.mode = mode.value as Mode
    apply()
    save()
  }
  navigator.mediaDevices?.addEventListener('devicechange', () => void refreshDevices())
  addEventListener('pagehide', () => active?.cancel())
  apply()
  void refreshDevices()
}

type Trigger = number | 'keyboard' | 'toggle'
type Session = {
  field: HTMLTextAreaElement
  trigger: Trigger
  stop: () => void
  cancel: () => void
}
let active: Session | undefined

export function micActive(field: HTMLTextAreaElement) {
  return active?.field === field
}

export function cancelMic(field: HTMLTextAreaElement) {
  if (active?.field === field) active.cancel()
}

const RECORD_ERROR = '沒錄成，再試一次'
const SERVER_ERROR = '沒聽寫成功，再說一次看看'

function captureError(error: unknown) {
  const name = (error as DOMException)?.name
  if (name === 'NotAllowedError' || name === 'SecurityError') return '瀏覽器不讓用麥克風，先到網址列允許'
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return '找不到麥克風'
  return RECORD_ERROR
}

export function attachMic(field: HTMLTextAreaElement, { blockedBy }: { blockedBy?: HTMLButtonElement } = {}) {
  const control = document.createElement('span')
  control.className = 'mic-control'
  const button = document.createElement('button')
  button.className = 'mic-button'
  button.type = 'button'
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.93V22h2v-4.07A7 7 0 0 0 19 11z"/></svg>'
  const note = document.createElement('span')
  note.className = 'mic-note'
  note.hidden = true
  const status = document.createElement('span')
  status.setAttribute('role', 'status')
  const elapsed = document.createElement('span')
  elapsed.setAttribute('aria-hidden', 'true')
  note.append(status, elapsed)
  control.append(button, note)
  field.after(control)

  let errorTimer = 0
  const updateTitle = () => {
    button.title = control.dataset.state === 'recording' && settings.mode === 'toggle' ? '說完了，點一下結束'
      : settings.mode === 'hold' ? '按住說話，放開結束' : '點一下開始說話'
  }
  const render = (state: string, message = '') => {
    control.dataset.state = state
    note.hidden = !message
    status.textContent = message
    elapsed.textContent = ''
    button.setAttribute('aria-label', state === 'recording' && active?.trigger === 'toggle' ? '說完了，點一下結束' : '用說的輸入')
    updateTitle()
  }
  render('idle')

  const disabled = () => field.matches(':disabled') || field.readOnly || !!blockedBy?.disabled
  const available = () => settings.enabled && !disabled() && field.isConnected
    && field.getClientRects().length > 0 && button.getClientRects().length > 0
    && getComputedStyle(field).visibility === 'visible'
  const sync = () => {
    button.disabled = disabled()
    control.hidden = field.hidden
    if (micActive(field) && !available()) cancelMic(field)
  }
  const availability = new MutationObserver(sync)
  const attrs = { attributes: true, attributeFilter: ['disabled', 'readonly', 'hidden'] }
  availability.observe(field, attrs)
  if (blockedBy) availability.observe(blockedBy, attrs)
  sync()

  function begin(trigger: Trigger) {
    if (active || !available()) return
    const { deviceId, language } = settings
    const controller = new AbortController()
    const chunks: Blob[] = []
    let stream: MediaStream | undefined
    let recorder: MediaRecorder | undefined
    let startedAt = 0
    let stopping = false
    let ducked = false
    let warmed = false
    let warmTimer = 0
    let limit = 0
    let ticker = 0
    const session: Session = { field, trigger, stop, cancel: () => finish() }
    const visibility = new MutationObserver(sync)
    const releaseHold = () => {
      if (trigger !== 'toggle' && recorder) stop()
    }

    function warm() {
      if (warmed) return
      warmed = true
      void fetch('/api/stt/warm', { method: 'POST' }).catch(() => {})
    }

    function releaseCapture() {
      clearTimeout(warmTimer)
      clearTimeout(limit)
      clearInterval(ticker)
      if (recorder?.state === 'recording') recorder.stop()
      stream?.getTracks().forEach(t => t.stop())
      stream = undefined
      if (ducked) {
        ducked = false
        duckAudio(false)
      }
    }

    function finish(message = '') {
      if (active !== session) return
      active = undefined
      controller.abort()
      visibility.disconnect()
      removeEventListener('blur', releaseHold)
      releaseCapture()
      render(message ? 'error' : 'idle', message)
      if (message)
        errorTimer = window.setTimeout(() => render('idle'), 3500)
    }

    function stop() {
      if (stopping || active !== session) return
      if (!recorder || performance.now() - startedAt < MIN_MS) return finish()
      stopping = true
      render('transcribing', '聽寫中…')
      releaseCapture()
    }

    async function transcribe() {
      if (active !== session) return
      if (!stopping) return finish(RECORD_ERROR)
      let wav: ArrayBuffer
      try {
        const recording = new Blob(chunks, { type: recorder!.mimeType })
        const decoder = new OfflineAudioContext(1, 1, 48000)
        const audio = await decoder.decodeAudioData(await recording.arrayBuffer())
        if (audio.duration * 1000 < MIN_MS) return finish()
        const frames = audio.sampleRate * MAX_SECONDS
        const channels = Array.from({ length: audio.numberOfChannels }, (_, i) => audio.getChannelData(i).subarray(0, frames))
        wav = encodeWav(resampleMono(channels, audio.sampleRate))
      }
      catch {
        return finish(RECORD_ERROR)
      }
      if (active !== session || !available()) return finish()
      warm()
      try {
        const response = await fetch(`/api/stt?language=${language}`, {
          method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wav, signal: controller.signal,
        })
        if (!response.ok) return finish(SERVER_ERROR)
        const { text } = await response.json()
        if (active !== session || !available()) return finish()
        if (typeof text !== 'string') return finish(SERVER_ERROR)
        if (!text.trim()) return finish('沒聽到聲音，靠近一點再說一次')
        const { value, caret } = insertTranscript(field.value, field.selectionStart, field.selectionEnd, text, field.maxLength)
        if (value === field.value && caret === field.selectionStart) return finish('輸入框滿了，放不下')
        field.value = value
        field.setSelectionRange(caret, caret)
        field.dispatchEvent(new Event('input', { bubbles: true }))
        field.focus()
        finish()
      }
      catch {
        finish(SERVER_ERROR)
      }
    }

    active = session
    clearTimeout(errorTimer)
    render('starting', '開麥克風中…')
    for (let node: HTMLElement | null = field.parentElement; node; node = node.parentElement)
      visibility.observe(node, { childList: true, attributes: true, attributeFilter: ['hidden', 'class', 'style'] })
    addEventListener('blur', releaseHold)
    void (async () => {
      try {
        if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined')
          return finish(RECORD_ERROR)
        const granted = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true, noiseSuppression: true, autoGainControl: true,
            ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
          },
        })
        void refreshDevices()
        if (active !== session || !available()) {
          granted.getTracks().forEach(t => t.stop())
          return finish()
        }
        stream = granted
        recorder = new MediaRecorder(stream)
        recorder.ondataavailable = e => chunks.push(e.data)
        recorder.onstop = () => void transcribe()
        recorder.onerror = () => finish(RECORD_ERROR)
        for (const track of stream.getAudioTracks())
          track.onended = () => finish(RECORD_ERROR)
        duckAudio(true)
        ducked = true
        recorder.start()
        startedAt = performance.now()
        render('recording', '在聽了')
        const tick = () => {
          if (!available()) return finish()
          elapsed.textContent = ` ${Math.min(MAX_SECONDS, Math.floor((performance.now() - startedAt) / 1000))} 秒`
        }
        tick()
        // A tap under the recording threshold should leave the server alone.
        warmTimer = window.setTimeout(warm, MIN_MS)
        limit = window.setTimeout(stop, MAX_SECONDS * 1000)
        ticker = window.setInterval(tick, 1000)
      }
      catch (e) {
        finish(captureError(e))
      }
    })()
  }

  const stopHold = (trigger: Trigger) => {
    if (active?.field === field && active.trigger === trigger) active.stop()
  }
  button.onpointerdown = e => {
    if (settings.mode !== 'hold' || !e.isPrimary || e.button !== 0) return
    if (button.hasPointerCapture(e.pointerId)) button.releasePointerCapture(e.pointerId)
    begin(e.pointerId)
  }
  button.onpointerup = button.onpointercancel = button.onpointerleave = e => stopHold(e.pointerId)
  button.onpointerenter = button.onfocus = updateTitle
  button.onkeydown = e => {
    e.stopPropagation()
    if ((settings.mode === 'hold' || e.repeat) && (e.key === 'Enter' || e.code === 'Space')) {
      e.preventDefault()
      if (!e.repeat) begin('keyboard')
    }
  }
  button.onkeyup = e => {
    e.stopPropagation()
    if (active?.trigger === 'keyboard' && (e.key === 'Enter' || e.code === 'Space')) {
      e.preventDefault()
      stopHold('keyboard')
    }
  }
  button.onblur = () => stopHold('keyboard')
  button.oncontextmenu = e => {
    if (settings.mode === 'hold') e.preventDefault()
  }
  button.onclick = e => {
    e.stopPropagation()
    if (settings.mode !== 'toggle') return
    if (micActive(field)) active?.stop()
    else begin('toggle')
  }
}
