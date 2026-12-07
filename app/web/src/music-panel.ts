import { $ } from './dom'
import type { MusicMode, MusicPlayer } from './music'

function clock(seconds: number) {
  if (!Number.isFinite(seconds))
    return '0:00'
  const s = Math.floor(seconds)
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** The 音樂 panel and the now-playing label under the clock. */
export class MusicPanel {
  private listKey = ''

  constructor(private music: MusicPlayer, onMode: (mode: MusicMode) => void) {
    $('#music-prev').onclick = () => music.prev()
    $('#music-next').onclick = () => music.next()
    $('#music-toggle').onclick = () => music.toggle()
    for (const b of document.querySelectorAll<HTMLButtonElement>('#panel-music .modes button')) {
      b.onclick = () => {
        music.setMode(b.dataset.mode as MusicMode)
        onMode(music.mode)
      }
    }
    // The bar doubles as a seek control.
    $('.np-bar').addEventListener('click', (e) => {
      const el = music.element
      const box = (e.currentTarget as HTMLElement).getBoundingClientRect()
      if (el.duration)
        el.currentTime = ((e.clientX - box.left) / box.width) * el.duration
    })
    music.onChange = () => this.render()
    setInterval(() => this.progress(), 500)
    this.render()
  }

  render() {
    const { music } = this
    const cur = music.current
    $('.np-title').textContent = cur?.title ?? (music.tracks.length ? '按播放開始' : '還沒有音樂')
    $('.np-sub').textContent = cur ? [cur.artist, cur.album].filter(Boolean).join(' · ') : ''
    $('#music-toggle').classList.toggle('paused', music.paused || !cur)
    for (const b of document.querySelectorAll<HTMLButtonElement>('#panel-music .modes button')) {
      const on = b.dataset.mode === music.mode
      b.classList.toggle('on', on)
      b.setAttribute('aria-checked', String(on))
    }
    const label = $('#now-playing')
    label.hidden = !cur
    label.classList.toggle('paused', music.paused)
    label.querySelector('.name')!.textContent = cur ? cur.title : ''
    this.renderList()
  }

  private renderList() {
    const { music } = this
    const key = music.tracks.map(t => t.file).join('|')
    const list = $('#music-list')
    if (key !== this.listKey) {
      this.listKey = key
      list.innerHTML = ''
      let album = ''
      let ol: HTMLOListElement | undefined
      for (const t of music.tracks) {
        if (t.album !== album || !ol) {
          album = t.album
          const h = document.createElement('h3')
          h.textContent = album
          ol = document.createElement('ol')
          list.append(h, ol)
        }
        const li = document.createElement('li')
        const b = document.createElement('button')
        b.dataset.file = t.file
        b.innerHTML = '<span class="eq"><i></i><i></i><i></i></span><span class="t"></span><span class="a"></span>'
        b.querySelector('.t')!.textContent = t.title
        b.querySelector('.a')!.textContent = t.artist
        b.onclick = () => music.play(t.file)
        li.append(b)
        ol.append(li)
      }
    }
    for (const b of list.querySelectorAll<HTMLButtonElement>('button')) {
      const playing = b.dataset.file === music.current?.file
      b.classList.toggle('current', playing)
      b.classList.toggle('paused', playing && music.paused)
    }
  }

  private progress() {
    const el = this.music.element
    const f = el.duration ? el.currentTime / el.duration : 0
    $<HTMLElement>('.np-bar > i').style.width = `${(f * 100).toFixed(1)}%`
    $('.np-time .pos').textContent = clock(el.currentTime)
    $('.np-time .dur').textContent = clock(el.duration)
  }
}
