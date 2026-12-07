import type { SpokenLine } from './talk'

/**
 * Cutting in while a story is told. Pausing the story puts an input in the subtitle box; what the
 * listener types there goes to the host, who answers out loud in a few lines and then picks the
 * story up again from the sentence that was cut off. With a guest listening, the remark is for
 * both of them: one answers first, and the other may add a line while that answer is being said.
 * Not available while a guest is on her way in or out.
 */
export interface InterjectView {
  form: HTMLFormElement
  input: HTMLTextAreaElement
  send: HTMLButtonElement
  hint: HTMLElement
  box: HTMLElement
  /** The 插話 tab in the chat dock, shown while a story can be cut into. */
  tab: HTMLElement
  /** The host's name, for the notes in the box. */
  name: string
}

export interface InterjectHooks {
  /** The open story and the line it stands on; undefined when no story is open. */
  place: () => { story: string, index: number } | undefined
  /** The story is stopped by the listener: paused, or waiting for a click with autoplay off. */
  stopped: () => boolean
  /** Paused (not merely waiting): the story goes on by itself after her answer. */
  paused: () => boolean
  /** Why cutting in is not possible right now ('guest' while one is on her way in or out, or
   *  'busy' for anything else in the way). */
  blocked: () => 'guest' | 'busy' | undefined
  /** The guest who is listening along, if any: she hears the remark too. */
  guest?: () => { id: string, name: string } | undefined
  /** The chat dock holds the box; it steps aside when the listener asks to cut in. */
  docked: () => boolean
  undock: () => void
  /** One of the bar's other tabs: the chat dock takes the box in that mode. */
  dock: (mode: string) => void
  pause: () => void
  /** The listener's own line goes into the box while she thinks. */
  said: (text: string) => void
  speak: (lines: SpokenLine[]) => void
  /** Put the story's line back in the box. */
  restore: () => void
  /** Leave the pause; the sentence that was cut off starts over. */
  resume: () => void
  voiceInputActive?: () => boolean
  error: (message: string) => void
}

const MAX_HEIGHT = 96

export class Interject {
  /** waiting: the answer so far has been said, and someone may still add to it. */
  phase: 'idle' | 'thinking' | 'speaking' | 'waiting' = 'idle'
  private controller?: AbortController
  private ident = ''
  private at?: { story: string, index: number }
  /** With a guest: the id of the turns the server is still writing after the first answer. */
  private pending = ''
  /** Who said the last line handed over to be spoken. */
  private last?: string

