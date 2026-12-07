export const $ = <T extends HTMLElement = HTMLElement>(sel: string) => document.querySelector(sel) as T

/** A text button appended to `parent`. */
export function textButton(parent: Element, label: string, primary: boolean, fn: () => void, disabled = false) {
  const b = document.createElement('button')
  b.className = `text-btn${primary ? ' primary' : ''}`
  b.textContent = label
  b.disabled = disabled
  b.onclick = fn
  parent.append(b)
  return b
}
