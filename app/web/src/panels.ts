import { $ } from './dom'

// The side panels: opening one closes the others.
const panels = ['#panel-library', '#panel-chapters', '#panel-settings', '#panel-music']
function setPanel(sel: string, open: boolean) {
  $(sel).hidden = !open
}
export function togglePanel(sel: string, force?: boolean) {
  const open = force ?? $(sel).hidden
  for (const p of panels) {
    if (p !== sel)
      setPanel(p, false)
  }
  setPanel(sel, open)
}
export function closePanels() {
  for (const p of panels) setPanel(p, false)
}
for (const p of panels)
  $(p).querySelector('.close')!.addEventListener('click', () => togglePanel(p, false))
