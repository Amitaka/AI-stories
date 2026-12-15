/**
 * 一起寫故事: a finished work on its way out. Exporting it, the sheet for the posting form, and
 * a scenario for pixiv.
 */
import { character, characters } from './character'
import { attachMic } from './mic'
import { api, asWritten, button, count, h, seatsTables, seatsWord } from './cowrite-ui'
import type { DeskLine, PixivSheet, PixivView, Seats, Sheet, TagUse } from './cowrite-ui'
import type { Desk } from './cowrite'

/** What these dialogs are given of the desk: nothing of it but this is theirs to touch. */
export type PublishDesk = Pick<Desk, 'closeDialog' | 'dialog' | 'fail' | 'hooks' | 'leave' | 'overlay' | 'pixivDraft' | 'seatsRow' | 'sheetDraft' | 'work'>

export function openExport(desk: PublishDesk) {
  const work = desk.work
  if (!work)
    return
  const out = h('div', { class: 'desk-export' })
  const run = async (lang: 'ja' | 'zh') => {
    out.textContent = lang === 'ja' ? `匯出中…場景的標題還沒有日文時，${character.name}會先譯標題，要等一下。` : '匯出中…'
    try {
      const r = await api<{ folder: string, files: string[], missing: { title: string, state: string }[], untitled?: string[], submission?: string, data?: { path: string, rows: Record<string, number>, undecided: number, copy?: string, copy_problem?: string } }>(`/works/${work.id}/export`, 'POST', { lang })
      const scenes = [...new Set(r.missing.map(m => m.title))]
      out.replaceChildren(
        h('p', { textContent: `匯出了 ${r.files.length} 個檔案，放在：` }),
        asWritten(h('p', { class: 'pre', textContent: r.folder })),
        ...(r.data ? [h('p', { textContent: '給遊戲引擎讀的資料（JSON）放在：' }), asWritten(h('p', { class: 'pre', textContent: r.data.path })),
          ...(r.data.copy ? [h('p', { textContent: '也寫進了遊戲專案：' }), asWritten(h('p', { class: 'pre', textContent: r.data.copy }))] : []),
          ...(r.data.copy_problem ? [h('p', { class: 'panel-note warn', textContent: `遊戲專案那一份沒有寫成：${r.data.copy_problem}` })] : []),
          h('p', { class: 'panel-note', textContent: Object.keys(r.data.rows).length
            ? `讀到的表：${Object.entries(r.data.rows).map(([title, n]) => `${title} ${n} 行`).join('、')}。`
              + (r.data.undecided ? `其中 ${r.data.undecided} 欄還寫著「（還沒定）」，照樣匯出。` : '')
            : '各節還沒有照表的寫法寫的行（「- 名稱｜欄位：內容」），資料檔裡只有各節的文字。' })] : []),
        ...(r.submission ? [h('p', { textContent: '投稿資料另外放在：' }), asWritten(h('p', { class: 'pre', textContent: r.submission }))] : []),
        ...(lang === 'ja' && r.untitled?.length ? [h('p', { class: 'panel-note warn', textContent: `有 ${r.untitled.length} 場的標題這次沒有譯成日文，檔案裡先用中文標題：${r.untitled.slice(0, 8).join('、')}${r.untitled.length > 8 ? '…' : ''}。再匯出一次會重試。` })] : []),
        ...(r.missing.length ? [h('p', { class: 'panel-note warn', textContent: `有 ${r.missing.length} 段還沒有日文版本或中文改過還沒重譯，沒有放進日文稿。在這些場景：${scenes.slice(0, 8).join('、')}${scenes.length > 8 ? '…' : ''}。請她把那幾段唸過一次就會補上。` })] : []))
    }
    catch (e) {
      out.textContent = String((e as Error).message)
    }
  }
  // Which character mainly wrote the work: the book she makes of it says so.
  const writer = h('select', {}, ...characters.map(c => h('option', { value: c.id, textContent: c.name, selected: c.id === (work.writer || character.id) })))
  /** The manuscript handed to her as the original of a book: she retells it in her own words,
   *  the way she does a novel from a site. The desk is left and she is asked for it. */
  const tell = async () => {
    out.textContent = '把稿子交給她…'
    try {
      const r = await api<{ title: string, writer: string, chapters: number, chars: number, request: string }>(`/works/${work.id}/tell`, 'POST', { writer: writer.value })
      work.writer = writer.value
      desk.closeDialog()
      desk.leave()
      desk.hooks.tell(r.request)
    }
    catch (e) {
      out.textContent = String((e as Error).message)
    }
  }
  /** A scenario goes to the 跑團 shelf of all five, where it is kept like one read from pixiv. */
  const toTable = async () => {
    out.textContent = '放上跑團桌…'
    try {
      const r = await api<{ title: string, chars: number, players: Seats, authors: string[], excused: string[], shelves: number }>(`/works/${work.id}/table`, 'POST',
        { authors: writers.filter(w => w.box.checked).map(w => w.id) })
      out.replaceChildren(
        h('p', { textContent: `《${r.title}》（${count(r.chars)} 字、${seatsWord(r.players)}）放上跑團桌了。${seatsTables(r.players)}離開創作桌以後，在書架「跑團」分頁的「保存的劇本」可以找到，標章是「創作桌」；五位人物的書架上都有。` }),
        h('p', { class: 'panel-note', textContent: (r.authors.length
          ? `${r.authors.join('、')}算這份劇本的作者，上桌時只能當主持人，不能當玩家。`
          : '這份劇本沒有算作者的人物，五位都可以當主持人或玩家。')
          + (r.excused.length ? `${r.excused.join('、')}你沒有勾，可以當玩家。` : '') }),
        h('p', { class: 'panel-note', textContent: '之後劇本改了，再放一次就會換成新的，玩過幾次和評價都留著。' }))
    }
    catch (e) {
      out.textContent = String((e as Error).message)
    }
  }
  // Who counts as a writer of the scenario is his to say, among those who were at the desk for it.
  const writers: { id: string, box: HTMLInputElement }[] = []
  if (work.kind === 'scenario') {
    const who = h('div', { class: 'desk-field' }, h('span', { class: 'panel-note', textContent: '在看誰陪你寫過…' }))
    void api<{ placed: boolean, writers: { id: string, name: string, on: boolean }[] }>(`/works/${work.id}/table`).then((r) => {
      if (!r.writers.length)
        return void who.replaceChildren(h('span', { class: 'panel-note', textContent: '還沒有哪位人物在創作桌聊過或寫過這份劇本，五位都可以當主持人或玩家。' }))
      who.replaceChildren('誰算這份劇本的作者（勾著的知道真相，上桌只能當主持人；只是路過、沒看到真相的可以取消）',
        ...r.writers.map((w) => {
          const box = h('input', { type: 'checkbox', checked: w.on })
          writers.push({ id: w.id, box })
          return h('label', { class: 'check' }, box, ` ${w.name}`)
        }))
    }).catch((e) => {
      who.replaceChildren(h('span', { class: 'panel-note warn', textContent: String((e as Error).message) }))
    })
    desk.dialog('匯出', [
      h('div', { class: 'desk-shelve' },
        h('p', { class: 'panel-note', textContent: '放上跑團桌：把各節寫好的文字合成一份劇本，放進五位人物「保存的劇本」。' }),
        desk.seatsRow(work, () => {}),
        who,
        button('放上跑團桌', () => void toTable(), 'primary')),
      out,
    ], [button('匯出中文稿', () => void run('zh'), '', '各節各一個純文字檔，另有整份合成一檔的版本'),
      button('投稿到 pixiv', () => void openPixiv(desk), '', `當成『クトゥルフ神話TRPG』的劇本投到 pixiv 小說：${character.name}把各節譯成日文，排成 pixiv 的本文與投稿資料`)])
    return
  }
  if (work.kind === 'game') {
    const place = h('input', { type: 'text', maxLength: 400, value: work.data_file ?? '', placeholder: 'D:\\MyGame\\data\\game_data.json' })
    // A game's script is taken out as it is written: nothing reads it but whoever builds the game.
    desk.dialog('匯出', [
      h('p', { class: 'panel-note', textContent: '匯出兩樣東西：中文稿（各節各一個純文字檔，另有整份合成一檔的版本），和一份給遊戲引擎讀的 JSON：各節裡照表的寫法寫的每一行（數值、物品、階段、台詞）都轉成一筆資料，欄位名稱照稿子裡寫的。稿子改了再匯出一次就會換新。' }),
      h('label', { class: 'desk-field' }, '遊戲專案裡的資料檔（可以不填）', place),
      h('p', { class: 'panel-note', textContent: '填了以後，每次匯出也會把那份 JSON 直接寫到這個位置，遊戲重新執行就讀到新的內容。寫完整路徑，例如 D:\\MyGame\\data\\game_data.json；只填資料夾會用 game_data.json 當檔名。那個檔案每次都整份換掉，不要在裡面手改。' }),
      out,
    ], [button('匯出稿子與遊戲資料', async () => {
      // Where the copy goes is kept with the work as he typed it, before anything is written.
      if (place.value.trim() !== (work.data_file ?? '')) {
        try {
          work.data_file = (await api<{ data_file?: string }>(`/works/${work.id}`, 'PUT', { data_file: place.value.trim() })).data_file
          place.value = work.data_file ?? ''
        }
        catch (e) {
          return void (out.textContent = String((e as Error).message))
        }
      }
      await run('zh')
    }, 'primary')])
    return
  }
  const actions = []
  // What was read aloud has a Japanese version whatever the work is headed for, and that can
  // be taken out too; the work's languages only say which one is offered first.
  const wanted = work.target.includes('ja')
  const hasJa = wanted || work.scenes.some(s => s.translated > 0)
  if (hasJa)
    actions.push(button('匯出日文稿', () => void run('ja'), wanted ? 'primary' : ''))
  actions.push(button('匯出中文稿', () => void run('zh'), wanted ? '' : 'primary'))
  if (hasJa)
    actions.push(button('投稿資料', () => void openSubmission(desk), '', '投稿頁除了正文要填的幾欄：日文書名、一句話、簡介、類型、分級、標籤'))
  desk.dialog('匯出', [
    h('p', { class: 'panel-note', textContent: '一個場景一個純文字檔，段落之間空一行，可以直接貼到投稿欄。中文稿另外有整本合成一檔的版本。' }),
    h('div', { class: 'desk-shelve' },
      h('p', { class: 'panel-note', textContent: `說書版：把這部作品當成原作交給${character.name}，她像改編なろう／カクヨム的小說那樣，用自己的話重講成一本書。按了會離開創作桌，到點故事那邊請她開始；不需要日文版本。之後稿子改了再交一次，她讀到的就是新的。` }),
      h('label', { class: 'desk-field' }, '這個故事主要是誰寫的（書架上會標「執筆」）', writer),
      button(`交給${character.name}說書`, () => void tell(), 'primary')),
    out,
  ], actions)
}

