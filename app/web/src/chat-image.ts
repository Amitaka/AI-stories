import type { ChatMode } from './chat'

type ImageMode = Extract<ChatMode, 'talk' | 'discuss'>
export type ChatVision = Partial<Record<ChatMode, boolean>>

function imageMode(mode: ChatMode): mode is ImageMode {
  return mode === 'talk' || mode === 'discuss'
}

export function canAttachImage(mode: ChatMode, vision: ChatVision) {
  return imageMode(mode) && vision[mode] === true
}

export function chatSendBody(mode: ChatMode, text: string, length: number, image?: string, fresh = false) {
  if (mode === 'story') return fresh ? { mode, text, length, fresh } : { mode, text, length }
  if (image && imageMode(mode)) return { mode, text, image }
  return { mode, text }
}

export function chatImageUrl(mode: ChatMode, id?: string) {
  return `/api/chat/image?mode=${mode}${id === undefined ? '' : `&id=${encodeURIComponent(id)}`}`
}

export function isChatImage(file: File) {
  return ['image/png', 'image/jpeg', 'image/webp', 'image/gif'].includes(file.type)
}

export function pastedChatImage(items: Iterable<DataTransferItem>) {
  for (const item of items) {
    if (item.kind !== 'file') continue
    const file = item.getAsFile()
    if (file && isChatImage(file)) return file
  }
}

export function chatThumbnail(url: string) {
  const button = document.createElement('button')
  button.type = 'button'
  button.className = 'chat-thumbnail'
  button.title = '放大看'
  button.setAttribute('aria-label', button.title)
  button.setAttribute('aria-haspopup', 'dialog')
  const img = document.createElement('img')
  img.alt = ''
  img.loading = 'lazy'
  img.onerror = () => { button.hidden = true }
  img.src = url
  button.append(img)
  button.onkeydown = e => e.stopPropagation()
  button.onclick = e => {
    e.stopPropagation()
    openImageViewer(url, '你傳的圖片', () => { button.hidden = true })
  }
  return button
}

/** The picture at full size over the page; a click or Esc closes it. */
export function openImageViewer(url: string, alt: string, onError?: () => void) {
  const dialog = document.createElement('dialog')
  dialog.className = 'chat-image-viewer'
  dialog.setAttribute('aria-label', '放大的圖片')
  const full = document.createElement('img')
  full.alt = alt
  full.onerror = () => {
    dialog.close()
    onError?.()
  }
  full.src = url
  dialog.append(full)
  dialog.onclick = () => dialog.close()
  dialog.onkeydown = e => {
    e.stopPropagation()
    if (e.key === 'Escape') {
      e.preventDefault()
      dialog.close()
    }
  }
  dialog.onclose = () => dialog.remove()
  document.body.append(dialog)
  dialog.showModal()
}
