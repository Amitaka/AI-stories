/**
 * 一起寫故事: bringing a manuscript in. The page that takes his files and cuts them into scenes.
 */
import { character } from './character'
import { api, asWritten, askIn, button, h } from './cowrite-ui'
import type { Upload, Work } from './cowrite-ui'
import type { Desk } from './cowrite'

/** What these dialogs are given of the desk: nothing of it but this is theirs to touch. */
export type ImportDesk = Pick<Desk, 'backToWorks' | 'build' | 'closeDialog' | 'dialog' | 'header' | 'openWork' | 'root' | 'scene' | 'work'>

// ---- bringing a manuscript in --------------------------------------------------------------
/** New work, or more files for the open one. */
export function renderImport(desk: ImportDesk, into?: Work) {
  const title = h('input', { type: 'text', maxLength: 80, placeholder: '書名', value: into?.title ?? '' })
  const ja = h('input', { type: 'checkbox', checked: into ? into.target.includes('ja') : true })
  const zhBox = h('input', { type: 'checkbox', checked: into ? into.target.includes('zh') : true })
  const picker = h('input', { type: 'file', multiple: true, accept: '.docx,.txt' })
  const files = h('div', { class: 'desk-files' })
  const status = h('p', { class: 'panel-note' })
  const picked: { file: File, kind: HTMLSelectElement, volume: HTMLSelectElement, volumeTitle: HTMLInputElement, upload?: Upload, checks: HTMLInputElement[], titles: HTMLInputElement[] }[] = []
  let workId = into?.id ?? ''

  const ensureWork = async () => {
    if (workId)
      return workId
    const target = [ja.checked && 'ja', zhBox.checked && 'zh'].filter(Boolean)
    const made = await api<Work>('/works', 'POST', { title: title.value.trim(), target })
    return (workId = made.id)
  }

  picker.onchange = async () => {
    if (!title.value.trim() && picker.files?.[0])
      title.value = picker.files[0].name.replace(/\.[^.]+$/, '')
    for (const file of picker.files ?? []) {
      const kind = h('select', {},
        h('option', { value: 'text', textContent: '正文（要一起改的稿子）' }),
        h('option', { value: 'reference', textContent: `設定資料（給${character.name}讀的筆記）` }),
        h('option', { value: '', textContent: '這份先不用' }))
      // Which volume the scenes go to. A file that replaces one on the desk stays where that one was.
      const again = !!into?.sources.some(s => s.name === file.name && s.kind === 'text')
      const volume = h('select', {},
        h('option', { value: 'new', textContent: '新的一卷' }),
        ...(into?.volumes.length
          ? into.volumes.map(v => asWritten(h('option', { value: v.id, textContent: `接在「${v.title}」後面` })))
          : [h('option', { value: '', textContent: '和上一份正文同一卷' })]))
      const volumeTitle = h('input', { type: 'text', maxLength: 40, placeholder: '卷名', value: file.name.replace(/\.[^.]+$/, '').slice(0, 40) })
      const where = h('div', { class: 'desk-where' }, '放在', volume, volumeTitle)
      const entry = { file, kind, volume, volumeTitle, checks: [] as HTMLInputElement[], titles: [] as HTMLInputElement[], upload: undefined as Upload | undefined }
      picked.push(entry)
      const heads = h('div', { class: 'desk-headings' })
      const box = h('section', { class: 'desk-file' }, asWritten(h('strong', { textContent: file.name })), kind, where, heads)
      files.append(box)
      const show = () => {
        heads.hidden = kind.value !== 'text'
        where.hidden = kind.value !== 'text' || again
        volumeTitle.hidden = volume.value !== 'new'
      }
      kind.onchange = volume.onchange = show
      show()
      heads.append(h('p', { class: 'panel-note', textContent: '讀取中…' }))
      try {
        const id = await ensureWork()
        const r = await fetch(`/api/cowrite/works/${id}/sources?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file })
        if (!r.ok)
          throw new Error((await r.json().catch(() => ({}))).detail ?? '這個檔案讀不了')
        const up: Upload = await r.json()
        entry.upload = up
        heads.replaceChildren(h('p', { class: 'panel-note', textContent: up.candidates.length
          ? `共 ${up.lines} 行。下面這些短行看起來像場景的標題，勾起來的會當成場景的開頭；不是標題的取消勾選，標題可以改。`
          : `共 ${up.lines} 行，沒有找到像標題的行，整份會是一個場景，之後可以在桌上切開。` }))
        for (const c of up.candidates) {
          const check = h('input', { type: 'checkbox', checked: true })
          check.dataset.line = String(c.line)
          const name = h('input', { type: 'text', value: c.text, maxLength: 60 })
          entry.checks.push(check)
          entry.titles.push(name)
          heads.append(h('label', { class: 'desk-heading' }, check, name))
        }
        if (/設定|大綱|筆記|要點/.test(file.name))
          kind.value = 'reference'
        show()
      }
      catch (e) {
        heads.replaceChildren(h('p', { class: 'panel-note warn', textContent: String((e as Error).message) }))
        kind.value = ''
      }
    }
    picker.value = ''
  }

  const go = button(into ? '加進來' : '放到桌上', async () => {
    go.disabled = true
    try {
      const id = await ensureWork()
      if (!into)
        await api(`/works/${id}`, 'PUT', { title: title.value.trim(), target: [ja.checked && 'ja', zhBox.checked && 'zh'].filter(Boolean) })
      let reference = false
      for (const p of picked) {
        if (!p.upload || !p.kind.value)
          continue
        status.textContent = `正在放《${p.file.name}》…`
        if (p.kind.value === 'reference') {
          reference = true
          await api(`/works/${id}/sources/import`, 'POST', { name: p.upload.name, kind: 'reference' })
        }
        else {
          const headings = p.checks.flatMap((c, i) => c.checked ? [{ line: Number(c.dataset.line), title: p.titles[i].value.trim() || p.upload!.candidates[i].text }] : [])
          // The same file brought again: its scenes on the desk are only replaced when he says so.
          const again = desk.work?.id === id && desk.work.sources.some(s => s.name === p.upload!.name && s.kind === 'text')
          if (again && !await askIn(status, `《${p.file.name}》之前已經放到桌上了。要用這一份取代嗎？桌上那幾個場景改過的段落、日文版本和版本紀錄都會換掉。`, '取代', '這一份不放'))
            continue
          status.textContent = `正在放《${p.file.name}》…`
          await api(`/works/${id}/sources/import`, 'POST', { name: p.upload.name, headings, replace: again,
            volume: p.volume.value, volume_title: p.volumeTitle.value.trim() })
        }
      }
      await desk.openWork(id)
      if (reference || !into)
        offerBuild(desk)
    }
    catch (e) {
      status.textContent = String((e as Error).message)
      go.disabled = false
    }
  }, 'primary')

  const form = h('div', { class: 'desk-import' })
  if (!into) {
    form.append(
      h('label', { class: 'desk-field' }, '書名', title),
      h('div', { class: 'desk-field' }, '寫好以後要拿來做什麼',
        h('label', { class: 'check' }, ja, ' 日文稿（投なろう／カクヨム；她唸的時候順便譯）'),
        h('label', { class: 'check' }, zhBox, ' 中文稿（中文小說或遊戲劇本）')))
  }
  form.append(
    h('label', { class: 'desk-field' }, '稿子的檔案（.docx 或 .txt，可以一次選好幾個）', picker),
    h('p', { class: 'panel-note', textContent: '檔案會複製一份進來，原本的檔案不會被動到。同一段劇情有好幾份稿時，只把定稿當成正文。' }),
    files, h('div', { class: 'desk-actions' }, go), status)
  desk.root.replaceChildren(
    desk.header(into ? `《${into.title}》加檔案` : '帶一份新稿子來', [], () => into ? void desk.openWork(into.id, desk.scene?.id) : void desk.backToWorks()),
    form)
}

export function offerBuild(desk: ImportDesk) {
  if (!desk.work)
    return
  const references = desk.work.sources.filter(s => s.kind === 'reference' && !s.built).length
  const unsummarised = desk.work.scenes.filter(s => !s.summary && s.paragraphs).length
  if (!references && !unsummarised)
    return
  const what = [references && `${references} 份設定資料`, unsummarised && `${unsummarised} 個場景`].filter(Boolean).join('和')
  desk.dialog('請她先讀一遍', [
    h('p', { textContent: `${character.name}還沒讀過這份稿子的${what}。讓她先讀一遍、把設定整理成設定集、為每個場景寫摘要，之後聊起來她才知道前後文。` }),
    h('p', { class: 'panel-note', textContent: '稿子長的話要幾分鐘到十幾分鐘，會用到她寫稿的接口。這段時間可以照常看稿和聊天。' }),
  ], [
    button('請她讀', () => {
      desk.closeDialog()
      void desk.build()
    }, 'primary'),
    button('之後再說', () => desk.closeDialog()),
  ])
}
