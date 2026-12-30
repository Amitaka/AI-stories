/**
 * 一起寫故事: the bible of a work, her notes on it, and the books it refers to.
 */
import { character } from './character'
import { BIBLE, api, button, h, sure } from './cowrite-ui'
import type { Job, Ref, Source } from './cowrite-ui'
import type { Desk } from './cowrite'
import { openQuestions } from './cowrite-open'
import type { OpenDesk } from './cowrite-open'

/** What these dialogs are given of the desk: nothing of it but this is theirs to touch. */
export type BibleDesk = Pick<Desk, 'build' | 'closeDialog' | 'dialog' | 'fail' | 'overlay' | 'watchJob' | 'work'> & OpenDesk

export async function openBible(desk: BibleDesk) {
  const work = desk.work
  if (!work)
    return
  let data: { files: Record<string, string>, glossary: string, sources: Source[] }
  try {
    data = await api(`/works/${work.id}/bible`)
  }
  catch (e) {
    return desk.fail(e)
  }
  const texts: Record<string, string> = { ...data.files, 'glossary.md': data.glossary }
  let current = 'characters.md'
  const area = h('textarea', { rows: 18, spellcheck: false })
  const tabs = h('nav', { class: 'shelf-tabs' })
  const hint = h('p', { class: 'panel-note' })
  const status = h('span', { class: 'panel-note' })
  const HINTS: Record<string, string> = {
    'summary.md': `全書的摘要。${character.name}每次聊都會先看這一份。`,
    'characters.md': '一個角色一節，用「## 名字」開頭；有別名寫成「## 瑟西（瑟西·羅文·盧斯文）」。場景裡出現這個名字時，她才會讀這一節。',
    'world.md': '世界觀、能力、組織、地理、物品。一個主題一節，用「## 主題」開頭。',
    'timeline.md': '年表。聊到年代或前後順序時她才會翻。',
    'outline.md': '故事從頭到尾會發生的事，一條一節，用「## 名稱」開頭，照順序排；故事設計頁照這個順序列出來。是骨架上的轉折時，在那一節寫一行「節拍：中點」（名稱照故事設計頁上的寫）。',
    'core.md': '故事的核心，一欄一節：## 概念、## 賭注。每欄一兩句話；她聊每一場、起草時都會看。以前記的其他欄留著也可以，她照樣讀。',
    'beats.md': '以前的節拍表。現在節拍標在大綱的條目上，這一頁只當筆記留著，故事設計頁不再讀它（大綱還沒有的那一拍會先顯示這裡記的）。',
    'open.md': '前後不一致、還沒決定的事。她每次都會看到這一份，但不會自己替你決定。',
    'glossary.md': '人名、地名、術語的日文寫法。「日文稿」寫投稿用的寫法，後面括號是念法，例如 白明（ハクメイ）。',
  }
  const show = (name: string) => {
    texts[current] = area.value
    current = name
    area.value = texts[name] ?? ''
    hint.textContent = HINTS[name]
    for (const b of tabs.querySelectorAll('button'))
      b.classList.toggle('on', b.dataset.name === name)
  }
  for (const [name, label] of BIBLE) {
    const b = h('button', { type: 'button', textContent: label, onclick: () => show(name) })
    b.dataset.name = name
    tabs.append(b)
  }
  area.value = texts[current] ?? ''
  const save = async () => {
    texts[current] = area.value
    status.textContent = '儲存中…'
    try {
      for (const [name] of BIBLE)
        await api(`/works/${work.id}/bible/${name}`, 'PUT', { text: texts[name] ?? '' })
      status.textContent = '存好了。'
    }
    catch (e) {
      status.textContent = String((e as Error).message)
    }
  }
  const sources = data.sources.filter(s => s.kind === 'reference')
  const body = [tabs, hint, area]
  desk.dialog(`《${work.title}》的設定集`, body, [
    button('存起來', () => void save(), 'primary'),
    button(sources.length ? `請她重讀設定資料與稿子（${sources.length} 份資料）` : '請她讀稿寫摘要', () => {
      desk.closeDialog()
      void desk.build()
    }, '', '已經整理過的資料和已經有摘要的場景不會重做'),
    // What is still open is settled with her a question at a time; what he typed here goes first.
    button(work.open ? `待確認（${work.open}）：和她定下來` : '待確認', () => void save().then(() => openQuestions(desk)),
      work.open ? 'primary' : '', '前後不一致或還沒決定的事，一條一條和她定下來；這裡改過的會先存起來'),
    status,
  ], true)
  show(current)
}

