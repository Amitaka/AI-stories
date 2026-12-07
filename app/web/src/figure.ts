import { openImageViewer } from './chat-image'

/** Where the server keeps a picture of the original that a book shows while it is told. */
export function figureUrl(story: string, name: string) {
  return `/api/stories/${encodeURIComponent(story)}/figures/${encodeURIComponent(name)}`
}

/** The picture beside her while the lines about it are read; a click shows it at full size. */
export class FigureView {
  private url = ''

  constructor(private el: HTMLButtonElement) {
    const img = el.querySelector('img')!
    // A picture that cannot be read leaves no empty frame.
    img.onerror = () => { el.hidden = true }
    img.onload = () => { el.hidden = !this.url }
    el.onkeydown = e => e.stopPropagation()
    el.onclick = e => {
      e.stopPropagation()
      if (this.url)
        openImageViewer(this.url, img.alt)
    }
  }

  /** Show the picture at `url`, or put the picture away when there is none. */
  show(url = '') {
    if (url === this.url)
      return
    this.url = url
    // Hidden until the new picture has loaded, so the old one never sits under new words.
    this.el.hidden = true
    const img = this.el.querySelector('img')!
    if (url)
      img.src = url
    else
      img.removeAttribute('src')
  }
}
