import { failure, jsonBody } from './api'
import { DISCUSS_TEXT, discussionBooks } from './discuss'
import type { DiscussBook } from './discuss'
import type { Character } from './character'
import { initScript } from './hans'
import { openStats } from './stats'

const svg = (path: string, cls = '') => `<svg viewBox="0 0 24 24"${cls ? ` class="${cls}"` : ''} aria-hidden="true"><path d="${path}"/></svg>`
const ICON_CHEV = 'M7 10l5 5 5-5z'
const ICON_TICK = 'M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z'
const ICON_BOOK = 'M6 2h11a2 2 0 0 1 2 2v14H7a1 1 0 0 0 0 2h12v2H7a3 3 0 0 1-3-3V4a2 2 0 0 1 2-2zm2 4v2h8V6zm0 4v2h6v-2z'

function el<K extends keyof HTMLElementTagNameMap>(tag: K, props: Partial<HTMLElementTagNameMap[K]> = {}, children: (Node | string)[] = []) {
  const node = Object.assign(document.createElement(tag), props)
  node.append(...children)
  return node
}

/** The pill at the top right: current character (opens the switch menu) and the 角色書 button. */
function buildCharacterBar(current: Character, all: Character[]) {
  const bar = el('div', { id: 'char-bar' })
  const toggle = el('button', { id: 'char-current', type: 'button', title: '切換人物' })
  toggle.setAttribute('aria-haspopup', 'menu')
  toggle.setAttribute('aria-expanded', 'false')
  toggle.append(el('span', { className: 'char-dot' }), el('span', { textContent: current.name }), el('span', { className: 'room', textContent: current.room }))
  toggle.insertAdjacentHTML('beforeend', svg(ICON_CHEV, 'chev'))

  const menu = el('ul', { id: 'char-menu', role: 'menu', hidden: true })
  for (const c of all) {
    const item = el('button', { type: 'button', role: 'menuitem' })
    if (c.id === current.id) item.setAttribute('aria-current', 'true')
    const dot = el('span', { className: 'char-dot' })
    dot.style.setProperty('--dot', c.accent)
    item.append(dot, el('span', { className: 'who' }, [el('b', { textContent: c.name }), el('small', { textContent: c.room })]))
    item.insertAdjacentHTML('beforeend', svg(ICON_TICK, 'tick'))
    item.onclick = () => {
      close()
      if (c.id === current.id) return
      const url = new URL(location.href)
      url.searchParams.set('character', c.id)
      // A book opened by link belongs to this room's shelf, not the next one's.
      url.searchParams.delete('story')
      localStorage.setItem('ai-character', c.id)
      // The room tidies up before it is left: a book being read goes back on the shelf.
      document.dispatchEvent(new CustomEvent('character-switch'))
      location.assign(url)
    }
    menu.append(el('li', { role: 'none' }, [item]))
  }

  const open = () => {
    menu.hidden = false
    toggle.setAttribute('aria-expanded', 'true')
    menu.querySelector<HTMLButtonElement>('[aria-current="true"]')?.focus()
  }
  const close = () => {
    menu.hidden = true
    toggle.setAttribute('aria-expanded', 'false')
  }
  toggle.onclick = () => (menu.hidden ? open() : close())
  document.addEventListener('pointerdown', e => { if (!bar.contains(e.target as Node)) close() })
  menu.addEventListener('keydown', e => {
    // Keep arrows / Enter / Esc inside the menu instead of driving the story player.
    e.stopPropagation()
    const items = [...menu.querySelectorAll<HTMLButtonElement>('button')]
    const i = items.indexOf(document.activeElement as HTMLButtonElement)
    if (e.key === 'Escape') { close(); toggle.focus() }
    else if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus() }
    else if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus() }
  })

  const edit = el('button', { id: 'edit-persona', type: 'button', title: `${current.name} 的角色書` })
  edit.setAttribute('aria-label', '角色書')
  edit.innerHTML = svg(ICON_BOOK)
  edit.onclick = () => void openPersona()

  const memory = el('button', { id: 'edit-memory', type: 'button', title: `${current.name}記得的事`, textContent: '記得的事' })
  memory.onclick = () => void openMemory()

  const stats = el('button', { id: 'open-stats', type: 'button', title: `在${current.name}房間的紀錄`, textContent: '統計' })
  stats.onclick = () => void openStats(current)

  bar.append(toggle, el('span', { className: 'sep' }), edit, memory, stats, menu)
  document.querySelector('#top-right')!.prepend(bar)
}

