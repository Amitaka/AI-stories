import { $ } from './dom'

// Fixed window sizes for the Edge app window that Start-AI opens. A preset is the size of the
// page area (window frame not counted) in real screen pixels, so 1920 × 1080 means the same
// thing on a 100 % and a 150 % monitor. It is shared by all five characters (one window).
// When the window lands on another screen (other resolution or scaling), the preset is applied
// again once the drag stops; a screen too small for it gets the largest 16:9 that fits.
// Plain browser tabs ignore resizeTo, so there the setting only shows a note.

const KEY = 'window-size'
const PRESETS = ['1280x720', '1600x900', '1920x1080', '2560x1440']

function load() {
  try {
    const v = localStorage.getItem(KEY) ?? ''
    return PRESETS.includes(v) ? v : ''
  }
  catch {
    return ''
  }
}
let preset = load()

type Scr = Screen & { availLeft?: number, availTop?: number }
const scr = screen as Scr
const screenKey = () => `${devicePixelRatio}|${scr.width}x${scr.height}|${scr.availLeft ?? 0},${scr.availTop ?? 0}`

/** Resize to the preset; returns the outer size asked for. */
function apply() {
  if (!preset)
    return ''
  const [pw, ph] = preset.split('x').map(Number)
  const frameW = Math.max(0, outerWidth - innerWidth)
  const frameH = Math.max(0, outerHeight - innerHeight)
  let w = pw / devicePixelRatio
  let h = ph / devicePixelRatio
  const k = Math.min(1, (scr.availWidth - frameW) / w, (scr.availHeight - frameH) / h)
  w *= k
  h *= k
  const ow = Math.round(w + frameW)
  const oh = Math.round(h + frameH)
  resizeTo(ow, oh)
  // Keep the whole window on the screen it is on.
  const left = scr.availLeft ?? 0
  const top = scr.availTop ?? 0
  const x = Math.min(Math.max(screenX, left), left + scr.availWidth - ow)
  const y = Math.min(Math.max(screenY, top), top + scr.availHeight - oh)
  if (x !== screenX || y !== screenY)
    moveTo(x, y)
  return `${ow}x${oh}`
}

// Watch for a screen change; wait until the window stops moving before resizing it.
let lastScreen = screenKey()
let lastPos = ''
setInterval(() => {
  const key = screenKey()
  const pos = `${screenX},${screenY}`
  const still = pos === lastPos
  lastPos = pos
  if (key === lastScreen || !still)
    return
  lastScreen = key
  apply()
}, 500)

const select = $<HTMLSelectElement>('#window-size')
const note = $('#window-size-note')
select.value = preset
select.onchange = () => {
  preset = select.value
  try {
    localStorage.setItem(KEY, preset)
  }
  catch {}
  note.hidden = true
  if (!preset)
    return
  const before = `${outerWidth}x${outerHeight}`
  const want = apply()
  // The size should have changed but did not: this is a plain browser tab.
  setTimeout(() => {
    const now = `${outerWidth}x${outerHeight}`
    note.hidden = !(now === before && now !== want)
  }, 400)
}

apply()