/** What the posting form of カクヨム asks for besides the text. She writes a draft, he talks it
 *  over with her and takes what she proposes a field at a time; only saving keeps it. */
export async function openSubmission(desk: PublishDesk, note = '') {
  const work = desk.work
  if (!work)
    return
  let got: { sheet: Sheet | null, talk: { user: string, lines: DeskLine[] }[], genres: string[], ratings: string[], ai: string[], limits: { catch: number, tag: number, tags: number } }
  try {
    got = await api(`/works/${work.id}/submission`)
  }
  catch (e) {
    return desk.fail(e)
  }
  const { limits, talk } = got
  const draft = desk.sheetDraft?.work === work.id ? desk.sheetDraft.sheet : null
  const sheet = draft ?? got.sheet
  const out = h('p', { class: 'panel-note', textContent: note || (draft ? '這一份還沒存。按「存起來」才算數。' : '') })
  const lock = (on: boolean) => {
    for (const b of desk.overlay?.querySelectorAll<HTMLButtonElement>('.desk-actions button, .desk-sheet-say button') ?? [])
      b.disabled = on
  }
  const ask = async (current: Sheet | null, wish = '') => {
    out.className = 'panel-note'
    out.textContent = `${character.name}在寫投稿資料…大約要等一分鐘。`
    lock(true)
    try {
      const r = await api<{ sheet: Sheet }>(`/works/${work.id}/submission`, 'POST', { wish, sheet: current })
      // How far an AI wrote it is his own declaration: a new draft of hers leaves it as he set it.
      desk.sheetDraft = { work: work.id, sheet: { ...r.sheet, ai: current?.ai ?? '' } }
      await openSubmission(desk, `${character.name}寫了一份草稿，還沒存。每一欄都可以自己改，也可以在下面和她商量；按「存起來」才算數。`)
    }
    catch (e) {
      await openSubmission(desk, String((e as Error).message))
    }
  }
  if (!sheet) {
    desk.dialog('投稿資料', [
      h('p', { class: 'panel-note', textContent: `卡庫優姆的投稿頁除了正文，還要填日文書名、一句話的キャッチコピー、紹介文、類型、分級與標籤。${character.name}照全書摘要、故事核心與各場景先寫一份草稿，你看過、和她商量、改過以後再存。` }),
      out,
    ], [button(`請${character.name}寫一份草稿`, () => void ask(null), 'primary'), button('關閉', () => desk.closeDialog())], true)
    return
  }
  const title = h('input', { type: 'text', maxLength: 100, value: sheet.title })
  const line = h('input', { type: 'text', maxLength: limits.catch, value: sheet.catch })
  const intro = h('textarea', { rows: 9, maxLength: 2000, value: sheet.intro })
  const genre = h('select', {}, ...got.genres.map(g => h('option', { value: g, textContent: g, selected: g === sheet.genre })))
  const ratings = got.ratings.map(r => h('input', { type: 'checkbox', value: r, checked: sheet.ratings.includes(r) }))
  const tags = h('input', { type: 'text', maxLength: 200, value: sheet.tags.join('、') })
  const AI_NOTES: Record<string, string> = { AI本文利用: '本文一半以上是生成 AI 寫的', AI本文一部利用: '本文不到一半是生成 AI 寫的', AI補助利用: '只用在點子、資料、校正' }
  const ai = h('select', {}, h('option', { value: '', textContent: '不標', selected: !sheet.ai }),
    ...got.ai.map(a => h('option', { value: a, textContent: `${a}（${AI_NOTES[a] ?? ''}）`, selected: a === sheet.ai })))
  const zh = h('textarea', { rows: 6, maxLength: 3000, value: sheet.zh })
  const count = h('small', {})
  const tally = () => { count.textContent = `　${line.value.length}／${limits.catch} 字` }
  tally()
  const tagList = () => tags.value.split(/[、,，\n]/).map(t => t.trim()).filter(Boolean)
  const current = (): Sheet => ({
    title: title.value, catch: line.value, intro: intro.value, genre: genre.value,
    ratings: ratings.filter(r => r.checked).map(r => r.value), tags: tagList(), ai: ai.value, zh: zh.value,
  })
  /** What is in the fields differs from what is kept: it stays with the desk until he saves. */
  const touched = () => {
    tally()
    desk.sheetDraft = { work: work.id, sheet: current() }
    out.className = 'panel-note'
    out.textContent = '改過了，還沒存。'
  }
  const copy = (text: () => string) => {
    const b = button('複製', () => {
      void navigator.clipboard.writeText(text()).then(() => {
        b.textContent = '複製了'
        setTimeout(() => { b.textContent = '複製' }, 1500)
      }, () => { b.textContent = '複製不了' })
    }, 'copy')
    return b
  }
  const field = (label: string, box: HTMLElement, text?: () => string, extra?: HTMLElement) =>
    h('div', { class: 'desk-field desk-sheet-field' },
      h('div', { class: 'head' }, h('span', { textContent: label }), ...(extra ? [extra] : []), ...(text ? [copy(text)] : [])), box)
  const save = async () => {
    out.className = 'panel-note'
    try {
      await api(`/works/${work.id}/submission`, 'PUT', current())
      desk.sheetDraft = null
      out.textContent = '存起來了。按「匯出投稿資料」寫成文字檔；匯出日文稿時也會一起放一份。'
      return true
    }
    catch (e) {
      out.className = 'panel-note warn'
      out.textContent = String((e as Error).message)
      return false
    }
  }
  /** The sheet as a text file on its own: what is in the fields is saved first, since the file
   *  is written from what is kept. */
  const exportSheet = async () => {
    if (!await save())
      return
    try {
      const r = await api<{ file: string }>(`/works/${work.id}/submission/export`, 'POST')
      out.replaceChildren('存起來並匯出了，放在：', h('br'), h('span', { class: 'pre', textContent: r.file }))
    }
    catch (e) {
      out.className = 'panel-note warn'
      out.textContent = String((e as Error).message)
    }
  }

  // ---- talking it over: what she would put in a field is a card he takes or leaves -----------
  const NAMES: Record<string, string> = { title: '小説タイトル', catch: 'キャッチコピー', intro: '紹介文', genre: 'ジャンル', ratings: 'セルフレイティング', tags: 'タグ' }
  const shown = (value: string | string[]) => Array.isArray(value) ? value.join('、') || 'なし' : value
  const now = (name: string) => shown((current() as unknown as Record<string, string | string[]>)[name])
  const put = (name: string, value: string | string[]) => {
    if (name === 'title') title.value = value as string
    else if (name === 'catch') line.value = value as string
    else if (name === 'intro') intro.value = value as string
    else if (name === 'genre') genre.value = value as string
    else if (name === 'ratings') ratings.forEach((r) => { r.checked = (value as string[]).includes(r.value) })
    else if (name === 'tags') tags.value = (value as string[]).join('、')
    touched()
  }
  const log = h('div', { class: 'desk-open-talk' })
  const cards = h('div', { class: 'desk-fixes' })
  const status = h('p', { class: 'panel-note' })
  const input = h('textarea', { rows: 2, maxLength: 500, placeholder: '例如：一句話太長了，想強調是她先開口的。' })
  const send = button('說給她聽', () => void say(input.value.trim()), 'primary', 'Enter')
  attachMic(input, { blockedBy: send })
  const renderLog = () => {
    log.replaceChildren(...talk.flatMap(r => [
      ...(r.user ? [h('p', { class: 'you', textContent: r.user })] : []),
      ...(r.lines.length ? [h('p', { class: 'her', textContent: r.lines.map(l => l.zh).join('') })] : []),
    ]))
    log.hidden = !talk.length
    log.scrollTop = log.scrollHeight
  }
  // ---- how the tags stand on the site ---------------------------------------------------------
  const works = (row: TagUse) => row.works === null ? `${row.tag}（查不到）` : `${row.tag}（${row.works.toLocaleString()} 部）`
  const usageBox = h('div', { class: 'desk-tag-usage' })
  const lookUp = button('查卡庫優姆', () => void survey(), 'copy', '到卡庫優姆查每個標籤有幾部作品在用，以及同類的人氣作品另外掛了什麼')
  const survey = async () => {
    lookUp.disabled = true
    usageBox.replaceChildren(h('p', { class: 'panel-note', textContent: '到卡庫優姆查標籤…一個標籤一頁，要等幾秒。' }))
    try {
      const r = await api<{ tags: TagUse[], genre: TagUse | null }>(`/works/${work.id}/submission/tags`, 'POST', { tags: tagList(), genre: genre.value })
      const mine = new Set(tagList())
      const near = new Map<string, number>()
      for (const row of [...r.tags, ...(r.genre ? [r.genre] : [])]) {
        for (const [tag, n] of row.near)
          near.set(tag, (near.get(tag) ?? 0) + n)
      }
      const others = [...near].filter(([tag]) => !mine.has(tag) && tag !== genre.value).sort((a, b) => b[1] - a[1]).slice(0, 16)
      usageBox.replaceChildren(
        h('p', { class: 'panel-note', textContent: '卡庫優姆上有幾部作品掛這個標籤（不到 10 部的標成紅色，幾乎沒有人這樣標）：' }),
        h('p', { class: 'chips' }, ...r.tags.map(row => h('span', { class: (row.works ?? 0) >= 10 ? '' : 'none', textContent: works(row), title: row.problem ?? '' }))),
        ...(others.length
          ? [h('p', { class: 'panel-note', textContent: `掛這些標籤與「${genre.value}」的人氣作品另外常掛的（點一下加進標籤）：` }),
              h('p', { class: 'chips' }, ...others.map(([tag]) => button(tag, () => {
                if (tagList().includes(tag))
                  return
                tags.value = [...tagList(), tag].join('、')
                touched()
              })))]
          : []),
        h('p', { class: 'panel-note', textContent: `查過以後和${character.name}商量標籤，她會照這些數字換；她提的標籤也會附上作品數。` }))
    }
    catch (e) {
      usageBox.replaceChildren(h('p', { class: 'panel-note warn', textContent: String((e as Error).message) }))
    }
    finally {
      lookUp.disabled = false
    }
  }
  const renderCards = (sets: { field: string, value: string | string[], usage?: TagUse[] }[]) => {
    cards.replaceChildren(...sets.map((set) => {
      const before = h('p', { class: 'pre', textContent: now(set.field) })
      const card = h('section', { class: 'desk-fix' },
        h('strong', { textContent: NAMES[set.field] ?? set.field }),
        h('div', { class: 'desk-fix-pair' },
          h('div', {}, h('small', { textContent: '現在' }), before),
          h('div', { class: 'new' }, h('small', { textContent: '改成' }), h('p', { class: 'pre', textContent: shown(set.value) }),
            ...(set.usage ? [h('p', { class: 'chips desk-tag-usage' }, ...set.usage.map(row => h('span', { class: (row.works ?? 0) >= 10 ? '' : 'none', textContent: works(row) })))] : []))),
        h('div', { class: 'desk-lead' },
          button('採用', () => {
            put(set.field, set.value)
            card.remove()
            // The other proposals for this field now stand beside what was just taken.
            for (const other of cards.querySelectorAll<HTMLElement>(`[data-field="${set.field}"] .before`))
              other.textContent = now(set.field)
          }, 'primary', '放進下面那一欄；按「存起來」才存'),
          button('不用', () => card.remove())))
      card.dataset.field = set.field
      before.classList.add('before')
      return card
    }))
  }
  let busy = false
  const say = async (text: string) => {
    if (busy || !text)
      return
    busy = true
    lock(true)
    input.value = ''
    cards.replaceChildren()
    talk.push({ user: text, lines: [] })
    renderLog()
    status.textContent = `${character.name}在想…`
    try {
      const r = await api<{ lines: DeskLine[], live: boolean, problem?: string, sets?: { field: string, value: string | string[], usage?: TagUse[] }[] }>(
        `/works/${work.id}/submission/say`, 'POST', { text, sheet: current() })
      if (!r.live) {
        talk.pop()
        input.value = text
        status.textContent = `${character.name}這次沒接上：${r.problem ?? ''}。再說一次看看。`
        return
      }
      status.textContent = ''
      talk[talk.length - 1].lines = r.lines
      renderCards(r.sets ?? [])
      if (desk.overlay?.contains(log)) {
        desk.hooks.speak(r.lines, work.title)
        cards.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
      }
    }
    catch (e) {
      talk.pop()
      input.value = text
      status.textContent = String((e as Error).message)
    }
    finally {
      busy = false
      lock(false)
      renderLog()
    }
  }
  input.onkeydown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault()
      void say(input.value.trim())
    }
  }
  const tagField = field(`タグ（標籤，用「、」隔開，最多 ${limits.tags} 個、每個 ${limits.tag} 字以內）`, tags, () => [...tagList(), ...(ai.value ? [ai.value] : [])].join(' '), lookUp)
  tagField.append(usageBox)
  const fields = h('div', {},
    field('小説タイトル（日文書名）', title, () => title.value),
    field('種類・ジャンル（類型，在投稿頁點同一個）', genre),
    field('キャッチコピー（書名旁邊的一句話）', line, () => line.value, count),
    field('紹介文（簡介）', intro, () => intro.value),
    field('セルフレイティング（分級，正文裡有的才勾）', h('div', { class: 'checks' }, ...ratings.map(r => h('label', { class: 'check' }, r, ` ${r.value}`)))),
    tagField,
    field('AI 的使用（卡庫優姆請用了生成 AI 的作品自己標，算一個標籤；參加カクヨムコンテスト一定要標）', ai),
    field('中文對照（給自己看，不會貼到投稿頁）', zh))
  fields.oninput = touched
  fields.onchange = touched
  desk.dialog('投稿資料', [
    h('p', { class: 'panel-note', textContent: '照卡庫優姆投稿頁的欄位排的，一欄一欄複製過去貼上。字數限制是投稿頁的限制，超過存不了。' }),
    h('div', { class: 'desk-sheet-say' },
      h('p', { class: 'panel-note', textContent: `想改哪裡，和${character.name}商量：問她為什麼這樣寫，或說想怎麼改。她提的修改會列成小卡，按「採用」才放進下面那一欄。` }),
      log, h('div', { class: 'mic-row' }, input), send, status, cards),
    fields,
    out,
  ], [button('存起來', () => void save(), 'primary'),
    button('匯出投稿資料', () => void exportSheet(), '', '先存起來，再寫成「投稿資料.txt」放進這部作品的匯出資料夾；不用匯出日文稿'),
    button(`請${character.name}整份重寫`, () => void ask(current(), input.value.trim()), '', '整份換成新的草稿；說話欄裡有字的話當作這次的要求'),
    button('關閉', () => desk.closeDialog())], true)
  desk.overlay!.querySelector('.desk-dialog-body')!.setAttribute('data-keep-script', '')
  renderLog()
}