/** Her own notes on this work: what she keeps of his wishes and of what they settled. He may
 *  read them, put them right, or clear them. */
export async function openNotes(desk: BibleDesk) {
  const work = desk.work
  if (!work)
    return
  let data: { text: string, limit: number, every: number }
  try {
    data = await api(`/works/${work.id}/notes`)
  }
  catch (e) {
    return desk.fail(e)
  }
  const area = h('textarea', { rows: 16, spellcheck: false, value: data.text,
    placeholder: `${character.name}還沒有寫下什麼。聊滿 ${data.every} 則她會整理第一次；你也可以先替她寫幾條。` })
  const status = h('span', { class: 'panel-note' })
  const count = () => {
    const n = area.value.trim().length
    status.textContent = n > data.limit ? `${n}／${data.limit} 字，太長了，存不進去。` : `${n}／${data.limit} 字`
  }
  area.oninput = count
  const send = async (clear: boolean) => {
    status.textContent = clear ? '清除中…' : '儲存中…'
    try {
      const r = await api<{ text: string }>(`/works/${work.id}/notes`, clear ? 'DELETE' : 'PUT', clear ? undefined : { text: area.value })
      area.value = r.text
      status.textContent = clear ? '清掉了。' : '存好了。'
    }
    catch (e) {
      status.textContent = String((e as Error).message)
    }
  }
  let sure = false
  const clear = button('清除', () => {
    if (!sure) {
      sure = true
      clear.textContent = '確定清除'
      return
    }
    sure = false
    clear.textContent = '清除'
    void send(true)
  }, '', '清掉以後找不回來')
  desk.dialog(`${character.name}對《${work.title}》的筆記`, [
    h('p', { class: 'panel-note', textContent: `${character.name}自己記的：你對這部作品的偏好、談定但還沒寫進設定集的事、她想提的點子。每聊 ${data.every} 則她會整份重寫一次，在這張桌上回你的每一則都帶著，閒聊時也記得開頭幾條。只有她看，別的人物各有各的。` }),
    area,
  ], [
    button('存起來', () => void send(false), 'primary'),
    clear,
    status,
  ], true)
  count()
}

// ---- books referred to --------------------------------------------------------------------
/** The books this work borrows from: one tab a book with its cards, and a tab to add another.
 *  `said` is what the status line reads once it is drawn, after a change that drew it again. */