  constructor(private view: InterjectView, private hooks: InterjectHooks) {
    const { form, input } = view
    form.addEventListener('submit', (e) => {
      e.preventDefault()
      void this.submit()
    })
    // Clicking in the bar must not advance the story (the box's own click does).
    form.addEventListener('click', e => e.stopPropagation())
    input.addEventListener('keydown', (e) => {
      // Enter sends, Shift+Enter breaks the line; leave IME composition alone.
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault()
        void this.submit()
      }
      else if (e.key === 'Escape') {
        input.blur()
      }
      e.stopPropagation()
    })
    input.addEventListener('input', () => this.fit())
    for (const b of form.querySelectorAll<HTMLElement>('[data-go]'))
      b.addEventListener('click', () => this.hooks.dock(b.dataset.go!))
    view.tab.addEventListener('click', () => this.open())
    input.addEventListener('focus', () => this.sync())
    input.addEventListener('blur', () => this.renderHint())
  }

  get busy() {
    return this.phase !== 'idle'
  }

  /** A story is being told and nothing else has the room: cutting in is possible (it pauses the story). */
  get possible() {
    return !!this.hooks.place() && !this.hooks.blocked()
  }

  /** The bar can be used: a story is stopped and nothing else has the room. */
  get available() {
    return !!this.hooks.place() && !this.hooks.blocked() && (this.busy || this.hooks.stopped())
  }

  /** She waits for the listener, who is typing more, instead of going back to the story. */
  private get held() {
    return document.activeElement === this.view.input || !!this.view.input.value.trim() || !!this.hooks.voiceInputActive?.()
  }

  /** Show or hide the bar for the current state; an answer still being written is dropped once
   *  the listener has gone back to the story or to another book. */
  sync() {
    const place = this.hooks.place()
    if (this.phase === 'thinking' && (!place || place.story !== this.at?.story || !this.hooks.stopped() || this.hooks.blocked())) {
      this.cancel()
      // Her line goes back in the box in place of the listener's.
      if (place)
        this.hooks.restore()
    }
    if (this.phase === 'waiting' && (!place || place.story !== this.at?.story || !this.hooks.stopped() || this.hooks.blocked())) {
      // Back to the story without waiting for whoever might have added a line.
      this.drop()
      this.phase = 'idle'
    }
    const guest = this.hooks.guest?.()
    this.view.input.placeholder = `想到什麼？跟${this.view.name}${guest ? `和${guest.name}` : ''}說…（T）`
    const show = this.available && !this.hooks.docked()
    this.view.form.hidden = !show
    this.view.box.classList.toggle('interject', show)
    this.view.tab.hidden = !this.possible
    this.view.send.disabled = this.phase === 'thinking'
    this.renderHint()
  }

  /** The T key or the 插話 button: stop the story if it is playing and put the cursor in the bar. */
  open() {
    if (!this.hooks.place() || this.hooks.blocked())
      return false
    if (!this.hooks.stopped())
      this.hooks.pause()
    if (this.hooks.docked())
      this.hooks.undock()
    this.sync()
    if (this.view.form.hidden)
      return false
    this.view.input.focus()
    return true
  }

  private async submit() {
    const text = this.view.input.value.trim()
    const place = this.hooks.place()
    if (!text || !place || this.phase === 'thinking' || !this.available)
      return
    this.view.input.value = ''
    this.fit()
    // Out of the input, so the space bar and the arrows steer the story again.
    this.view.input.blur()
    this.drop()
    const controller = this.controller = new AbortController()
    const ident = this.ident = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
    this.at = place
    this.phase = 'thinking'
    this.hooks.said(text)
    this.sync()
    let lines: SpokenLine[] = []
    let more = ''
    try {
      const r = await fetch(`/api/stories/${encodeURIComponent(place.story)}/interject`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ index: place.index, text, id: ident }),
        signal: controller.signal,
      })
      const data = await r.json().catch(() => ({}))
      if (!r.ok)
        throw new Error(data.detail ?? `插話沒有送出去（${r.status}）`)
      lines = data.lines ?? []
      more = data.more ?? ''
    }
    catch (e) {
      if (controller.signal.aborted || this.controller !== controller)
        return
      this.phase = 'idle'
      // Back in the input, so it can be sent again.
      if (!this.view.input.value)
        this.view.input.value = text
      this.hooks.error(String((e as Error).message ?? e))
      this.sync()
      return
    }
    if (controller.signal.aborted || this.controller !== controller)
      return
    if (!lines.length) {
      this.finish(true)
      return
    }
    this.say(lines)
    if (more)
      void this.collect(place.story, more, controller)
  }

  private say(lines: SpokenLine[]) {
    this.phase = 'speaking'
    this.last = lines.at(-1)?.speaker
    this.hooks.speak(lines)
    this.sync()
  }

  /** With a guest in the room: take each further turn as it is written, while the answer so far
   *  is being said. A turn nobody takes ends it. */
  private async collect(story: string, ident: string, controller: AbortController) {
    this.pending = ident
    try {
      while (ident) {
        const r = await fetch(`/api/stories/${encodeURIComponent(story)}/interject/more`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id: ident }),
          signal: controller.signal,
        })
        const data = r.ok ? await r.json().catch(() => ({})) : {}
        if (controller.signal.aborted || this.controller !== controller)
          return
        if (data.lines?.length)
          this.say(data.lines)
        ident = data.more ?? ''
      }
    }
    catch {
      // Whatever was said stands; the story goes on without the rest.
    }
    if (controller.signal.aborted || this.controller !== controller)
      return
    this.pending = ''
    if (this.phase === 'waiting')
      this.finish(true)
  }

  private withdraw() {
    this.controller?.abort()
    if (this.at) {
      void fetch(`/api/stories/${encodeURIComponent(this.at.story)}/interject`, {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: this.ident }),
      }).catch(() => {})
    }
  }

  /** Stop waiting for turns that are still being written. */
  private drop() {
    if (!this.pending)
      return
    this.pending = ''
    this.withdraw()
  }

  /** Withdraw a remark she has not answered yet. */
  cancel() {
    if (this.phase !== 'thinking')
      return
    this.phase = 'idle'
    this.withdraw()
  }

  /** Her chat voice went quiet: `finished` when she said everything, false when it was stopped. */
  talkDone(finished: boolean) {
    if (this.phase !== 'speaking')
      return
    if (finished && this.pending) {
      // The other one may still have something to add.
      this.phase = 'waiting'
      this.sync()
      return
    }
    this.finish(finished)
  }

  private finish(finished: boolean) {
    const place = this.hooks.place()
    const same = !!place && place.story === this.at?.story
    this.phase = 'idle'
    this.drop()
    if (!same || !this.hooks.stopped()) {
      // Stopped because the story (or another one) already took the box back.
      this.sync()
      return
    }
    this.hooks.restore()
    if (finished && !this.held && this.hooks.paused() && !this.hooks.blocked())
      this.hooks.resume()
    this.sync()
  }

  /** The note at the box's corner while a remark is being answered. */
  renderHint() {
    if (this.phase === 'idle')
      return
    const { hint, name } = this.view
    const guest = this.hooks.guest?.()
    hint.replaceChildren()
    if (this.phase === 'thinking' || this.phase === 'waiting') {
      const thinking = this.phase === 'thinking'
      // Waiting: the one who has not just spoken is the one who may add something.
      const other = guest && this.last === guest.id ? name : guest?.name ?? name
      const note = document.createElement('span')
      note.textContent = thinking ? `${name}${guest ? `和${guest.name}` : ''}在想怎麼回你… ` : `${other}好像還有話想說… `
      const stop = document.createElement('button')
      stop.type = 'button'
      stop.className = 'together-skip'
      stop.textContent = thinking ? '算了，繼續聽' : '不等了，繼續聽'
      stop.onclick = (e) => {
        e.stopPropagation()
        this.cancel()
        this.drop()
        this.phase = 'idle'
        this.hooks.restore()
        if (this.hooks.paused())
          this.hooks.resume()
        this.sync()
      }
      hint.append(note, stop)
    }
    else {
      hint.textContent = !this.hooks.paused() ? '' : this.held ? `${guest ? '她們' : name}說完會等你` : '說完接著講故事'
    }
  }

  private fit() {
    const input = this.view.input
    input.style.height = 'auto'
    input.style.height = `${Math.min(input.scrollHeight, MAX_HEIGHT)}px`
    input.style.overflowY = input.scrollHeight > MAX_HEIGHT ? 'auto' : 'hidden'
  }
}