let openPersona = async () => {}
let openMemory = async () => {}

function buildMemoryDialog(current: Character) {
  const dialog = el('dialog', { id: 'memory-dialog', className: 'memory-dialog' })
  dialog.innerHTML = `
    <header>
      <button type="button" class="text-btn back" hidden>← 閒聊記憶</button>
      <div class="titles"><h2></h2><p></p></div>
      <button type="button" class="text-btn picking">選書心得</button>
      <button type="button" class="text-btn telling">說書心得</button>
      <button type="button" class="x" aria-label="關閉">×</button>
    </header>
    <textarea aria-label="記憶內容" spellcheck="false"></textarea>
    <details class="reading">
      <summary>讀過的書<span class="count"></span></summary>
      <div class="reading-body">
        <h3>講給你聽過的書</h3><ul class="told"></ul>
        <h3>當客人聽過的書</h3><ul class="heard"></ul>
        <h3>你刪掉的書</h3><ul class="removed"></ul>
        <p class="reading-note">播放時自動記下，不用編輯。從頭重講講過的書時會先說一句；去別人房間聽過的書，入場時會提起。標著「聊過」的書，點一下就能在上面看那本書的讀後筆記。刪掉的書推薦時會避開；直接貼連結就還是會講，只是她會記得你刪過。</p>
        <button type="button" class="text-btn forget">清除讀書紀錄</button>
      </div>
    </details>
    <footer>
      <p class="persona-status" role="status"></p>
      <button type="button" class="text-btn clear">清除記憶</button>
      <button type="button" class="text-btn cancel">關閉</button>
      <button type="button" class="text-btn primary save">儲存<kbd>Ctrl+S</kbd></button>
    </footer>`
  document.body.append(dialog)
  const heading = dialog.querySelector('h2')!
  const subtitle = dialog.querySelector<HTMLElement>('header p')!
  const back = dialog.querySelector<HTMLButtonElement>('.back')!
  const text = dialog.querySelector('textarea')!
  const status = dialog.querySelector<HTMLElement>('.persona-status')!
  const save = dialog.querySelector<HTMLButtonElement>('.save')!
  const clear = dialog.querySelector<HTMLButtonElement>('.clear')!
  let saved = ''
  let writing = false
  /** What the editor shows: her talk memory (null), or one book's reading notes. */
  let book: DiscussBook | null = null
  /** Her two short lists, shown in the editor instead: how she picks books, and how the listener wants them told. */
  const LISTS = {
    picking: {
      name: '選書心得',
      subtitle: '聊完書後自己整理的挑書做法 · 最多 8 條、800 字 · 下次請她推薦時會照著挑',
      placeholder: '還沒有選書心得。聊完一本書、聊到怎麼挑書或哪種書容易踩雷之後會自動整理。也可以在這裡填寫，一行一條。',
      erase: '之後聊書時會從頭整理。',
    },
    telling: {
      name: '說書心得',
      subtitle: '你對講法提過、每本書都適用的要求 · 最多 8 條、800 字 · 寫稿、續寫與重寫時都會照做',
      placeholder: '還沒有說書心得。點故事或聊書時說了「以後都這樣講」這類不限一本書的要求，會自動整理進來。也可以在這裡填寫，一行一條。',
      erase: '之後點故事或聊書時提到的要求會從頭整理。',
    },
  }
  let list: keyof typeof LISTS | null = null
  const listButtons = {
    picking: dialog.querySelector<HTMLButtonElement>('.picking')!,
    telling: dialog.querySelector<HTMLButtonElement>('.telling')!,
  }
  const limit = () => list ? 800 : 1500
  const reading = dialog.querySelector<HTMLDetailsElement>('.reading')!
  const forget = reading.querySelector<HTMLButtonElement>('.forget')!
  interface Told { id: string, title: string, times: number, last: string, furthest: number, total: number }
  interface Heard { id: string, host_name: string, title: string, visits: number, last: string, heard: number, total: number }
  interface Removed { id: string, title: string, detail: string, times: number, last: string }
  const row = (title: string, detail: string, last: string) => el('li', {}, [
    el('b', { textContent: `《${title}》` }), el('span', { textContent: detail }), el('time', { textContent: last })])
  let discussed: DiscussBook[] = []
  const markSelected = () => {
    for (const li of reading.querySelectorAll<HTMLElement>('li[data-story]'))
      li.classList.toggle('selected', li.dataset.story === book?.story_id)
  }
  const length = () => [...text.value].length
  const update = (message = '') => {
    status.textContent = message || `${length()} / ${limit()} 字${text.value !== saved ? ' · 尚未儲存' : ''}`
    save.disabled = writing || text.disabled || length() > limit()
    clear.disabled = writing || text.disabled
  }
  const url = () => list ? `/api/${list}` : book ? `/api/stories/${encodeURIComponent(book.story_id)}/discuss/notes` : '/api/talk-memory'
  const leave = () => !writing && (text.disabled || text.value === saved || confirm(list
    ? `${LISTS[list].name}還沒儲存，確定要離開嗎？`
    : book
      ? `《${book.title}》的${DISCUSS_TEXT.notes}還沒儲存，確定要離開嗎？`
      : '記憶還沒儲存，確定要離開嗎？'))
  /** Load her talk memory (null), one of her two lists, or one book's notes into the editor. */
  const show = async (target: DiscussBook | keyof typeof LISTS | null, force = false) => {
    const wanted = typeof target === 'string' ? null : target
    const wantedList = typeof target === 'string' ? target : null
    if (!force && wantedList === list && (wanted?.story_id ?? null) === (book?.story_id ?? null))
      return
    if (!force && !leave())
      return
    book = wanted
    list = wantedList
    heading.textContent = list
      ? `${current.name}的${LISTS[list].name}`
      : book ? `《${book.title}》的${DISCUSS_TEXT.notes}` : `${current.name}記得的事`
    subtitle.textContent = list
      ? LISTS[list].subtitle
      : book
        ? `只屬於${current.name}和這本書 · 最多 1500 字 · 再聊這本與續寫時會參考`
        : '只屬於這位人物 · 最多 1500 字 · Claude 在新話題讀取，API 接口於下一則讀取'
    text.placeholder = list
      ? LISTS[list].placeholder
      : book
        ? '還沒有這本書的讀後筆記，聊過之後會自動整理。也可以在這裡填寫。'
        : '還沒有記憶，聊聊之後會自動整理。也可以在這裡填寫。'
    clear.textContent = list ? '清除心得' : book ? DISCUSS_TEXT.clear : '清除記憶'
    back.hidden = !book && !list
    listButtons.picking.hidden = list === 'picking'
    listButtons.telling.hidden = list === 'telling'
    markSelected()
    saved = text.value = ''
    text.disabled = true
    update('讀取中…')
    try {
      const response = await fetch(url(), { cache: 'no-store' })
      if (!response.ok)
        throw new Error(list ? `${LISTS[list].name}讀取失敗` : book ? DISCUSS_TEXT.notesFailure : '記憶讀取失敗')
      saved = text.value = (await response.json()).text ?? ''
      text.disabled = false
      update()
      text.focus()
    }
    catch (e) { update(String(e instanceof Error ? e.message : e)) }
  }
  const showReading = (data: { told: Told[], heard: Heard[], removed?: Removed[] }) => {
    const removed = data.removed ?? []
    const empty = (text: string) => el('li', { className: 'empty', textContent: text })
    reading.querySelector('.told')!.replaceChildren(...(data.told.length ? data.told.map(b => row(b.title,
      b.times ? `講完 ${b.times} 次` : `講到第 ${b.furthest}／${b.total} 句`, b.last)) : [empty('還沒有講過的書')]))
    reading.querySelector('.heard')!.replaceChildren(...(data.heard.length ? data.heard.map(b => row(b.title,
      `在${b.host_name}那裡 · 去聽過 ${b.visits} 次 · 聽過 ${b.heard}／${b.total} 句`, b.last)) : [empty('還沒有去別人房間聽過書')]))
    reading.querySelector('.removed')!.replaceChildren(...(removed.length ? removed.map(b => row(b.title,
      b.detail + (b.times > 1 ? ` · 刪過 ${b.times} 次` : ''), b.last)) : [empty('沒有刪掉的書')]))
    reading.querySelector('.count')!.textContent = ` · ${data.told.length + data.heard.length} 本`
    const toldList = reading.querySelector<HTMLElement>('.told')!
    for (const entry of discussed.filter(b => b.has_notes || b.has_history)) {
      const index = data.told.findIndex(b => b.id === entry.story_id)
      let li = index >= 0 ? toldList.children[index] as HTMLElement : undefined
      if (!li) {
        toldList.querySelector('.empty')?.remove()
        li = row(entry.title, DISCUSS_TEXT.discussed, entry.last)
        toldList.append(li)
      }
      else {
        li.querySelector('span')?.append(` · ${DISCUSS_TEXT.discussed}`)
      }
      li.dataset.story = entry.story_id
      li.tabIndex = 0
      li.title = `在上面看《${entry.title}》的${DISCUSS_TEXT.notes}`
      li.onclick = () => void show(entry)
      li.onkeydown = (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          void show(entry)
        }
      }
    }
    markSelected()
    forget.disabled = !data.told.length && !data.heard.length && !removed.length
  }
  const loadReading = async () => {
    try {
      const [response, books] = await Promise.all([fetch('/api/reading', { cache: 'no-store' }), discussionBooks()])
      discussed = books.notes_books ?? books.books
      if (response.ok)
        showReading(await response.json())
    }
    catch {}
  }
  forget.onclick = async () => {
    if (!confirm(`確定清除${current.name}的讀書紀錄嗎？講過、聽過與刪掉的書都會忘記，下次重講不會再提起，刪掉的書也可能再被推薦。讀後筆記不會清除。`))
      return
    forget.disabled = true
    try {
      const response = await fetch('/api/reading', { method: 'DELETE' })
      if (response.ok)
        showReading({ told: [], heard: [] })
    }
    catch {}
    finally { await loadReading() }
  }
  const close = () => {
    if (leave())
      dialog.close()
  }
  openMemory = async () => {
    dialog.showModal()
    void loadReading()
    await show(null, true)
  }
  const write = async (erase = false) => {
    if (writing || text.disabled || (!erase && length() > limit()))
      return
    if (erase && !confirm(list
      ? `確定清除${current.name}的${LISTS[list].name}嗎？${LISTS[list].erase}`
      : book
        ? `確定清除《${book.title}》的${DISCUSS_TEXT.notes}嗎？之後聊這本書時會重新整理。`
        : `確定清除${current.name}的記憶嗎？目前 Claude 對話已讀取的內容會在換個話題後消失。`))
      return
    const value = erase ? '' : text.value
    writing = true
    text.disabled = true
    update(erase ? '清除中…' : '儲存中…')
    try {
      const response = await fetch(url(), erase ? { method: 'DELETE' } : jsonBody({ text: value }, 'PUT'))
      if (!response.ok)
        throw new Error(await failure(response, `沒有存成功（${response.status}）`))
      saved = text.value = value
      update(erase ? '已清除' : '已儲存')
    }
    catch (e) { update(`儲存失敗：${e instanceof Error ? e.message : e}`) }
    finally {
      writing = false
      text.disabled = false
      save.disabled = length() > limit()
      clear.disabled = false
    }
  }
  text.addEventListener('input', () => update())
  back.onclick = () => void show(null)
  listButtons.picking.onclick = () => void show('picking')
  listButtons.telling.onclick = () => void show('telling')
  save.onclick = () => void write()
  clear.onclick = () => void write(true)
  dialog.querySelector<HTMLButtonElement>('.x')!.onclick = close
  dialog.querySelector<HTMLButtonElement>('.cancel')!.onclick = close
  dialog.addEventListener('cancel', (e) => {
    e.preventDefault()
    close()
  })
  dialog.addEventListener('click', (e) => {
    if (e.target === dialog)
      close()
  })
  dialog.addEventListener('keydown', (e) => {
    e.stopPropagation()
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault()
      void write()
    }
  })
}

