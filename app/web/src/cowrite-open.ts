/**
 * 一起寫故事: the open questions of a work, talked over one at a time and settled; and a wording
 * changed everywhere it is used.
 */
import { character } from './character'
import { attachMic } from './mic'
import { NOTE_FILE, api, asWritten, bibleHit, button, h, noteName, sure, written } from './cowrite-ui'
import type { DeskLine, Fix, Hit, OpenItem, Swap } from './cowrite-ui'
import type { Desk } from './cowrite'

/** What these dialogs are given of the desk: nothing of it but this is theirs to touch. */
export type OpenDesk = Pick<Desk, 'ask' | 'closeDialog' | 'dialog' | 'fail' | 'hooks' | 'idea' | 'openScene' | 'overlay' | 'refreshIdea' | 'renderOpenCount' | 'scene' | 'work'>

/** Where a wording was found: a scene by the title he gave it, or a place in the bible. */
const where = (hit: Hit) => bibleHit(hit) ? h('small', { textContent: bibleHit(hit) }) : asWritten(h('small', { textContent: hit.title }))
/** The words around one place a wording stands, with what it is and what it would become. */
const around = (hit: Hit, from: string, to: string) => [
  h('span', {}, written(`…${hit.before}`), asWritten(h('del', { textContent: from })),
    to ? asWritten(h('ins', { textContent: to })) : h('ins', { textContent: '（刪掉）' }), written(`${hit.after}…`)),
  ...(hit.count > 1 ? [`（這一段共 ${hit.count} 處）`] : [])]

// ---- settling what is still open ----------------------------------------------------------
/** The questions her reading of the notes left open, one card each. */
export async function openQuestions(desk: OpenDesk) {
  const work = desk.work
  if (!work)
    return
  let items: OpenItem[]
  try {
    items = (await api<{ items: OpenItem[] }>(`/works/${work.id}/open`)).items
  }
  catch (e) {
    return desk.fail(e)
  }
  work.open = items.length
  desk.renderOpenCount()
  const list = h('div', { class: 'desk-open' })
  for (const item of items) {
    list.append(h('section', {},
      asWritten(h('strong', { textContent: item.title })),
      asWritten(h('p', { class: 'pre', textContent: item.body })),
      h('div', { class: 'desk-actions' },
        // One that sits in a part of the manuscript (what a check found) is taken there: she is
        // asked how that part would change, and can point at the lines and write them out.
        ...(() => {
          const part = /(?:^|\n)改的地方：(.+)$/.exec(item.body)?.[1].trim()
          const scene = part && work.scenes.find(s => s.title === part)
          return scene
            ? [button(`到「${part}」談怎麼改`, async () => {
                desk.closeDialog()
                await desk.openScene(scene.id)
                if (desk.scene?.id === scene.id)
                  void desk.ask('say', `待確認裡記著你檢查時自己提出的「${item.title}」，下面是你當時寫的：\n${item.body.slice(0, 370)}\n（以上的問題和改法都是你寫的，不是我說的。）照你的改法，這一節要改哪幾行、各改成什麼？`)
              }, 'primary', `打開那一節並問${character.name}這件事在那一節要怎麼改；改好以後回來按「這條不用管」把它結掉`)]
            : []
        })(),
        button(item.talk.length ? '接著聊這一條' : '跟她聊這一條', () => void openQuestion(desk, item), 'primary'),
        sure('結掉這一條', '確定結掉？', async () => {
          try {
            await api(`/works/${work.id}/open/settle`, 'POST', { title: item.title, fixes: [] })
            void openQuestions(desk)
          }
          catch (e) {
            desk.fail(e)
          }
        }, '', '已經處理好或不用管了：把這一條從待確認拿掉，不會改設定集'))))
  }
  if (!items.length)
    list.append(h('p', { textContent: '沒有待確認的事了。' }))
  desk.dialog(`待確認的事（${items.length}）`, [
    h('p', { class: 'panel-note', textContent: `${character.name}讀設定和稿子時發現的前後不一致，或還沒決定的事。一條一條和她聊，說定了按「定案」，她提的修改才會寫進設定集，這一條也會從這裡拿掉。` }),
    list,
  ], [], true)
}