/** A scenario made ready for pixiv: what its posting form asks for, and the text in Japanese.
 *  She drafts the fields a player reads; how it may be used, the rating and whether an AI made
 *  it are his to declare. Only files come of it: nothing is posted. */
export async function openPixiv(desk: PublishDesk, note = '') {
  const work = desk.work
  if (!work)
    return
  let got: PixivView
  try {
    got = await api(`/works/${work.id}/pixiv`)
  }
  catch (e) {
    return desk.fail(e)
  }
  const { limits } = got
  const draft = desk.pixivDraft?.work === work.id ? desk.pixivDraft.sheet : null
  const sheet = draft ?? got.sheet
  const out = h('div', { class: 'panel-note', textContent: note || (draft ? '這一份還沒存。按「存起來」才算數。' : '') })
  const lock = (on: boolean) => {
    for (const b of desk.overlay?.querySelectorAll<HTMLButtonElement>('.desk-actions button') ?? [])
      b.disabled = on
  }
  const say = (text: string, warn = false) => {
    out.className = warn ? 'panel-note warn' : 'panel-note'
    out.textContent = text
  }
  /** Her draft fills the fields that are hers; what he declared stays as he set it. */
  const ask = async (current: PixivSheet | null, wish = '') => {
    say(`${character.name}在寫投稿資料…大約要等一分鐘。`)
    lock(true)
    try {
      const r = await api<{ sheet: Partial<PixivSheet> }>(`/works/${work.id}/pixiv`, 'POST', { wish, sheet: current })
      const base: PixivSheet = current ?? {
        title: '', intro: '', stage: '', style: '', time: '', skills: '', lost: '', edition: '6', tags: [], rating: got.ratings[0], ai: '',
        terms: got.terms.map(t => t.id), zh: '',
      }
      desk.pixivDraft = { work: work.id, sheet: { ...base, ...r.sheet, skills: base.skills || got.skills[base.edition].join('、') } }
      await openPixiv(desk, `${character.name}寫了一份草稿，還沒存。每一欄都可以自己改；按「存起來」才算數。`)
    }
    catch (e) {
      await openPixiv(desk, String((e as Error).message))
    }
  }
  if (!sheet) {
    desk.dialog('投稿到 pixiv', [
      h('p', { class: 'panel-note', textContent: `把這份劇本當成『クトゥルフ神話TRPG』的劇本投到 pixiv 小說：${character.name}先寫標題、給玩家看的あらすじ、舞台、形式、遊玩時間與標籤，你看過改過以後存起來；匯出時她把各節譯成日文，排成 pixiv 的本文。播放器只產生檔案，投稿由你自己貼。` }),
      out,
    ], [button(`請${character.name}寫一份草稿`, () => void ask(null), 'primary'), button('關閉', () => desk.closeDialog())], true)
    return
  }
  const text = (value: string, most: number) => h('input', { type: 'text', maxLength: most, value })
  const title = text(sheet.title, limits.title)
  const intro = h('textarea', { rows: 6, maxLength: limits.intro, value: sheet.intro })
  const stage = text(sheet.stage, 60)
  const style = text(sheet.style, 60)
  const time = text(sheet.time, 60)
  const skills = text(sheet.skills, 120)
  const lost = text(sheet.lost, 60)
  lost.placeholder = '例如：低／中／高，或不寫'
  const edition = h('select', {}, ...Object.entries(got.editions).map(([value, textContent]) => h('option', { value, textContent, selected: value === sheet.edition })))
  const tags = text(sheet.tags.join('、'), 400)
  const rating = h('select', {}, ...got.ratings.map(r => h('option', { value: r, textContent: r, selected: r === sheet.rating })))
  const ai = h('select', {},
    h('option', { value: '', textContent: '還沒選', selected: !sheet.ai }),
    h('option', { value: 'yes', textContent: 'はい（全部或大部分是 AI 生成的）', selected: sheet.ai === 'yes' }),
    h('option', { value: 'no', textContent: 'いいえ', selected: sheet.ai === 'no' }))
  const terms = got.terms.map(t => ({ id: t.id, box: h('input', { type: 'checkbox', checked: sheet.terms.includes(t.id) }), label: `${t.zh}：${t.ja}` }))
  const zh = h('textarea', { rows: 4, maxLength: 3000, value: sheet.zh })
  const tagList = () => tags.value.split(/[、,，\n]/).map(t => t.trim()).filter(Boolean)
  const current = (): PixivSheet => ({
    title: title.value, intro: intro.value, stage: stage.value, style: style.value, time: time.value, skills: skills.value, lost: lost.value,
    edition: edition.value, tags: tagList(), rating: rating.value, ai: ai.value, terms: terms.filter(t => t.box.checked).map(t => t.id), zh: zh.value,
  })
  const touched = () => {
    desk.pixivDraft = { work: work.id, sheet: current() }
    say('改過了，還沒存。')
  }
  // The skills go by the edition's names: while the field is as the scenario counted them, it follows the edition.
  edition.onchange = () => {
    const other = edition.value === '6' ? '7' : '6'
    if (!skills.value.trim() || skills.value === got.skills[other].join('、'))
      skills.value = got.skills[edition.value].join('、')
  }
  const field = (label: string, box: HTMLElement) =>
    h('div', { class: 'desk-field desk-sheet-field' }, h('div', { class: 'head' }, h('span', { textContent: label })), box)
  const save = async () => {
    try {
      await api(`/works/${work.id}/pixiv`, 'PUT', current())
      desk.pixivDraft = null
      say('存起來了。')
      return true
    }
    catch (e) {
      say(String((e as Error).message), true)
      return false
    }
  }
  /** Saved first, since the files are written from what is kept; then she puts into Japanese
   *  each part that has none of what it says now, a part at a time, and the files are written. */
  const run = async () => {
    if (!await save())
      return
    if (!ai.value)
      return say('「AI生成作品」還沒選。pixiv 的投稿頁這一欄是必填，選好再匯出。', true)
    if (!work.players)
      return say('還沒決定這份劇本給幾位探索者玩。先在上面選好人數。', true)
    lock(true)
    const failed: string[] = []
    try {
      const view = await api<PixivView>(`/works/${work.id}/pixiv`)
      const stale = view.parts.filter(p => !p.fresh)
      for (const [n, part] of stale.entries()) {
        say(`${character.name}在把「${part.title}」譯成日文…（${n + 1}／${stale.length}，${count(part.chars)} 字；長的一節要幾分鐘）`)
        try {
          await api(`/works/${work.id}/pixiv/parts/${part.id}`, 'POST', { edition: edition.value })
        }
        catch (e) {
          failed.push(`${part.title}（${String((e as Error).message)}）`)
        }
      }
      const r = await api<{ folder: string, files: string[], chars: number, caption: number, caption_most: number, missing: string[] }>(`/works/${work.id}/pixiv/export`, 'POST')
      out.className = 'panel-note'
      out.replaceChildren(
        h('p', { textContent: `匯出了本文（日文 ${count(r.chars)} 字）與投稿資料，放在：` }),
        asWritten(h('p', { class: 'pre', textContent: r.folder })),
        h('p', { textContent: '「本文.txt」整份貼進 pixiv 小說的本文欄，「投稿資料.txt」照欄位貼。各欄的字數上限以投稿頁的計數為準。' }),
        ...(r.caption > r.caption_most ? [h('p', { class: 'warn', textContent: `キャプション有 ${r.caption} 字，可能超過投稿頁的上限（約 ${r.caption_most} 字），貼不進去時把あらすじ縮短。` })] : []),
        ...(r.missing.length ? [h('p', { class: 'warn', textContent: `有 ${r.missing.length} 節這次沒有日文版，沒有放進本文：${r.missing.join('、')}。再匯出一次會重試。` })] : []),
        ...(failed.length ? [h('p', { class: 'warn', textContent: `沒譯好的原因：${failed.join('；')}` })] : []))
    }
    catch (e) {
      say(String((e as Error).message) + (failed.length ? `　沒譯好的：${failed.join('；')}` : ''), true)
    }
    finally {
      lock(false)
    }
  }
  const stale = got.parts.filter(p => !p.fresh).length
  const wish = h('input', { type: 'text', maxLength: 500, placeholder: '重寫時的要求（可以不填），例如：あらすじ再短一點' })
  const fields = h('div', { class: 'desk-sheet' },
    field('タイトル（標題）', title),
    field('あらすじ（放在キャプション最前面，只寫玩家可以知道的事）', intro),
    field('舞台', stage), field('形式（クローズド、シティ…）', style),
    field('プレイ時間（她估的，照你的經驗改）', time),
    field('推奨技能（照劇本裡判定最常用到的技能算的，可以改）', skills),
    field('ロスト率（你自己填；不填就不寫這一行）', lost),
    field('規則書的版本（技能名稱照這一版譯；換版本各節要重譯）', edition),
    field(`タグ（最多 ${limits.tags} 個，用「、」隔開）`, tags),
    field('年齢制限', rating),
    field('AI生成作品（必填。pixiv 的定義是製作過程的全部或大部分由 AI 生成；選「はい」會標上「AI生成」）', ai),
    h('div', { class: 'desk-field desk-sheet-field' },
      h('div', { class: 'head' }, h('span', { textContent: '使用條件（勾的才寫進キャプション，由你決定）' })),
      ...terms.map(t => h('label', { class: 'check' }, t.box, ` ${t.label}`))),
    field('中文對照（給自己看，不會貼到投稿頁）', zh))
  fields.oninput = touched
  fields.onchange = touched
  desk.dialog('投稿到 pixiv', [
    h('p', { class: 'panel-note', textContent: `照 pixiv 小說投稿頁與『クトゥルフ神話TRPG』劇本的慣例排的。推奨人數照下面的「探索者人數」寫，權利表記會自動附在キャプション與本文最後。${got.parts.length} 節裡有 ${stale} 節還沒有日文版，匯出時${character.name}會先譯。` }),
    desk.seatsRow(work, () => {}),
    fields,
    h('div', { class: 'desk-field' }, wish),
    out,
  ], [button('存起來', () => void save(), 'primary'),
    button('匯出到 pixiv', () => void run(), '', '先存起來，她把還沒有日文版的各節譯成日文，再寫出「本文.txt」與「投稿資料.txt」'),
    button(`請${character.name}整份重寫`, () => void ask(current(), wish.value.trim()), '', '標題、あらすじ、舞台、形式、遊玩時間與標籤換成新的草稿；其他欄照你選的'),
    button('關閉', () => desk.closeDialog())], true)
  desk.overlay!.querySelector('.desk-dialog-body')!.setAttribute('data-keep-script', '')
}