function buildPersonaDialog(current: Character) {
  const dialog = el('dialog', { id: 'persona-dialog' })
  dialog.innerHTML = `
    <header>
      <div class="titles"><h2></h2><p></p></div>
      <button type="button" class="x" aria-label="關閉" title="關閉 (Esc)">×</button>
    </header>
    <textarea aria-label="角色書內容" spellcheck="false"></textarea>
    <footer>
      <p class="persona-status" role="status"></p>
      <button type="button" class="text-btn cancel">關閉</button>
      <button type="button" class="text-btn primary save">儲存<kbd>Ctrl+S</kbd></button>
    </footer>`
  document.body.append(dialog)
  dialog.querySelector('h2')!.textContent = `${current.name} 的角色書`
  dialog.querySelector('header p')!.textContent = `${current.room} · 儲存後，下一則訊息就會用新的設定`
  const text = dialog.querySelector('textarea')!
  const status = dialog.querySelector<HTMLElement>('.persona-status')!
  const save = dialog.querySelector<HTMLButtonElement>('.save')!
  let saved = ''

  const setStatus = (msg: string, dirty = false) => {
    status.textContent = msg
    status.classList.toggle('dirty', dirty)
  }
  const isDirty = () => text.value !== saved
  const tryClose = () => {
    if (isDirty() && !confirm('角色書還沒儲存，確定要關閉嗎？')) return
    dialog.close()
  }

  openPersona = async () => {
    setStatus('讀取中…')
    text.value = ''
    text.disabled = true
    dialog.showModal()
    try {
      const r = await fetch('/api/persona', { cache: 'no-store' })
      if (!r.ok) throw new Error('角色書讀取失敗')
      saved = text.value = (await r.json()).text
      text.disabled = false
      setStatus('')
      text.focus()
      text.setSelectionRange(0, 0)
      text.scrollTop = 0
    } catch (e) { setStatus(String(e instanceof Error ? e.message : e), true) }
  }

  const doSave = async () => {
    if (text.disabled) return
    save.disabled = true
    setStatus('儲存中…')
    try {
      const r = await fetch('/api/persona', jsonBody({ text: text.value }, 'PUT'))
      if (!r.ok) throw new Error(await failure(r, `沒有存成功（${r.status}）`))
      saved = text.value
      setStatus('已儲存')
    } catch (e) { setStatus(`儲存失敗：${e instanceof Error ? e.message : e}`, true) }
    save.disabled = false
  }

  text.addEventListener('input', () => setStatus(isDirty() ? '尚未儲存' : '', isDirty()))
  save.onclick = () => void doSave()
  dialog.querySelector<HTMLButtonElement>('.x')!.onclick = tryClose
  dialog.querySelector<HTMLButtonElement>('.cancel')!.onclick = tryClose
  dialog.addEventListener('cancel', e => { e.preventDefault(); tryClose() })
  dialog.addEventListener('click', e => { if (e.target === dialog) tryClose() })
  dialog.addEventListener('keydown', e => {
    // Typing in the editor must not reach the player's shortcuts (space, arrows, A, L…).
    e.stopPropagation()
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); void doSave() }
  })
}