/** One open question: talk it over with her, then apply what she proposes to change. */
export function openQuestion(desk: OpenDesk, item: OpenItem) {
  const work = desk.work!
  const log = h('div', { class: 'desk-open-talk' })
  const fixesBox = h('div', { class: 'desk-fixes' })
  const status = h('p', { class: 'panel-note' })
  const input = h('textarea', { rows: 2, maxLength: 500, placeholder: '告訴她你的決定，或再問她一點…' })
  const send = button('說給她聽', () => void say(input.value.trim()), 'primary', 'Enter')
  const row = h('div', { class: 'mic-row' }, input)
  attachMic(input, { blockedBy: send })
  let fixes: { fix: Fix, check: HTMLInputElement }[] = []
  let swaps: { swap: Swap, check: HTMLInputElement, rows: { hit: Hit, check: HTMLInputElement }[] }[] = []
  let busy = false

  const renderLog = () => {
    log.replaceChildren(...item.talk.flatMap((r) => {
      const out: HTMLElement[] = []
      if (r.user)
        out.push(h('p', { class: 'you', textContent: r.user }))
      if (r.lines.length)
        out.push(h('p', { class: 'her', textContent: r.lines.map(l => l.zh).join('') }))
      return out
    }))
    log.scrollTop = log.scrollHeight
  }
  const renderFixes = (found: Fix[]) => {
    fixes = found.map((fix) => {
      const check = h('input', { type: 'checkbox', checked: true })
      fixesBox.append(h('section', { class: 'desk-fix' },
        h('label', { class: 'check' }, check, ` ${NOTE_FILE[fix.file] ?? fix.file}・`, written(noteName(fix)), fix.before ? '' : '（新的條目）'),
        h('div', { class: 'desk-fix-pair' },
          h('div', {}, h('small', { textContent: '現在' }), fix.before ? asWritten(h('p', { class: 'pre', textContent: fix.before })) : h('p', { class: 'pre', textContent: '（還沒有這一條）' })),
          h('div', { class: 'new' }, h('small', { textContent: '改成' }), asWritten(h('p', { class: 'pre', textContent: fix.body }))))))
      return { fix, check }
    })
    settle.hidden = !fixes.length && !swaps.length
  }
  /** A wording to be replaced through the manuscript and the bible: every place it would touch,
   *  each of which can be left out. */
  const renderSwaps = (found: Swap[]) => {
    swaps = found.map((swap) => {
      const total = swap.hits.reduce((n, hit) => n + hit.count, 0)
      const inText = swap.hits.filter(hit => !hit.scene.startsWith('bible')).length
      const check = h('input', { type: 'checkbox', checked: swap.hits.length > 0, disabled: !swap.hits.length })
      const list = h('details', { class: 'desk-hits' }, h('summary', { textContent: '看每一處，把不該換的取消' }))
      const rows = swap.hits.map((hit) => {
        const one = h('input', { type: 'checkbox', checked: true })
        list.append(h('label', {}, one,
          where(hit), ...around(hit, swap.from, swap.to)))
        return { hit, check: one }
      })
      const head = h('label', { class: 'check' }, check,
        swap.hits.length
          ? `：共 ${total} 處，正文 ${inText} 段、設定集 ${swap.hits.length - inText} 條`
          : '：正文和設定集裡都沒有這個寫法，不用換')
      head.insertBefore(h('span', {}, ' 把「', written(swap.from), '」換成「', written(swap.to), '」'), head.lastChild)
      fixesBox.append(h('section', { class: 'desk-fix' }, head, ...(swap.hits.length ? [list] : [])))
      return { swap, check, rows }
    })
    settle.hidden = !fixes.length && !swaps.length
  }
  const say = async (text: string) => {
    if (busy)
      return
    busy = true
    send.disabled = true
    agree.hidden = true
    input.value = ''
    fixesBox.replaceChildren()
    fixes = []
    swaps = []
    settle.hidden = true
    if (text) {
      item.talk.push({ kind: 'open', user: text, ids: [], lines: [] })
      renderLog()
    }
    status.textContent = `${character.name}在想…`
    try {
      const r = await api<{ lines: DeskLine[], live: boolean, problem?: string, fixes?: Fix[], replaces?: Swap[] }>(
        `/works/${work.id}/open/say`, 'POST', { title: item.title, text })
      if (!r.live) {
        if (text)
          item.talk.pop()
        status.textContent = `${character.name}這次沒接上：${r.problem ?? ''}。再說一次看看。`
        return
      }
      status.textContent = ''
      if (text)
        item.talk[item.talk.length - 1].lines = r.lines
      else
        item.talk.push({ kind: 'open', user: '', ids: [], lines: r.lines })
      item.fixes = r.fixes ?? []
      item.replaces = r.replaces ?? []
      renderFixes(item.fixes)
      renderSwaps(item.replaces)
      fixesBox.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
      if (desk.overlay?.contains(log))
        desk.hooks.speak(r.lines, work.title)
    }
    catch (e) {
      if (text)
        item.talk.pop()
      status.textContent = String((e as Error).message)
    }
    finally {
      busy = false
      send.disabled = false
      renderLog()
      offer()
    }
  }
  // She has said what she would choose and nothing is laid out to apply yet: one press says
  // yes to it, so he need not type what she just said back to her.
  const agree = button('照她說的', () => void say('照你說的'), '', `不用打字：告訴${character.name}就照她剛才說的定，她會提出設定集要改成什麼，你看過再按「定案」`)
  const offer = () => {
    agree.hidden = busy || !settle.hidden || !item.talk.at(-1)?.lines.length
  }
  const close = async (ids: string[], replaces: { id: string, skip: string[] }[] = []) => {
    try {
      const r = await api<{ left: number, changed: number }>(`/works/${work.id}/open/settle`, 'POST', { title: item.title, fixes: ids, replaces })
      work.open = r.left
      if (r.changed && desk.scene) {
        // The scene on the desk may be one of those whose wording was just replaced.
        void desk.openScene(desk.scene.id, true)
      }
      desk.hooks.quiet()
      void openQuestions(desk)
    }
    catch (e) {
      status.textContent = String((e as Error).message)
    }
  }
  const settle = button('定案：照勾選的改，這一條結案', () => void close(
    fixes.filter(f => f.check.checked).map(f => f.fix.id),
    swaps.filter(s => s.check.checked).map(s => ({
      id: s.swap.id,
      skip: s.rows.filter(r => !r.check.checked).map(r => `${r.hit.scene}/${r.hit.id}`),
    }))), 'primary')
  settle.hidden = true
  input.onkeydown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault()
      void say(input.value.trim())
    }
  }
  const body = asWritten(h('p', { class: 'pre desk-open-body', textContent: item.body }))
  desk.dialog(item.title, [body, log, fixesBox, status, row], [
    send, agree, settle,
    button('不改設定，直接結案', () => void close([]), '', '這一條不用改任何條目，從待確認拿掉'),
    button('回清單', () => {
      desk.hooks.quiet()
      void openQuestions(desk)
    }),
  ], true)
  renderLog()
  // What she proposed the last time is still waiting to be applied.
  renderFixes(item.fixes ?? [])
  renderSwaps(item.replaces ?? [])
  offer()
  if (!item.talk.length)
    void say('')
  else
    input.focus()
}