export async function openRefs(desk: BibleDesk, show = '', said = '') {
  const work = desk.work
  if (!work)
    return
  let data: { refs: Ref[], shelf: { id: string, title: string }[], job: Job, compendia?: { id: string, title: string, cards: number }[],
    /** Taken off this work, their cards kept: hung again they are as they were. */
    shelved?: { id: string, title: string, owner: string, kind: string, cards: number }[] }
  try {
    data = await api(`/works/${work.id}/refs`)
  }
  catch (e) {
    return desk.fail(e)
  }
  const running = data.job.state === 'running'
  const tabs = h('nav', { class: 'shelf-tabs' })
  const pane = h('div', {})
  const actions = h('div', { class: 'desk-actions' })
  const status = h('span', { class: 'panel-note' })
  const act = async (call: () => Promise<unknown>, then: () => void) => {
    try {
      await call()
      then()
    }
    catch (e) {
      status.textContent = String((e as Error).message)
    }
  }
  const starts = (ref: Ref, what: string) =>
    h('label', { class: 'check', title: `新作品建立時會掛上這本${what}，並把當時整理得最多的那一份參考卡複製過去。每部作品可以各自按「拿掉這本」；已經有的作品不受影響` },
      h('input', { type: 'checkbox', checked: !!ref.default, onchange: (e) => {
        const box = e.target as HTMLInputElement
        const on = box.checked
        void act(() => api(`/works/${work.id}/refs/${ref.id}/default`, 'PUT', { on }), () => {
          ref.default = on
          status.textContent = on ? '以後開的新作品都會掛上這本。' : '以後開的新作品不會自動掛這本了。'
        }).then(() => { box.checked = !!ref.default })
      } }), ' 以後開新作品都掛這本')
  const save = (ref: Ref, area: HTMLTextAreaElement) =>
    // Drawn again from what was kept: the number of cards and what is left to go through follow the text.
    button('存起來', () => void act(() => api(`/works/${work.id}/refs/${ref.id}`, 'PUT', { text: area.value }),
      () => void openRefs(desk, ref.id, '存好了。')), 'primary')
  const drop = (ref: Ref) =>
    sure('拿掉這本', '確定拿掉？',
      () => void act(() => api(`/works/${work.id}/refs/${ref.id}`, 'DELETE'),
        () => void openRefs(desk, '', ref.cards ? `拿掉了。${ref.cards} 張卡留著，重新掛上就接回來；要刪掉在「＋掛書或圖鑑」。` : '拿掉了。')), '',
      (ref.cards ? `不再掛《${ref.title}》，她不會再拿到這 ${ref.cards} 張卡。卡片留在這部作品裡，重新掛上就接回來` : `不再掛《${ref.title}》`)
      + (data.refs.some(r => r.kind === 'style' && r.of === ref.id) ? '。從這本書整理的寫法卡不受影響，繼續掛著' : ''))
  /** A collection of cards that is no one's book: nothing of a shelf to show, nothing for her to go through. */
  const compendium = (ref: Ref) => {
    const area = h('textarea', { rows: 12, spellcheck: false, value: ref.text })
    pane.replaceChildren(
      h('p', { class: 'panel-note', textContent: `《${ref.title}》　圖鑑　參考卡：${ref.cards} 張` }),
      h('p', { class: 'panel-note', textContent: `圖鑑是現成的參考卡，不屬於哪一本書，五位人物都拿得到。聊到卡片的名稱或別名時${character.name}會拿到那一張，也可以自己查。` }),
      h('p', { class: 'panel-note', textContent: '這一份是這部作品自己的：在這裡改卡片不會動到圖鑑本身，也不會影響別的作品。每張卡的「來源」寫明哪些出自原典、哪些是後人或跑團的補充；這是別人的設定，不會寫進設定集。' }),
      area,
      starts(ref, '圖鑑'))
    actions.replaceChildren(
      save(ref, area),
      ...(ref.fresh
        ? [button(`帶入新增的 ${ref.fresh} 張`, () => void act(() => api(`/works/${work.id}/refs/${ref.id}/sync`, 'POST', {}), () => void openRefs(desk, ref.id)),
            '', '圖鑑後來多出來的卡片加到這部作品；已經在這裡的卡片不會被蓋掉')]
        : []),
      drop(ref),
      status)
  }
  /** Cards on how a book is written, made from the parts he picked: handed to her every time once he has kept them. */
  const style = (ref: Ref) => {
    const area = h('textarea', { rows: 14, spellcheck: false, value: ref.text })
    pane.replaceChildren(
      h('p', { class: 'panel-note', textContent: `《${ref.title}》${ref.author ? `（${ref.author}）` : ''}　寫法卡：${ref.cards} 張` }),
      h('p', { class: ref.draft ? '' : 'panel-note', textContent: ref.draft
        ? `這是${ref.owner_name || character.name}整理出來的草稿，還沒開始用。哪裡好笑、哪裡感人是你的感受：看一遍，改成你的說法、刪掉不對的，按「存起來」之後才會帶進對話。`
        : '這幾張每一則都帶著，不用提到名稱：聊、改一版、故事設計與起草時，她朝這種寫法提案。借的是安排，不是那本書的角色與句子。' }),
      h('p', { class: 'panel-note', textContent: '一張卡一節，用「## 做法名稱」開頭。和其他方向卡合計只帶 4000 字，裝不下的那張會被略過，所以越短越好。要換幾個段落重新整理，到那本書的分頁按「請她整理寫法」。那本書拿掉以後這幾張照樣掛著。' }),
      area,
      starts(ref, '寫法卡'))
    actions.replaceChildren(
      button(ref.draft ? '存起來，開始用' : '存起來', () => void act(() => api(`/works/${work.id}/refs/${ref.id}`, 'PUT', { text: area.value }),
        () => void openRefs(desk, ref.id, ref.draft ? '存好了，下一則開始帶著。' : '存好了。')), 'primary'),
      drop(ref),
      status)
  }
  /** Picking the parts of a book whose writing he liked, for her to take apart. */
  const study = (ref: Ref) => {
    const made = data.refs.find(r => r.kind === 'style' && r.of === ref.id)
    const parts = ref.parts ?? []
    const picked = new Set<number>()
    const count = h('span', { class: 'panel-note' })
    const liked = h('textarea', { rows: 3, maxLength: 600, placeholder: '可以不填。例如：誤會越疊越高的地方很好笑；主角明明很強卻為了小事煩惱；每一篇最後都有點感人。' })
    const start = button('請她開始', () => void act(async () => {
      work.job = await api<Job>(`/works/${work.id}/refs/${ref.id}/style`, 'POST', { parts: [...picked], liked: liked.value })
    }, () => {
      desk.closeDialog()
      desk.watchJob()
    }), 'primary', '會用到她寫稿的接口：每個段落讀一次，最後再寫成卡片，大約幾分鐘')
    const told = () => {
      count.textContent = `挑了 ${picked.size} 段（要 2 到 6 段）`
      start.disabled = picked.size < 2 || picked.size > 6
    }
    const list = h('div', { class: 'desk-part-list' }, ...parts.map(p =>
      h('label', { class: 'check' }, h('input', { type: 'checkbox', onchange: (e) => {
        (e.target as HTMLInputElement).checked ? picked.add(p.part) : picked.delete(p.part)
        told()
      } }), ` ${p.title}`)))
    pane.replaceChildren(
      h('p', { textContent: `覺得《${ref.title}》的節奏、反差或哪種好笑寫得好，想知道它是怎麼做到的：挑幾段你印象最深的，${character.name}一段一段拆開來看，再把幾段都用到的做法寫成最多五張寫法卡。` }),
      h('p', { class: 'panel-note', textContent: '只挑你真的覺得好的段落，兩段以上都出現的做法才算這本書的寫法。這本書是改編作品時，她會對著原作的那幾話看。' }),
      list,
      count,
      h('p', { class: 'panel-note', textContent: '你覺得這本書好在哪：' }),
      liked,
      ...(made ? [h('p', { class: 'panel-note', textContent: `這本書已經有 ${made.cards} 張寫法卡。重新整理時她會看著現在的版本改，寫出來的仍然是草稿，要你再看過才會用。` })] : []))
    actions.replaceChildren(start, button('回到這本書', () => pick(ref.id)), status)
    told()
  }
  const book = (ref: Ref) => {
    if (ref.kind === 'compendium')
      return compendium(ref)
    if (ref.kind === 'style')
      return style(ref)
    const area = h('textarea', { rows: 10, spellcheck: false, value: ref.text })
    // What she is given of the book itself, cards or no cards: so he sees what hanging it brings.
    const note = ref.note ?? {}
    const known = ([['簡介', '簡介'], ['他的評價', '你的評價'], ['一句話總結', '你們聊過'], ['他的感想', '你說過的感想']] as const)
      .filter(([key]) => note[key])
    // Folded until asked for: the cards underneath are what he came to read. It is what she
    // remembers of the book, so it goes with the other memory entries when those are put away.
    const knows = h('details', { class: 'desk-book-note memory-entry' },
      h('summary', { textContent: known.length
        ? `${character.name}陪你寫這部作品時，看得到這本書的${known.map(([, label]) => label).join('、')}`
        : `${character.name}陪你寫這部作品時，看得到這本書的什麼` }),
      ...(known.length
        ? known.map(([key, label]) => h('p', { class: 'pre', textContent: `${label}：${note[key]}` }))
        : [h('p', { class: 'panel-note', textContent: ref.here
            ? '書架上還沒有這本書的簡介、評價或讀後心得。'
            : `這本書在${ref.owner_name || '別人'}的書架上，簡介和你的心得只有她看得到；${character.name}只拿得到下面的參考卡。` })]),
      ...(ref.here && !note['他的評價'] && !note['他的感想']
        ? [h('p', { class: 'panel-note', textContent: `在書架上給這本書寫幾句評價，或聽完和${character.name}聊一聊讀後感，這裡就會多出你的心得。` })]
        : []))
    const state = !ref.here ? `這本書在${ref.owner_name || '別人'}的書架上，新的部分要請她整理；卡片可以照樣看和改。`
      : ref.waiting ? (ref.cards ? '聽過的部分還有一些沒整理成卡片。' : `${character.name}還沒整理這本書。她只整理你已經聽過的部分。`)
        : ref.unheard ? '聽過的部分都整理好了。再往下聽，就能請她整理新的部分。' : '整本都整理好了。'
    pane.replaceChildren(
      h('p', { class: 'panel-note', textContent: `《${ref.title}》${ref.author ? `（${ref.author}）` : ''}` }),
      knows,
      h('p', { class: 'panel-note', textContent: `參考卡：${ref.cards} 張。${state}想借書裡的設定（怪物、物品、世界觀）才需要整理；只想讓她知道你的心得，掛著就夠了。喜歡的是這本書的節奏與寫法，用「請她整理寫法」。` }),
      h('p', { class: 'panel-note', textContent: '一張卡一節，用「## 名稱（別名、別名）」開頭。聊到卡片的名稱或別名時她會拿到那一張，也可以自己查。這是別人的書，不會寫進設定集。' }),
      area,
      starts(ref, '書'))
    actions.replaceChildren(
      save(ref, area),
      ...(ref.here && ref.waiting && !running
        ? [button(ref.cards ? '請她接著整理' : '請她整理成參考卡', () => void act(async () => {
            work.job = await api<Job>(`/works/${work.id}/refs/${ref.id}/build`, 'POST', {})
          }, () => {
            desk.closeDialog()
            desk.watchJob()
          }), '', '會用到她寫稿的接口，一本書要幾分鐘到十幾分鐘')]
        : []),
      ...(ref.here && (ref.parts?.length ?? 0) >= 2 && !running
        ? [button('請她整理寫法', () => study(ref), '', '不是整理設定，而是這本書怎麼寫：挑幾段你覺得寫得好的，她拆出節奏與反差的做法，寫成每一則都帶著的寫法卡')]
        : []),
      drop(ref),
      status)
  }
  const add = () => {
    const choice = h('select', {}, ...data.shelf.map(b => h('option', { value: b.id, textContent: b.title })))
    const ready = data.compendia ?? []
    const set = h('select', {}, ...ready.map(c => h('option', { value: c.id, textContent: `${c.title}（${c.cards} 張）` })))
    const kept = (data.shelved ?? []).filter(k => k.cards)
    pane.replaceChildren(
      ...(kept.length
        ? [h('p', { textContent: '拿掉以後卡片還留著的：書從下面重新掛上，卡片和整理到哪裡都接回來；寫法卡按「掛回來」。' }),
            ...kept.map(k => h('div', { class: 'desk-actions' },
              h('span', { class: 'panel-note', textContent: `《${k.title}》${k.cards} 張` }),
              ...(k.kind === 'style'
                ? [button('掛回來', () => void act(() => api(`/works/${work.id}/refs`, 'POST', { kept: k.id }), () => void openRefs(desk, k.id)))]
                : []),
              sure('刪掉這些卡', '確定刪掉？', () => void act(() => api(`/works/${work.id}/refs/${k.id}/kept`, 'DELETE'),
                () => void openRefs(desk, '', '刪掉了。')), '', '刪了找不回來'))),
            h('hr', {})]
        : []),
      ...(ready.length
        ? [h('p', { textContent: '圖鑑是現成的參考卡，不用先聽過哪一本書：掛上就有，她聊到卡片上的名字時會拿到那一張。' }),
            h('div', { class: 'desk-actions' }, set,
              button('掛上這本圖鑑', () => void act(() => api(`/works/${work.id}/refs`, 'POST', { compendium: set.value }), () => void openRefs(desk, set.value)))),
            h('hr', {})]
        : []),
      h('p', { textContent: `從${character.name}的書架挑一本你聽過的書。掛上以後，她陪你寫這部作品時就看得到這本書的簡介、你的評價和你們聊過的讀後心得。想借書裡的設定（怪物、物品、寫法），再請她把聽過的部分整理成參考卡。` }),
      data.shelf.length ? choice : h('p', { class: 'panel-note', textContent: `${character.name}的書架上沒有可以掛的書：要先聽過一段，而且還沒掛在這部作品上。` }),
      h('p', { class: 'panel-note', textContent: `一部作品最多掛 16 本。參考卡跟著這部作品，五位人物都看得到；書的簡介和你的心得只有${character.name}看得到，因為書在她的書架上。別人的書只借設定和思路，不照搬文字。` }))
    actions.replaceChildren(
      ...(data.shelf.length
        ? [button('掛上這本', () => void act(() => api(`/works/${work.id}/refs`, 'POST', { story: choice.value }), () => void openRefs(desk, choice.value)), 'primary')]
        : []),
      status)
  }
  const pick = (id: string) => {
    status.textContent = ''
    for (const b of tabs.querySelectorAll('button'))
      b.classList.toggle('on', b.dataset.name === id)
    const ref = data.refs.find(r => r.id === id)
    ref ? book(ref) : add()
  }
  for (const ref of data.refs) {
    const b = h('button', { type: 'button', textContent: ref.draft ? `${ref.title}（草稿）` : ref.title, onclick: () => pick(ref.id) })
    b.dataset.name = ref.id
    tabs.append(b)
  }
  const plus = h('button', { type: 'button', textContent: '＋掛書或圖鑑', onclick: () => pick('') })
  plus.dataset.name = ''
  tabs.append(plus)
  desk.dialog(`《${work.title}》的參考資料`, [tabs, pane], [], true)
  desk.overlay!.querySelector('.desk-dialog > .desk-actions')!.replaceWith(actions)
  pick(data.refs.some(r => r.id === show) ? show : said.startsWith('拿掉了') || said === '刪掉了。' ? '' : data.refs[0]?.id ?? '')
  status.textContent = said
}