/** Tell the server this page is open; once every player page is closed it stops itself.
 *  A window the browser puts to sleep (paused, silent) says so instead of just going quiet, so the
 *  server keeps the voice model loaded until the window is really closed. */
function reportPresence() {
  const page = crypto.randomUUID()
  const beat = () => void fetch('/api/presence', { method: 'POST', body: page, keepalive: true }).catch(() => {})
  try {
    // A slept page the browser later discarded reloads in the same tab without a pagehide,
    // so its old id would otherwise count as open forever.
    const before = sessionStorage.getItem('presence-page')
    if (before && (document as Document & { wasDiscarded?: boolean }).wasDiscarded)
      navigator.sendBeacon('/api/presence/leave', before)
    sessionStorage.setItem('presence-page', page)
  } catch {}
  beat()
  setInterval(beat, 15_000)
  document.addEventListener('visibilitychange', () => { if (!document.hidden) beat() })
  document.addEventListener('freeze', () => navigator.sendBeacon('/api/presence/sleep', page))
  document.addEventListener('resume', beat)
  addEventListener('pageshow', e => { if (e.persisted) beat() })
  addEventListener('pagehide', () => navigator.sendBeacon('/api/presence/leave', page))
}

async function start() {
  const { character, characters, characterPrefix } = await import('./character')
  reportPresence()
  document.documentElement.style.setProperty('--accent', character.accent)
  document.documentElement.style.setProperty('--character-name', JSON.stringify(character.name))
  const roomVersion = encodeURIComponent(character.background_version ?? '')
  document.documentElement.style.setProperty('--room-night', `url('${characterPrefix}/bg/room_night.png?v=${roomVersion}')`)
  document.documentElement.style.setProperty('--room-day', `url('${characterPrefix}/bg/room_day.png?v=${roomVersion}')`)
  document.title = `${character.name} · AI 說故事`
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) {
    const node = walker.currentNode
    node.textContent = node.textContent?.replaceAll('說書人', character.name) ?? ''
  }
  for (const el of document.querySelectorAll<HTMLElement>('[title], [placeholder]')) {
    for (const attr of ['title', 'placeholder']) {
      const value = el.getAttribute(attr)
      if (value) el.setAttribute(attr, value.replaceAll('說書人', character.name))
    }
  }
  await initScript()
  buildCharacterBar(character, characters)
  buildPersonaDialog(character)
  buildMemoryDialog(character)
  await import('./main')
}
void start().catch(e => {
  document.querySelector('#splash-line')!.textContent = `載入失敗：${e.message}。請重新整理。`
})