/** Find a wording through the manuscript and the bible, and replace it where he leaves it ticked. */
export function openWording(desk: OpenDesk, was = '', now = '') {
  const work = desk.work
  if (!work)
    return
  const from = h('input', { type: 'text', maxLength: 30, placeholder: '現在的寫法，例如 咒力', value: was.slice(0, 30) })
  const to = h('input', { type: 'text', maxLength: 30, placeholder: '換成，例如 靈力', value: now.slice(0, 30) })
  const list = h('div', { class: 'desk-hits', })
  const status = h('p', { class: 'panel-note' })
  let rows: { hit: Hit, check: HTMLInputElement }[] = []
  let found = ''
  // The scene on the desk, when he wants the replacement kept to it.
  const here = desk.scene
  const only = h('input', { type: 'checkbox' })
  let scope = ''
  const run = button('換掉勾選的', async () => {
    if (!found || from.value.trim() !== found)
      return void (status.textContent = '先按「找出來」。')
    try {
      const r = await api<{ changed: number }>(`/works/${work.id}/wording`, 'POST', {
        from: found, to: to.value.trim(), scene: scope, skip: rows.filter(r => !r.check.checked).map(r => `${r.hit.scene}/${r.hit.id}`) })
      status.textContent = `換了 ${r.changed} 處。正文改過的段落原文留在版本紀錄裡，日文版本下次唸的時候會重譯。`
      list.replaceChildren()
      rows = []
      found = ''
      run.hidden = true
      if (desk.scene)
        void desk.openScene(desk.scene.id, true)
      else if (desk.idea)
        void desk.refreshIdea()
    }
    catch (e) {
      status.textContent = String((e as Error).message)
    }
  }, 'primary')
  run.hidden = true
  const find = async () => {
    const term = from.value.trim()
    list.replaceChildren()
    rows = []
    run.hidden = true
    try {
      const scene = here && only.checked ? here.id : ''
      const r = await api<{ hits: Hit[] }>(`/works/${work.id}/wording/find`, 'POST', { from: term, scene })
      found = term
      scope = scene
      const total = r.hits.reduce((n, hit) => n + hit.count, 0)
      const inText = r.hits.filter(hit => !hit.scene.startsWith('bible')).length
      const tip = '不該換的取消勾選（例如剛好是別的詞的一部分）。'
      if (scene)
        status.textContent = r.hits.length ? `這一場裡「${term}」共 ${total} 處，在 ${inText} 段裡。其他場景和設定集不動。${tip}` : `這一場裡沒有「${term}」。`
      else
        status.textContent = r.hits.length
          ? `「${term}」共 ${total} 處：正文 ${inText} 段、設定集 ${r.hits.length - inText} 條。${tip}`
          : `正文和設定集裡都沒有「${term}」。`
      rows = r.hits.map((hit) => {
        const check = h('input', { type: 'checkbox', checked: true })
        list.append(h('label', {}, check,
          where(hit), ...around(hit, term, to.value.trim())))
        return { hit, check }
      })
      run.hidden = !rows.length
    }
    catch (e) {
      status.textContent = String((e as Error).message)
    }
  }
  for (const input of [from, to]) {
    input.onkeydown = (e) => {
      if (e.key === 'Enter' && !e.isComposing)
        void find()
    }
  }
  // What is listed was found in the other range: look again rather than replace the wrong places.
  only.onchange = () => {
    if (found)
      void find()
  }
  desk.dialog('統一用詞', [
    h('p', { class: 'panel-note', textContent: `照字面找，不經過${character.name}。會列出正文和設定集裡的每一處，你看過、按「換掉勾選的」才會動。` }),
    h('div', { class: 'desk-wording' }, from, h('span', { textContent: '→' }), to, button('找出來', () => void find())),
    ...(here ? [h('label', { class: 'desk-wording-only' }, only, '只換這一場：', written(here.title))] : []),
    status, list,
  ], [run, button('關閉', () => desk.closeDialog())], true)
  from.focus()
  if (was && now)
    void find()
}
