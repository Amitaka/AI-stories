/**
 * 一起寫故事: the writing desk. The listener's own manuscript on the left, the character beside
 * it. She reads paragraphs aloud in Japanese, talks about the scene, and offers a revision when
 * asked; nothing of hers changes the text until it is adopted.
 *
 * Desk here is the page itself: the list of works, the scenes, the talk and the design of the
 * story. Its dialogs are functions in the modules beside this one, each given only the part of
 * the desk it touches: cowrite-import (bringing a manuscript in), cowrite-bible (the bible, her
 * notes, the books referred to), cowrite-open (open questions, changing a wording) and
 * cowrite-publish (export, the posting form, pixiv). What they all share is in cowrite-ui.
 */
import { character, characters } from './character'
import { attachMic, cancelMic } from './mic'
import {
  ARC_HINT, FIRST_DELAY_MS, LEADS, LENGTHS, NOTE_FILE, SEATS, api, asWritten, button, chars, count, h, isNotes, kindWord, limits, noteName, noteVerb, noteWhere, seatsTables,
  seatsWord, sure, written,
} from './cowrite-ui'
import type {
  Beat, Design, DeskHooks, DeskLine, IdeaView, JaState, Job, Lead, Limits, Note, Paragraph, PixivSheet, Play, Reply, Scene, SceneCard, Sheet, Side,
  TalkRow, Version, Volume, Waiting, Work, WorkCard,
} from './cowrite-ui'
import { renderImport } from './cowrite-import'
import { openQuestions, openWording } from './cowrite-open'
import { openBible, openNotes, openRefs } from './cowrite-bible'
import { openExport, openSubmission } from './cowrite-publish'

export class Desk {
  readonly root: HTMLElement
  work?: Work
  scene?: Scene
  private talk: TalkRow[] = []
  /** Set while the talk is about the work as a whole, with no scene open: what is written down so far. */
  idea?: IdeaView
  /** The beats of the work's length, by name: what a scene can be marked as. */
  private beats: string[] = []
  /** Selected paragraph ids, always a run of neighbours in scene order. */
  private selected: string[] = []
  private anchor = ''
  private editing = ''
  /** The row of the design page he is writing himself: `<page>:<entry>`. */
  private rowEditing = ''
  /** How she leads the talk that designs a story: asking, taking down, or tossing in ideas. */
  private lead: Lead = LEADS.some(([key]) => key === localStorage.getItem('cowrite-lead')) ? localStorage.getItem('cowrite-lead') as Lead : 'toss'
  /** A version of hers waiting for his answer: of the paragraphs `ids`, or (a draft) new ones for the end of the scene. */
  private revision?: { ids: string[], texts: string[], draft?: boolean, pair?: Version[], missing?: string[] }
  /** What she finished while he was looking at another page, by `work:scene` (or `work:idea` for the
   *  design page): the draft or revision, the cards she proposed, the two views. It is laid out
   *  when he comes back there. */
  private readonly waiting = new Map<string, Waiting>()
  private notes: Note[] = []
  /** The two views he asked for and has not picked between yet, with the card that keeps the question open. */
  private sides?: { rows: Side[], open?: Note }
  private busy = ''
  /** Bumped whenever a reading is started or stopped, so a late chunk is not queued. */
  private reading = 0
  private speaking = ''
  /** Her reading of the manuscript is held where it was. */
  private held = false
  private showJa = localStorage.getItem('cowrite-ja') === '1'
  private firstTimer = 0
  private jobTimer = 0
  overlay?: HTMLElement
  /** Settles the question the open dialog is asking, when it is one of `input`. */
  private inputDone?: (values: null) => void
  private openButton?: HTMLButtonElement
  private jaToggle?: HTMLElement

  constructor(root: HTMLElement, readonly hooks: DeskHooks) {
    this.root = root
    setInterval(() => this.open && this.seatGuest(), 1000)
  }

  get open() {
    return !this.root.hidden
  }

  /** Sit down at the desk: back to the last work and scene, or the list when there is none. */
  async enter(work?: string) {
    this.root.hidden = false
    this.hooks.seated(true)
    try {
      const list = await api<{ works: WorkCard[], last: string, scenes: Record<string, string>, limits?: Limits }>('/works')
      Object.assign(limits, list.limits)
      if (work === 'new')
        return renderImport(this)
      if (work === 'idea') {
        this.renderWorks(list.works)
        return this.startIdea()
      }
      const last = list.works.find(w => w.id === (work ?? list.last))
      if (last)
        await this.openWork(last.id, list.scenes[last.id])
      else
        this.renderWorks(list.works)
    }
    catch (e) {
      this.fail(e)
      this.renderWorks([])
    }
  }

  leave() {
    this.stopReading()
    clearTimeout(this.firstTimer)
    clearTimeout(this.jobTimer)
    this.root.hidden = true
    this.root.replaceChildren()
    this.work = this.scene = this.idea = undefined
    this.hooks.seated(false)
  }

  /** Her voice reached this line: the paragraph being read is marked. */
  spoke(line: DeskLine) {
    const was = this.speaking
    this.speaking = line.paragraph ?? ''
    if (!this.speaking)
      this.held = false
    // The bar offers to hold or end the reading only while there is one.
    if (!was !== !this.speaking)
      this.renderBar()
    for (const el of this.root.querySelectorAll('.desk-p.speaking'))
      el.classList.remove('speaking')
    if (this.speaking) {
      const el = this.root.querySelector(`.desk-p[data-id="${this.speaking}"]`)
      el?.classList.add('speaking')
      el?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
    }
  }

  talkDone() {
    this.spoke({} as DeskLine)
  }

  /** The sheet for the posting form as it stands in its dialog while it differs from what is kept. */
  sheetDraft: { work: string, sheet: Sheet } | null = null
  /** The same for a scenario's sheet for pixiv. */
  pixivDraft: { work: string, sheet: PixivSheet } | null = null
  private sheetButton?: HTMLElement

  fail(e: unknown) {
    this.hooks.note(`（${String((e as Error).message ?? e)}）`)
  }

  // ---- the list of works ------------------------------------------------------------------
  private renderWorks(works: WorkCard[]) {
    this.work = this.scene = this.idea = undefined
    const list = h('div', { class: 'desk-works' })
    for (const w of works) {
      const card = h('button', { type: 'button', class: 'desk-work', onclick: () => void this.openWork(w.id) },
        asWritten(h('strong', { textContent: w.title })),
        h('span', { textContent: `${kindWord(w.kind)}${w.volumes > 1 ? `${w.volumes} 卷・` : ''}${w.scenes} 個場景・${w.paragraphs} 段${w.target.includes('ja') ? `・日文版本 ${w.translated} 段` : ''}` }),
        h('small', { textContent: `上次動它：${w.updated.slice(0, 16)}` }))
      list.append(h('div', { class: 'desk-work-row' }, card,
        button('刪除', () => this.deleteWork(w), 'delete', '把這部作品整個刪掉，會先問一次')))
    }
    if (!works.length)
      list.append(h('p', { class: 'panel-note', textContent: `還沒有稿子。把你寫的小說、劇本或設定筆記帶過來，${character.name}陪你一段一段看；什麼都還沒寫也可以，從一個點子開始，她陪你想。` }))
    this.root.replaceChildren(
      this.header('寫故事', [
        button('帶一份新稿子來', () => renderImport(this), 'primary'),
        button('從一個點子開始', () => this.startIdea(), '', `還沒有稿子也可以：${character.name}陪你把故事想出來`),
      ]),
      list)
  }

  /** Delete a whole work from the list, once he has confirmed it; there is no way back. */
  private deleteWork(w: WorkCard) {
    const size = `${w.volumes > 1 ? `${w.volumes} 卷、` : ''}${w.scenes} 個場景、${w.paragraphs} 段`
    this.dialog(`刪除《${w.title}》？`, [
      h('p', { class: 'panel-note', textContent: `這部作品的稿子（${size}）、匯入的原始檔複本、設定集、參考卡和匯出的成品，連同每位人物聊這部作品的對話、筆記與語音，都會一起刪掉，刪了就找不回來。` }),
      h('p', { class: 'panel-note', textContent: '你自己電腦上原本的稿子檔案不會動；她們已經講成說書版的書留在書架上。' }),
    ], [
      button('確定刪除', async () => {
        try {
          const left = await api<{ works: WorkCard[] }>(`/works/${w.id}`, 'DELETE')
          this.closeDialog()
          this.renderWorks(left.works)
        }
        catch (e) {
          this.fail(e)
        }
      }, 'danger'),
      button('取消', () => this.closeDialog()),
    ])
  }

  /** A work with nothing in it yet, to be thought up with her. */
  private startIdea() {
    const title = h('input', { type: 'text', maxLength: 80, placeholder: '還沒想好可以先空著' })
    const ja = h('input', { type: 'checkbox', checked: false })
    const zhBox = h('input', { type: 'checkbox', checked: true })
    const status = h('span', { class: 'panel-note' })
    const length = h('select', {}, h('option', { value: '', textContent: '還沒決定' }),
      ...LENGTHS.map(([value, textContent]) => h('option', { value, textContent })))
    // A tabletop scenario is written in Chinese for the keeper and has no length to choose.
    const kind = h('select', {}, h('option', { value: '', textContent: '故事（小說）' }),
      h('option', { value: 'scenario', textContent: '跑團劇本（寫好以後放上跑團桌）' }),
      h('option', { value: 'game', textContent: '遊戲劇本（用玩法說故事的遊戲）' }))
    const forStory = [
      h('div', { class: 'desk-field' }, '寫好以後要拿來做什麼',
        h('label', { class: 'check' }, zhBox, ' 中文稿'),
        h('label', { class: 'check' }, ja, ' 日文稿（投なろう／カクヨム；她唸的時候順便譯）')),
      h('label', { class: 'desk-field' }, '打算寫多長（決定大綱上有哪幾拍，之後可以改）', length),
    ]
    const forScenario = h('p', { class: 'panel-note', hidden: true, textContent:
      `給幾位探索者玩不用現在決定，寫的時候再定，也可以寫成不限人數。劇本的每一節（導入、真相、登場人物、場景、線索鏈、結局、主持提醒）會先開好，是空的。先在故事設計跟${character.name}把真相、人物與線索想出來，再一節一節寫或請她起草；寫好以後從「匯出」放上跑團桌。一起寫過這份劇本的人物都知道真相，上桌時只能當主持人；你自己下場玩也會知道後面的事，比較適合在旁邊聽她們跑。` })
    const forGame = h('p', { class: 'panel-note', hidden: true, textContent:
      `寫的是這樣的遊戲：玩家在一個不大的箱庭裡和對手對峙，到四周找東西變強，再回去對峙，故事就在這個循環裡說出來。對峙靠數值與規則分勝負，實際怎麼玩由你決定。劇本的每一節（玩法核心、登場人物、箱庭、物品與能力、進度鏈、插入場景、台詞、結局）會先開好，是空的。先在故事設計跟${character.name}把一輪對峙怎麼玩想清楚，再想每件物品透露什麼、過了哪一關開哪裡；各節可以自己寫或請她起草。這裡寫的是故事和規則的書面版本，好不好玩要在遊戲引擎裡做出來才試得出來：寫好從「匯出」拿給引擎讀的資料，在引擎裡試出要改的再回來跟她說。` })
    kind.onchange = () => {
      for (const el of forStory)
        el.hidden = !!kind.value
      forScenario.hidden = kind.value !== 'scenario'
      forGame.hidden = kind.value !== 'game'
    }
    this.dialog('從一個點子開始', [
      h('p', { textContent: `不用先寫好什麼。${character.name}會一次問你一件事，陪你把想寫的故事想清楚；談定的事她會提議記進設定集，你按「記下」才算數。想得差不多了，再開第一場動筆。` }),
      h('label', { class: 'desk-field' }, '書名', title),
      h('label', { class: 'desk-field' }, '要寫的是', kind),
      ...forStory, forScenario, forGame,
    ], [
      button('開始想', async () => {
        try {
          const target = [ja.checked && 'ja', zhBox.checked && 'zh'].filter(Boolean)
          const made = await api<Work>('/works', 'POST', kind.value
            ? { title: title.value.trim() || '還沒取名的劇本', kind: kind.value }
            : { title: title.value.trim() || '還沒取名的故事', target, length: length.value })
          this.closeDialog()
          await this.openWork(made.id)
        }
        catch (e) {
          status.textContent = String((e as Error).message)
        }
      }, 'primary'),
      status,
    ])
    title.focus()
  }

  header(title: string, tools: HTMLElement[], back?: () => void, rename?: () => void) {
    const head = h('header', { class: 'desk-head' })
    if (back)
      head.append(h('button', { type: 'button', class: 'back', textContent: '‹', title: '回上一層', onclick: back }))
    // Only a work's own title is his; the other headings are the page's wording.
    const name = h('h2', {}, rename ? written(title) : title)
    if (rename) {
      name.classList.add('rename')
      name.title = `${title}（點一下改書名）`
      name.onclick = rename
    }
    head.append(name, h('div', { class: 'desk-tools' }, ...tools,
      button('離開創作桌', () => this.leave(), '', '回到房間，稿子會留在這裡')))
    return head
  }

  /** The work's title, changed from the desk's header or the idea page. */
  private async renameWork() {
    const work = this.work
    if (!work)
      return
    const name = (await this.input('改書名', [{ label: '書名', value: work.title, max: 80 }], '改好了'))?.[0]
    if (!name || name === work.title)
      return
    try {
      await api(`/works/${work.id}`, 'PUT', { title: name })
      work.title = name
      const head = this.root.querySelector<HTMLElement>('.desk-head h2')
      if (head) {
        head.replaceChildren(written(name))
        head.title = `${name}（點一下改書名）`
      }
      if (this.idea)
        this.renderPage()
    }
    catch (e) {
      this.fail(e)
    }
  }

  async backToWorks() {
    this.stopReading()
    clearTimeout(this.firstTimer)
    try {
      this.renderWorks((await api<{ works: WorkCard[] }>('/works')).works)
    }
    catch (e) {
      this.fail(e)
    }
  }

  async build() {
    if (!this.work)
      return
    try {
      this.work.job = await api<Job>(`/works/${this.work.id}/bible/build`, 'POST', {})
      this.watchJob()
    }
    catch (e) {
      this.fail(e)
    }
  }

  watchJob() {
    clearTimeout(this.jobTimer)
    this.renderJob()
    if (this.work?.job?.state !== 'running')
      return
    const id = this.work.id
    this.jobTimer = window.setTimeout(async () => {
      if (this.work?.id !== id)
        return
      try {
        const fresh = await api<Work>(`/works/${id}`)
        if (this.work?.id !== id)
          return
        const wasRunning = this.work.job?.state === 'running'
        this.work = fresh
        this.renderScenes()
        this.renderOpenCount()
        if (wasRunning && fresh.job?.state !== 'running' && this.scene)
          void this.openScene(this.scene.id, true)
      }
      catch { /* asked again on the next round */ }
      this.watchJob()
    }, 4000)
  }

  private renderJob() {
    const el = this.root.querySelector<HTMLElement>('.desk-job')
    const job = this.work?.job
    if (!el)
      return
    el.replaceChildren()
    el.hidden = !job || job.state === 'idle'
    if (!job || job.state === 'idle')
      return
    const problems = job.problems?.length ? `（有 ${job.problems.length} 步沒做成，可以再請她讀一次）` : ''
    const refs = job.kind === 'refs' || job.kind === 'style'
    const style = job.kind === 'style'
    if (job.state === 'running') {
      el.append(h('span', { class: 'dots' }, h('i'), h('i'), h('i')),
        h('span', { textContent: `${character.name}${refs ? '在翻參考書' : '在讀稿'}：${job.step ?? ''}${job.total ? `（${job.done}／${job.total}）` : ''}` }),
        button('停下來', async () => {
          this.work!.job = await api<Job>(`/works/${this.work!.id}/bible/build`, 'DELETE').catch(() => job)
          this.watchJob()
        }))
    }
    else {
      el.append(h('span', { textContent: job.state === 'done' ? (style ? `${character.name}把寫法卡整理好了，在「參考資料」裡等你看過。` : refs ? `${character.name}把參考卡整理好了，在「參考資料」裡。` : `${character.name}讀完了，設定集與摘要整理好了。${problems}`)
        : job.state === 'stopped' ? (style ? '停下來了，寫法卡還沒寫出來。' : '讀到一半停下來了，已經整理的部分留著。')
          : style ? `寫法卡沒有整理出來，可以再請她整理一次：${job.step ?? ''}`
            : refs ? `參考卡沒有整理完，已經做好的留著，可以再請她接著整理：${job.step ?? ''}` : `讀稿沒有完成：${job.step ?? ''}` }),
      button('知道了', () => {
        el.hidden = true
      }))
      el.title = (job.problems ?? []).join('\n')
    }
  }

  // ---- the desk ---------------------------------------------------------------------------
  async openWork(id: string, sceneId?: string) {
    try {
      this.work = await api<Work>(`/works/${id}`)
      this.beats = (await api<Design>(`/works/${id}/design`)).beats.map(b => b.title)
    }
    catch (e) {
      this.fail(e)
      return void this.backToWorks()
    }
    this.scene = undefined
    this.renderDesk()
    this.watchJob()
    // A scenario whose parts are all still blank is thought up first: it opens on the design page.
    const blank = isNotes(this.work) && !sceneId && this.work.scenes.every(s => !s.paragraphs)
    const first = blank ? undefined : this.work.scenes.find(s => s.id === sceneId) ?? this.work.scenes[0]
    if (first)
      await this.openScene(first.id)
    else
      await this.openIdea()
  }

  // ---- thinking the work up -------------------------------------------------------------------
  /** The talk about the work as a whole: where a story with nothing written yet begins. */
  private async openIdea() {
    const work = this.work
    if (!work)
      return
    clearTimeout(this.firstTimer)
    this.leaveCards('idea')
    this.stopReading()
    this.selected = []
    this.editing = ''
    this.rowEditing = ''
    this.revision = undefined
    this.notes = []
    this.sides = undefined
    try {
      this.idea = await api<IdeaView>(`/works/${work.id}/idea`)
    }
    catch (e) {
      return this.fail(e)
    }
    this.scene = undefined
    this.talk = this.idea.talk
    // What she proposed here while he was in a scene is waiting for him: it is laid out now.
    const kept = this.waiting.get(`${work.id}:idea`)
    this.waiting.delete(`${work.id}:idea`)
    this.notes = kept?.notes ?? []
    this.sides = kept?.sides
    this.sayHint()
    this.renderScenes()
    this.renderPage()
    this.renderTalk()
    if (!this.talk.length) {
      // She opens the talk herself, once he has settled here.
      this.firstTimer = window.setTimeout(() => {
        if (this.work?.id === work.id && this.idea && !this.busy && !this.talk.length)
          void this.askIdea('')
      }, FIRST_DELAY_MS)
    }
  }

  private sayHint() {
    const input = this.root.querySelector<HTMLTextAreaElement>('.desk-say textarea')
    if (input) {
      cancelMic(input)
      input.placeholder = this.idea ? LEADS.find(([key]) => key === this.lead)![3] : `跟${character.name}聊這一場，或說想怎麼改…`
    }
  }

  async refreshIdea() {
    const work = this.work
    if (!work || !this.idea)
      return
    try {
      const fresh = await api<IdeaView>(`/works/${work.id}/idea`)
      if (this.work?.id === work.id && this.idea) {
        this.idea = { ...fresh, talk: this.talk }
        this.beats = fresh.design.beats.map(b => b.title)
        this.renderPage()
      }
    }
    catch { /* the page keeps what it showed */ }
  }

  /** How many investigators the scenario is for: his to settle while it is written, here or as it goes to the table. */
  seatsRow(work: Work, after: () => void) {
    const now = work.players ? `${work.players.min}-${work.players.max}` : ''
    const select = h('select', {}, ...SEATS.map(([value, textContent]) => h('option', { value, textContent })))
    if (!SEATS.some(([value]) => value === now))
      select.append(h('option', { value: now, textContent: seatsWord(work.players) }))
    select.value = now
    const about = h('span', { class: 'panel-note', textContent: seatsTables(work.players) })
    select.onchange = async () => {
      const [min, max] = select.value.split('-').map(Number)
      try {
        await api(`/works/${work.id}`, 'PUT', { players: select.value ? { min, max } : {} })
        work.players = select.value ? { min, max } : undefined
        about.textContent = seatsTables(work.players)
        after()
      }
      catch (e) {
        select.value = now
        about.textContent = String((e as Error).message)
      }
    }
    const row = h('label', { class: 'desk-lead' }, h('span', { class: 'panel-note', textContent: '探索者人數' }), select, about)
    return row
  }

  private renderIdea(page: HTMLElement) {
    const work = this.work!
    const idea = this.idea!
    const kids: HTMLElement[] = [
      h('h3', { title: '點一下改書名', onclick: () => void this.renameWork() }, written(`《${work.title}》`)),
      h('p', { class: 'desk-summary', textContent: work.kind === 'game'
        ? `這是一份遊戲劇本。先在這裡跟${character.name}把它想出來：一輪對峙怎麼玩、真相是什麼、對手是誰、每個階段規則變了什麼又開了哪裡。談定的她會提議記進設定集，你按「記下」才算數；左邊每一節是劇本實際的文字，可以自己寫或請她起草。數值、物品、階段與台詞各有固定的寫法，請她起草就會照著寫；匯出時這些行會轉成給遊戲引擎讀的資料。`
        : work.kind === 'scenario'
        ? `這是一份跑團劇本。先在這裡跟${character.name}把它想出來：真相是什麼、會遇到什麼危險、有哪些人、探索者會經過哪些地方。談定的她會提議記進設定集，你按「記下」才算數；左邊每一節是劇本實際的文字，可以自己寫或請她起草。寫好以後從「匯出」放上跑團桌。`
        : work.scenes.length
        ? `這裡設計的是整部作品：一句話的概念、主要角色，和一條從頭排到尾的大綱。接下來怎麼走、哪裡還沒想好，談定的事${character.name}會提議記進設定集。`
        : `還沒有正文。先在這裡跟${character.name}把故事想出來：一句話的概念、主要角色，和一條從頭排到尾的大綱。想到哪就說到哪，談定的她會提議記進設定集，你按「記下」才算數。下面每一列點一下可以自己直接寫，右邊的「聊」是跟她談那一項；空著不影響寫。` }),
    ]
    if (work.kind === 'scenario')
      kids.push(this.seatsRow(work, () => this.renderPage()))
    const way = LEADS.find(([key]) => key === this.lead)!
    kids.push(h('div', { class: 'desk-lead' },
      h('span', { class: 'panel-note', textContent: `${character.name}怎麼陪你想` }),
      ...LEADS.map(([key, label, about]) => button(label, () => {
        this.lead = key
        localStorage.setItem('cowrite-lead', key)
        this.sayHint()
        this.renderPage()
      }, key === this.lead ? 'primary' : '', about))),
      h('p', { class: 'panel-note desk-lead-about', textContent: way[2] }))
    const labels: [string, string][] = [['characters', '角色'], ['world', '世界觀'], ['timeline', '年表']]
    const noted = labels.flatMap(([key, label]) => idea.pages[key]?.length ? [[label, idea.pages[key].join('、')]] : [])
    const design = idea.design
    const outlined = design.line.some(r => r.kind === 'entry')
    const started = outlined || design.core.some(r => r.body) || Object.keys(design.kept).length > 0 || design.arcs.some(a => Object.keys(a.have).length > 0)
    kids.push(h('div', { class: 'desk-actions' },
      button(isNotes(work) ? '＋新的一節' : work.scenes.length ? '＋新的一場' : '開第一場，開始寫', () => this.newScene(), noted.length || idea.outline.trim() ? 'primary' : ''),
      button('看設定集', () => void openBible(this)),
      // Always there, shown while something waits: the count changes as he keeps and settles them.
      Object.assign(button(`待確認（${work.open ?? 0}）`, () => void openQuestions(this), 'desk-open-count',
        `記下來還沒決定的事：一條一條和${character.name}聊，說定了她會提出設定集要怎麼改`), { hidden: !work.open }),
      work.kind === 'game'
        ? button('請她檢查劇本', () => void this.askIdea('', true), '',
            `${character.name}把劇本各節和設定集對一遍，找出照這樣做出來會玩不下去的地方：過關要的東西是不是拿得到、每個階段有沒有新東西可找、每件物品是不是都說了一塊故事、結局的條件做不做得到。數值夠不夠過關、好不好玩她不判斷，那要在遊戲裡試。每一條你按「記下」才會進待確認，劇本她不會動`)
        : work.kind === 'scenario'
        ? button('請她檢查劇本', () => void this.askIdea('', true), '',
            `${character.name}把劇本各節和設定集對一遍，找出照這樣上桌會出問題的地方：線索是不是拿得到、有沒有平安離開的路、判定用的技能對不對。每一條你按「記下」才會進待確認，劇本她不會動`)
        : button('請她檢查結構', () => void this.askIdea('', true), '',
            started ? `${character.name}把故事核心、主要角色和大綱對一遍，找出對不上的地方；每一條你按「記下」才會進待確認，設計本身她不會動`
              : '故事核心、主要角色和大綱都還是空的，先定下幾項再檢查'),
      ...(work.kind === 'scenario' ? [button('檢討跑過的團', () => void this.openPlays(), '',
        `這份劇本放上跑團桌、跑到結局以後，${character.name}讀那一團的紀錄對照劇本，說桌上實際出了什麼事、劇本哪裡該改。只講紀錄裡發生過的事；每一團各檢討一次，新跑的團可以再檢討`)] : []),
      button('聽她們各說各的', () => void this.startBoth(), '',
        `把同一件事拿來問${character.name}和坐在房間裡的客人：兩人先各自表態（互相看不到），再回應對方，最後由你選。要先邀請一位客人過來，再坐到桌前`)),
      ...this.designRows(design))
    // An outline with no `##` entries (an imported page of prose) has nothing for the line above to show.
    const loose = outlined ? '' : idea.outline.trim()
    if (loose || noted.length) {
      kids.push(h('h4', { textContent: '設定集還記著' }))
      for (const [label, names] of noted)
        kids.push(h('p', { class: 'panel-note' }, `${label}：`, written(names)))
      if (loose)
        kids.push(h('p', { class: 'panel-note', textContent: '大綱（還沒分成一條一條；到設定集用「## 名稱」分開，上面就會排出來）' }), asWritten(h('p', { class: 'desk-outline', textContent: loose })))
    }
    page.replaceChildren(...kids)
    this.renderBar()
  }

  /** The skeleton of the story: what is settled of its heart, the arcs and the beats, and what
   *  is still open. A row that is clicked is put to her as the next thing to think about. It
   *  heads the page, in the order it is thought out: the heart, the arcs, then the length and
   *  its beat sheet. */
  private designRows(design: Design): HTMLElement[] {
    const work = this.work!
    const raise = (text: string) => {
      const input = this.root.querySelector<HTMLTextAreaElement>('.desk-say textarea')
      if (input) {
        input.value = text
        input.focus()
      }
    }
    // A row is his to write: a click opens it in place. The button beside it puts it to her instead.
    const open = (key: string) => () => {
      this.rowEditing = key
      this.renderPage()
      this.root.querySelector<HTMLElement>('.desk-row-editor input, .desk-row-editor textarea')?.focus()
    }
    // What a row holds is his: the names he gave (an outline entry, a character) and what he wrote
    // in it. The names of the heart's fields and of the beats, and the hints, are the page's.
    const row = (key: string, name: string, where: string, body: string | (Node | string)[], hint: string, ask: string, extra?: HTMLElement, side: HTMLElement[] = []) => {
      const his = key.startsWith('outline:') || key.startsWith('characters:')
      const said = typeof body !== 'string' ? h('span', { class: 'body' }, ...body)
        : body ? asWritten(h('span', { class: 'body', textContent: body })) : h('span', { class: 'body', textContent: hint })
      const main = h('button', { type: 'button', class: `desk-design-row${body.length ? ' set' : ''}${key.startsWith('slot:') ? ' slot' : ''}`, title: '點一下自己寫', onclick: open(key) },
        his ? asWritten(h('span', { class: 'name', textContent: name })) : h('span', { class: 'name', textContent: name }),
        h('span', { class: 'where', textContent: where }), said)
      if (extra)
        main.append(extra)
      const el = h('div', { class: 'desk-design-item' }, main, ...side,
        h('button', { type: 'button', class: 'ask', textContent: '聊', title: `跟${character.name}談這一項：把話頭放進輸入欄，你送出才算`, onclick: () => raise(ask) }))
      return el
    }
    // Taking a row out from beside it: the first press asks on the button itself, the second does it;
    // moving away from the button takes the question back.
    const drop = (file: 'outline' | 'characters', title: string, what: string, keeps: string) => {
      const rest = () => {
        delete el.dataset.sure
        el.textContent = '✕'
        el.title = `拿掉${what}；${keeps}`
      }
      const el = h('button', { type: 'button', class: 'ask move drop', onmouseleave: () => rest(), onblur: () => rest(), onclick: async () => {
        if (el.dataset.sure === undefined) {
          el.dataset.sure = ''
          el.textContent = '拿掉？'
          el.title = '再按一次就拿掉，沒有復原；移開就不拿'
          return
        }
        try {
          await api(`/works/${work.id}/design/row`, 'PUT', { file, title, text: '' })
          await this.refreshIdea()
        }
        catch (e) {
          this.fail(e)
        }
      } })
      rest()
      return el
    }
    const scenario = isNotes(work), game = work.kind === 'game'
    const kids: HTMLElement[] = [
      h('h4', { textContent: scenario ? '劇本的核心' : '故事核心' }),
      ...design.core.map(c => this.rowEditing === `core:${c.title}`
        ? this.rowEditor(c.title, c.body, c.hint)
        : row(`core:${c.title}`, c.title, '', c.body, c.hint, c.body ? `我想改「${c.title}」：` : `我們來想「${c.title}」。`)),
    ]
    const kept = Object.keys(design.kept)
    if (kept.length)
      kids.push(h('p', { class: 'panel-note', textContent: `以前記的${kept.map(k => `「${k}」`).join('')}還在設定集的「故事核心」那一頁，${character.name}照樣看得到。` }))
    // A main character is one line: what he is after, and the lie he starts from with the truth he ends at.
    const fields = design.arc_fields
    const end = (text?: string) => text ? written(text) : '（還沒定）'
    const ends = (have: Record<string, string>) => (scenario
      ? fields.flatMap(f => have[f] ? [[`${f}：`, written(have[f])]] : [])
      : [
          have.想要 ? ['想要：', written(have.想要)] : [],
          have.謊言 || have.真相 ? ['謊言：', end(have.謊言), ' → 真相：', end(have.真相)] : [],
        ].filter(line => line.length)).flatMap((line, n) => n ? ['\n', ...line] : line)
    kids.push(h('h4', { textContent: scenario ? '登場人物' : '主要角色' }))
    if (!design.arcs.length) {
      kids.push(h('p', { class: 'panel-note', textContent: game
        ? `設定集還沒有人物。跟${character.name}聊到對手、記下以後，這裡就會出現；也可以自己加。`
        : scenario
        ? `設定集還沒有人物。跟${character.name}聊到探索者會遇到的人、記下以後，這裡就會出現；也可以自己加。`
        : `設定集還沒有角色。跟${character.name}聊到主角、記下以後，這裡就會出現；也可以自己加。` }))
    }
    else {
      kids.push(h('p', { class: 'panel-note', textContent: game
        ? '對手和箱庭裡其他的人，一人一行：想要什麼、隱瞞什麼、隨著階段怎麼轉變。對手一位就能撐起整個遊戲。'
        : scenario
        ? '探索者會遇到的人，一人一行：知道什麼、隱瞞什麼、對探索者的態度。兩到四位就夠。'
        : '主角和擋在他前面的那個人，各一行就夠：想要什麼、一開始相信的謊言、最後看見的真相。配角不用寫。' }))
      const rest: HTMLElement[] = []
      for (const a of design.arcs) {
        const key = `characters:${a.name}`
        const missing = fields.filter(f => !a.have[f])
        if (this.rowEditing === key)
          kids.push(this.arcEditor(a, fields, design.arcs.map(x => x.name)))
        else if (missing.length < fields.length)
          kids.push(row(key, a.name, '', ends(a.have), '', missing.length ? `我們來想${a.name}的${missing.join('、')}。` : game ? `我想改${a.name}想要的、隱瞞的：` : scenario ? `我想改${a.name}知道的、隱瞞的：` : `我想改${a.name}想要的、相信的：`, undefined,
            [drop('characters', a.name, '這位角色', '整個條目從設定集的角色頁拿掉，正文和其他條目裡提到他的地方不會動')]))
        else
          rest.push(button(a.name, open(key), '', `寫${a.name}的${fields.join('、')}`))
      }
      if (rest.length)
        kids.push(h('div', { class: 'desk-design-more' }, h('span', { class: 'panel-note', textContent: '還沒寫的' }), ...rest))
    }
    kids.push(this.rowEditing === 'characters:+'
      ? this.arcEditor({ name: '', have: {}, body: '' }, fields, design.arcs.map(a => a.name))
      : h('div', { class: 'desk-actions' }, button(scenario ? '＋加一位人物' : '＋加一位角色', open('characters:+'), '', '在設定集的角色頁加一位')))
    const pick = (to: Design['length']) => async () => {
      try {
        await api(`/works/${work.id}`, 'PUT', { length: to })
        await this.refreshIdea()
      }
      catch (e) {
        this.fail(e)
      }
    }
    // One line of time: the outline in order. A beat is a mark on an entry, and a beat no entry
    // carries yet holds its place open where it would fall.
    const meter = design.meter
    kids.push(h('h4', { textContent: '大綱' }))
    if (scenario) {
      kids.push(h('p', { class: 'panel-note', textContent: game
        ? '遊戲的進度，一個階段一條，照順序排：這個階段規則變了什麼、開了哪裡、故事走到哪。劇本沒有篇幅與節拍。'
        : '探索者大致會經過的地點與事件，一條一件，照會經過的順序排。劇本沒有篇幅與節拍。' }))
    }
    else if (!design.length) {
      kids.push(h('p', { class: 'panel-note', textContent: '故事從頭到尾會發生的事，一條一件，照順序排。選了打算寫多長，這裡會標出開頭、轉折、低谷、高潮大約該落在哪裡；不選也能寫。' }),
        h('div', { class: 'desk-actions' }, ...LENGTHS.map(([value, label]) => button(label, pick(value)))))
    }
    else {
      const other = LENGTHS.find(([value]) => value !== design.length)!
      kids.push(h('p', { class: 'panel-note', textContent: `故事從頭到尾會發生的事，一條一件，照順序排。${design.target}；虛線的是這個篇幅通常會有、大綱還沒有的轉折，位置是大約的。` }),
        h('div', { class: 'desk-actions' }, button(`改成${other[1].split('（')[0]}`, pick(other[0]), '',
          '換成另一種篇幅的節拍。大綱的內容不會動；標成舊節拍的那幾條，標記會留在內文裡。')))
    }
    if (design.length && meter.zh) {
      const share = Math.min(100, Math.round(meter.ja * 100 / meter.goal))
      const bar = h('div', { class: `desk-meter${meter.over ? ' over' : ''}`, title: `寫到目標的 ${share}%` }, h('i', {}))
      ;(bar.firstElementChild as HTMLElement).style.width = `${share}%`
      kids.push(bar, h('p', { class: `panel-note${meter.over ? ' desk-warn' : ''}`, textContent:
        `目前寫了日文約 ${count(meter.ja)} 字／${count(meter.goal)} 字（中文 ${count(meter.zh)} 字）。`
        + (meter.measured ? `還沒譯的段落照這部作品譯好的部分換算（中文 1 字約日文 ${meter.ratio} 字）。` : '日文版本還不夠多，還沒譯的段落先用估的。')
        + (meter.over ? '已經比短篇的 2 萬字上下長了不少，可以考慮收尾，或改成長篇。' : '') }))
    }
    const beats = new Map(design.beats.map(b => [b.title, b]))
    const actual = (b?: Beat) => b?.actual === undefined
      ? undefined
      : h('span', { class: `actual${b.drift ? ' off' : ''}` }, `稿子裡：${b.actual}%，「`, written(b.scene_title ?? ''),
          `」開頭（日文約 ${count(b.actual_ja ?? 0)} 字處）${b.drift === 'late' ? '・比預定的晚' : b.drift === 'early' ? '・比預定的早' : ''}`)
    const move = (title: string, step: number) => h('button', { type: 'button', class: 'ask move', textContent: step < 0 ? '↑' : '↓',
      title: step < 0 ? '往前移一條' : '往後移一條', onclick: async () => {
        try {
          await api(`/works/${work.id}/design/row`, 'PUT', { file: 'outline', title, text: '', move: step })
          await this.refreshIdea()
        }
        catch (e) {
          this.fail(e)
        }
      } })
    const insert = (title: string) => h('button', { type: 'button', class: 'ask move', textContent: '＋',
      title: `在「${title}」下面插一條`, onclick: open(`outline:+:${title}`) })
    for (const r of design.line) {
      const b = beats.get(r.beat)
      if (r.kind === 'entry') {
        const key = `outline:${r.title}`
        kids.push(this.rowEditing === key
          ? this.lineEditor(design, r.title, r.body, r.beat, false)
          : row(key, r.title, b ? `${b.title === r.title ? '' : `${b.title}・`}約 ${b.at}%` : '', r.body, '（只有標記，還沒寫內容）', `我想改大綱的「${r.title}」：`, actual(b),
              [insert(r.title), move(r.title, -1), move(r.title, 1),
                drop('outline', r.title, '這一條', '正文、場景標的節拍和其他條目都不會動')]))
        // A new one opened from this entry's「＋」is written right under it, where it will stand.
        if (this.rowEditing === `outline:+:${r.title}`)
          kids.push(this.lineEditor(design, '', '', '', true, r.title))
      }
      else if (b) {
        // What the old beat sheet said of this beat stands in until the outline has it: its plot line starts the entry.
        const old = r.old ?? ''
        const key = `slot:${r.title}`
        kids.push(this.rowEditing === key
          ? this.lineEditor(design, r.title, old.match(/^情節[：:][ \t]*(.*)$/m)?.[1] ?? old, r.title, true)
          : row(key, r.title, `約 ${b.at}%`, '', old ? `以前的節拍表記的：${old}` : `還沒有。通常：${b.plot}`,
              `我們來想「${r.title}」這一拍。`, actual(b)))
      }
    }
    kids.push(this.rowEditing === 'outline:+'
      ? this.lineEditor(design, '', '', '', true)
      : h('div', { class: 'desk-actions' }, button('＋加一條', open('outline:+'), '', '在大綱最後加一條；標了節拍的會排到那一拍該在的位置')))
    if (design.length)
      kids.push(h('p', { class: 'panel-note', textContent: '在場景標題下面把那一場標成某一拍，這裡就會顯示它在稿子裡實際落在哪。' }))
    return kids
  }

  /** A row of the design opened in place, for him to write without a word to her: what it asks
   *  for, the fields, and what is done with them. Ctrl+Enter saves, Esc leaves it as it was. */
  private editorBox(name: string, guide: string | HTMLElement, fields: HTMLElement[], save: () => Promise<unknown>, note: string, more: HTMLElement[] = []) {
    const close = () => {
      this.rowEditing = ''
      this.renderPage()
    }
    const done = async () => {
      try {
        await save()
        this.rowEditing = ''
        await this.refreshIdea()
      }
      catch (e) {
        this.fail(e)
      }
    }
    const box = h('div', { class: 'desk-editor desk-row-editor', onkeydown: (e: KeyboardEvent) => {
      if (e.key === 'Escape')
        close()
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey))
        void done()
    } },
    h('span', { class: 'name', textContent: name }),
    typeof guide === 'string' ? h('p', { class: 'panel-note', textContent: guide }) : guide,
    ...fields,
    h('div', { class: 'desk-actions' },
      button('存起來', () => void done(), 'primary', 'Ctrl+Enter'),
      button('不改了', close, '', 'Esc'),
      ...more,
      h('span', { class: 'panel-note', textContent: note })))
    return box
  }

  private rowArea(text: string) {
    // The box is as tall as what is in it, while he writes as well as when it opens.
    const area = h('textarea', { value: text, maxLength: 2000, rows: 3 })
    const fit = () => {
      area.style.height = 'auto'
      area.style.height = `${area.scrollHeight + 2}px`
    }
    area.addEventListener('input', fit)
    requestAnimationFrame(fit)
    return area
  }

  /** An entry of the story's heart. */
  private rowEditor(name: string, text: string, guide: string) {
    const area = this.rowArea(text)
    return this.editorBox(name, guide, [area],
      () => api(`/works/${this.work!.id}/design/row`, 'PUT', { file: 'core', title: name, text: area.value }),
      `直接寫進設定集，不經過${character.name}；清空再存就是還沒定。`)
  }

  /** A character's entry: his name, the two ends of his arc (a line each, written into the entry
   *  as lines of their own) and whatever else the entry says. One with no name yet is new. */
  private arcEditor(arc: Design['arcs'][number], fields: string[], names: string[]) {
    const fresh = !arc.name
    const inputs = fields.map(f => h('input', { type: 'text', value: arc.have[f] ?? '', maxLength: 200, placeholder: ARC_HINT[f] ?? '' }))
    const line = new RegExp(`^[\\s\\-・*]*(${fields.join('|')})[ \\t]*[：:]`)
    const name = h('input', { type: 'text', value: arc.name, maxLength: 60, placeholder: '角色的名字' })
    const rest = this.rowArea(arc.body.split('\n').filter(l => !line.test(l)).join('\n').trim())
    rest.placeholder = '其他關於這位角色的事：身分、外表、個性、過去…'
    const put = (body: object) => api(`/works/${this.work!.id}/design/row`, 'PUT', { file: 'characters', ...body })
    // Taking a character out asks once more on the button itself.
    const drop = button('拿掉這位角色', async () => {
      if (drop.dataset.sure === undefined) {
        drop.dataset.sure = ''
        drop.textContent = '再按一次就拿掉'
        return
      }
      try {
        await put({ title: arc.name, text: '' })
        this.rowEditing = ''
        await this.refreshIdea()
      }
      catch (e) {
        this.fail(e)
      }
    }, '', '把這位角色的條目從設定集拿掉；正文和其他條目裡提到他的地方不會動')
    return this.editorBox(fresh ? '新的角色' : arc.name,
      this.work?.kind === 'game'
        ? `${fields.join('、')}是寫這個人的台詞與反應時要知道的事，空著就是還沒定。`
        : isNotes(this.work)
        ? `${fields.join('、')}是主持人帶這個人時要知道的事，空著就是還沒定。名字附上日文讀法（片假名或平假名）。`
        : fresh
          ? '想要、謊言、真相是主要角色才需要寫的，空著就是還沒定；配角只寫下面那一格就好。'
          : '想要、謊言、真相是主要角色才需要寫的，空著就是還沒定。改了名稱，存檔後會列出正文和設定集其他地方還寫著舊名字的每一處，讓你一次換掉。',
      [h('label', { class: 'desk-field' }, '名稱', name), ...fields.map((f, n) => h('label', { class: 'desk-field' }, f, inputs[n])), rest],
      async () => {
        const to = name.value.trim()
        if (!to)
          throw new Error('角色要有名稱。')
        if (to !== arc.name && names.includes(to))
          throw new Error(`設定集已經有「${to}」這位角色，換一個名稱。`)
        const text = [rest.value.trim(), ...fields.flatMap((f, n) => inputs[n].value.trim() ? [`${f}：${inputs[n].value.trim()}`] : [])].filter(Boolean).join('\n')
        if (!text)
          throw new Error(fresh ? '至少寫一欄再存。' : '內容都清空了。要拿掉這位角色，按「拿掉這位角色」。')
        await put({ title: fresh ? to : arc.name, text, ...(fresh || to === arc.name ? {} : { rename: to }) })
        // The name is written in other places too: they are listed for him, and change when he says so.
        if (!fresh && to !== arc.name)
          openWording(this, arc.name, to)
      },
      `直接寫進設定集的角色頁，不經過${character.name}。`, fresh ? [] : [drop])
  }

  /** An entry of the outline: its name, what happens, and (once a length is chosen) the beat it
   *  is. A `fresh` one goes right behind the entry `after` when it is opened from that entry. */
  private lineEditor(design: Design, title: string, text: string, beat: string, fresh: boolean, after = '') {
    const name = h('input', { type: 'text', value: title, maxLength: 60, placeholder: '這一條的名稱，例如「開頭」「第三章 山屋」' })
    const area = this.rowArea(text)
    area.placeholder = '這裡發生什麼事'
    const guide = h('p', { class: 'panel-note' })
    const pick = h('select', { onchange: () => about() },
      h('option', { value: '', textContent: '不是哪一拍' }),
      ...design.beats.map(b => h('option', { value: b.title, textContent: `${b.title}（約 ${b.at}%）` })))
    pick.value = beat
    const about = () => {
      const b = design.beats.find(x => x.title === pick.value)
      guide.textContent = b ? `「${b.title}」大約在${b.where}。通常——情節：${b.plot}。主角：${b.arc}。` : '一條寫一件事。'
    }
    about()
    // Taking an entry out asks once more on the button itself, as taking a character out does.
    const drop = button('拿掉這一條', async () => {
      if (drop.dataset.sure === undefined) {
        drop.dataset.sure = ''
        drop.textContent = '再按一次就拿掉'
        return
      }
      try {
        await api(`/works/${this.work!.id}/design/row`, 'PUT', { file: 'outline', title, text: '' })
        this.rowEditing = ''
        await this.refreshIdea()
      }
      catch (e) {
        this.fail(e)
      }
    }, '', '把這一條從大綱拿掉；正文、場景標的節拍和其他條目都不會動')
    const fields: HTMLElement[] = [h('label', { class: 'desk-field' }, '名稱', name)]
    if (design.length)
      fields.push(h('label', { class: 'desk-field' }, '節拍', pick))
    fields.push(area)
    return this.editorBox(fresh ? (beat || (after ? `插在「${after}」下面` : '新的一條')) : title, guide, fields, () => {
      const to = name.value.trim()
      if (!fresh && !area.value.trim())
        throw new Error('內容都清空了。要拿掉這一條，按「拿掉這一條」。')
      if ((fresh || to !== title) && design.line.some(r => r.kind === 'entry' && r.title === to))
        throw new Error(`大綱已經有「${to}」這一條，換一個名稱。`)
      return api(`/works/${this.work!.id}/design/row`, 'PUT',
        { file: 'outline', title: fresh ? to : title, text: area.value, ...(design.length ? { beat: pick.value } : {}),
          ...(fresh ? {} : { rename: to }), ...(after ? { after } : {}) })
    }, `直接寫進設定集的大綱，不經過${character.name}。`, fresh ? [] : [drop])
  }

  /** An empty scene at the end of the manuscript, to be written here. */
  private newScene() {
    const work = this.work
    if (!work)
      return
    void (async () => {
      const title = (await this.input(isNotes(work) ? '新的一節' : '新的一場',
        [{ label: isNotes(work) ? '這一節的標題（會成為劇本裡的小標題）' : '場景的標題', value: isNotes(work) ? '' : `第 ${work.scenes.length + 1} 場` }],
        isNotes(work) ? '開這一節' : '開這一場',
        '加在稿子的最後，裡面是空的；開好以後按「寫第一段」開始寫。'))?.[0]
      if (!title)
        return
      try {
        const made = await api<{ scene: string }>(`/works/${work.id}/scenes`, 'POST', { title })
        this.work = await api<Work>(`/works/${work.id}`)
        this.renderDeskHead()
        await this.openScene(made.scene)
      }
      catch (e) {
        this.fail(e)
      }
    })()
  }

  private renderDeskHead() {
    this.renderScenes()
    this.renderJob()
    this.renderOpenCount()
  }

  /** One reply of hers about the whole work: to what he said, to open the talk (no text), or
   *  (`check`) going through the design for what does not fit together. */
  private async askIdea(text: string, check = false) {
    const work = this.work
    if (!work || !this.idea || this.busy)
      return
    clearTimeout(this.firstTimer)
    this.hooks.quiet()
    if (check)
      text = isNotes(work) ? '（請她檢查劇本）' : '（請她檢查結構）'
    const asked: TalkRow = { kind: check ? 'check' : 'idea', user: text, ids: [], lines: [] }
    if (text) {
      this.talk.push(asked)
      this.renderTalk()
    }
    this.setBusy(check ? isNotes(work) ? `${character.name}在把劇本從頭對一遍…` : `${character.name}在把骨架從頭對一遍…` : text ? `${character.name}在想怎麼回你…` : `${character.name}在想怎麼開口…`)
    try {
      const r = await api<Reply>(`/works/${work.id}/idea/say`, 'POST', check ? { task: 'check' } : { text, lead: this.lead })
      if (this.work?.id !== work.id || !this.idea) {
        // He has turned to a scene: her words are in the kept talk, and the cards she proposed wait for him here.
        if (r.live)
          this.keepWaiting(work.id, 'idea', { notes: r.notes })
        else if (!r.live && text)
          this.hooks.note(`（${character.name}這次沒接上：${r.problem ?? ''}。回到故事設計再說一次。）`)
        return
      }
      if (!r.live) {
        if (text) {
          this.dropRow(asked)
          this.hooks.note(`（${character.name}這次沒接上：${r.problem ?? ''}。再說一次看看。）`)
        }
        return
      }
      // He may have left this page and come back while she thought: the talk is then a fresh list.
      this.dropRow(asked)
      this.talk.push({ ...asked, lines: r.lines })
      this.notes = r.notes ?? []
      this.hooks.speak(r.lines, work.title)
    }
    catch (e) {
      if (text) {
        this.dropRow(asked)
        this.fail(e)
      }
    }
    finally {
      this.setBusy('')
      if (this.work?.id === work.id && this.idea)
        this.renderTalk()
    }
  }

  /** The games played from the scenario that reached their ending: he picks one for her to look back on. */
  private async openPlays() {
    const work = this.work
    if (!work || this.busy)
      return
    let plays: Play[]
    try {
      plays = (await api<{ plays: Play[] }>(`/works/${work.id}/plays`)).plays
    }
    catch (e) {
      return this.fail(e)
    }
    const rows = plays.map(p => h('div', { class: 'desk-play' },
      h('strong', { textContent: `${p.created.slice(0, 10)}　${p.table}・${p.host}主持` }),
      h('span', { textContent: p.seats.map(s => `${s.name}（${s.occupation}，${s.by}）${s.fate ? `：${s.fate}` : ''}`).join('；') + (p.seats.some(s => s.fate) ? '' : `　結局：${p.outcome}`) }),
      ...(p.changed ? [h('span', { class: 'panel-note', textContent: '這一團之後劇本改過。已經改掉的事她不會再提。' })] : []),
      p.reviewed
        ? button(`看${p.reviewed.by}的檢討（${p.reviewed.at.slice(0, 10)}）`, () => void this.reviewPlay(p))
        : button(`請${character.name}檢討這一團`, () => void this.reviewPlay(p), 'primary')))
    this.dialog('檢討跑過的團', [
      h('p', { class: 'panel-note', textContent: plays.length
        ? `${character.name}讀一團的完整紀錄（每一則、每一次擲骰、主持人的筆記）對照現在的劇本，只講桌上真的發生過、紀錄裡指得出來的事；跑得順就說沒問題。每一團各檢討一次：再點同一團是看上次的內容，之後新跑的團會出現在這裡、可以另外檢討。提出的事你按「記下」才進待確認。`
        : '這份劇本還沒有跑到結局的一團。放上跑團桌以後，用 AI 自動跑團、三人跑團或 AI 三人跑團跑完一團，再回來這裡。' }),
      ...rows], [])
  }

  private async reviewPlay(play: Play) {
    const work = this.work
    if (!work || !this.idea || this.busy)
      return
    this.closeDialog()
    clearTimeout(this.firstTimer)
    this.hooks.quiet()
    const asked: TalkRow = { kind: 'check', user: `（${play.reviewed ? '看' : '請她檢討'}${play.created.slice(0, 10)}的${play.table}${play.reviewed ? '的檢討' : ''}）`, ids: [], lines: [] }
    this.talk.push(asked)
    this.renderTalk()
    this.setBusy(play.reviewed ? '在找上次的檢討…' : `${character.name}在讀那一團的紀錄…`)
    try {
      const r = await api<Reply & { again?: boolean }>(`/works/${work.id}/plays/review`, 'POST', { key: play.key })
      if (this.work?.id !== work.id || !this.idea) {
        if (r.live)
          this.keepWaiting(work.id, 'idea', { notes: r.notes })
        return
      }
      this.dropRow(asked)
      if (!r.live)
        return this.hooks.note(`（${character.name}這次沒接上：${r.problem ?? ''}。再按一次看看。）`)
      this.talk.push({ ...asked, lines: r.lines })
      this.notes = r.notes ?? []
      // What she said of a game is said once: shown again, it is only read.
      if (!r.again)
        this.hooks.speak(r.lines, work.title)
    }
    catch (e) {
      this.dropRow(asked)
      this.fail(e)
    }
    finally {
      this.setBusy('')
      if (this.work?.id === work.id && this.idea)
        this.renderTalk()
    }
  }

  /** Put one question about the work to her and to the guest in the room. */
  private async startBoth() {
    const guest = this.hooks.guest()
    if (!guest)
      return this.hooks.note('（房間裡要有客人，才能聽她們各說各的。先離開創作桌，邀請一位過來再回來。）')
    if (this.busy)
      return
    const input = this.root.querySelector<HTMLTextAreaElement>('.desk-say textarea')
    const text = (await this.input('聽她們各說各的', [{ label: '要問她們的事', value: input?.value.trim() ?? '', max: 500, long: true }], '問她們',
      `${character.name}和${guest.name}先各自表態，互相看不到對方怎麼答；再各自回應對方一次。她們不會替你決定，最後選哪一邊由你按。大約要等平常的兩倍。`))?.[0]?.trim()
    if (!text)
      return
    if (input)
      input.value = ''
    void this.askBoth(text, guest.name)
  }

  private async askBoth(text: string, guest: string) {
    const work = this.work
    if (!work || !this.idea || this.busy)
      return
    clearTimeout(this.firstTimer)
    this.hooks.quiet()
    this.notes = []
    this.sides = undefined
    const asked: TalkRow = { kind: 'debate', user: text, ids: [], lines: [] }
    this.talk.push(asked)
    this.renderTalk()
    this.setBusy(`${character.name}和${guest}各自在想…`)
    try {
      const r = await api<Reply>(`/works/${work.id}/idea/both`, 'POST', { text })
      if (this.work?.id !== work.id || !this.idea) {
        // He has turned to a scene: the two views wait for him here, to be picked between when he is back.
        if (r.live)
          this.keepWaiting(work.id, 'idea', { sides: { rows: r.sides ?? [], open: r.open } })
        else
          this.hooks.note(`（這次沒接上：${r.problem ?? ''}。回到故事設計再問一次。）`)
        return
      }
      if (!r.live) {
        this.dropRow(asked)
        this.hooks.note(`（這次沒接上：${r.problem ?? ''}。再問一次看看。）`)
        return
      }
      this.dropRow(asked)
      this.talk.push({ ...asked, lines: r.lines })
      this.sides = { rows: r.sides ?? [], open: r.open }
      this.hooks.speak(r.lines, work.title)
    }
    catch (e) {
      this.dropRow(asked)
      this.fail(e)
    }
    finally {
      this.setBusy('')
      if (this.work?.id === work.id && this.idea)
        this.renderTalk()
    }
  }

  /** The two views side by side, for him to pick between: nothing is written down until he does. */
  private sidesCard(sides: { rows: Side[], open?: Note }) {
    const done = () => {
      this.sides = undefined
      this.renderTalk()
    }
    // Two cards are answers to the same thing when they write the same entry, or mark the same beat.
    const beat = (note: Note) => /^節拍[:：]\s*(.+)$/m.exec(note.body)?.[1].trim()
    const same = (a: Note, b: Note) => a.file === b.file && (a.title === b.title || (!!beat(a) && beat(a) === beat(b)))
    // A card taken leaves its side. Going with one side also drops the other side's answers to the
    // same things; what she wrote about something else stays, to be taken or left.
    const take = async (notes: Note[], side?: Side, settles = false) => {
      try {
        for (const note of notes) {
          await api(`/works/${this.work!.id}/notes/${note.id}`, 'POST', {})
          if (side)
            side.notes = side.notes.filter(n => n !== note)
        }
        if (settles) {
          for (const other of sides.rows) {
            if (other !== side)
              other.notes = other.notes.filter(n => !notes.some(taken => same(taken, n)))
          }
        }
      }
      catch (e) {
        this.fail(e)
      }
      if (!side || !sides.rows.some(s => s.notes.length))
        this.sides = undefined
      this.renderTalk()
      void this.refreshIdea()
    }
    const what = (note: Note) => `${noteVerb(note)}・${NOTE_FILE[note.file] ?? note.file}・${noteName(note)}`
    const card = h('div', { class: 'desk-note desk-sides' },
      h('small', { textContent: '兩邊的看法・由你決定' }),
      h('div', { class: 'desk-sides-pair' }, ...sides.rows.map(side => h('div', {},
        h('small', { class: 'who', textContent: side.name + (side.conceded ? '（後來被說服了）' : '') }),
        h('p', { textContent: side.stand }),
        ...(side.rebut ? [h('small', { textContent: '聽了對方以後' }), h('p', { textContent: side.rebut })] : []),
        ...(side.notes.length
          ? [...side.notes.flatMap(note => [
              h('small', { textContent: `照她的會${what(note)}` }),
              h('p', { class: 'pre' }, ...(note.drop ? ['（整條刪掉）'] : [
                ...(note.body ? [written(note.body)] : []),
                ...(noteWhere(note) ? [`${note.body ? '\n' : ''}（${noteWhere(note)}）`] : [])])),
              ...(side.notes.length > 1
                ? [button(note.before !== undefined ? '只改這一條' : '只記這一條', () => void take([note], side), '',
                    note.before !== undefined ? '用這段內容取代設定集的這一條；改掉以後舊的內容不會留著' : '把這段記進設定集')]
                : [])]),
              button(side.notes.length > 1 ? `照${side.name}的（${side.notes.length} 條都寫入）` : `照${side.name}的`, () => void take([...side.notes], side, true), 'primary',
                (side.notes.some(n => n.before !== undefined) ? '把上面的內容寫進設定集；改寫的條目舊內容不會留著' : '把上面的內容記進設定集')
                + (sides.rows.some(s => s !== side && s.notes.some(n => side.notes.some(mine => same(mine, n)))) ? '。另一邊寫同一條的就不寫了' : ''))]
          : [h('small', { textContent: '這一邊沒有要寫進設定集的內容' })])))),
      h('div', { class: 'desk-actions' },
        ...(sides.open ? [button('先記進待確認', () => void take([sides.open!]), '', '把這個問題和兩邊的看法記進待確認，之後再決定')] : []),
        button('好了', done, '', '收起這張卡；沒按的都不寫入，設定集不動')))
    return card
  }

  private renderDesk() {
    const work = this.work!
    const jaToggle = h('label', { class: 'check desk-ja-toggle' },
      h('input', { type: 'checkbox', checked: this.showJa, onchange: (e) => {
        this.showJa = (e.target as HTMLInputElement).checked
        localStorage.setItem('cowrite-ja', this.showJa ? '1' : '0')
        this.renderPage()
      } }), ' 顯示日文')
    this.jaToggle = jaToggle
    this.root.replaceChildren(
      this.header(work.title, [
        jaToggle,
        this.openButton = button('設定集', () => void openBible(this), '', '角色、世界觀、年表、大綱與名字表；前後不一致、還沒決定的「待確認」也從這裡進去'),
        button('她的筆記', () => void openNotes(this), 'memory-entry', `${character.name}自己對這部作品記下的事，可以看、可以改`),
        button('參考資料', () => void openRefs(this), '', '把書架上聽過的書掛上來：她看得到書的簡介和你的心得，也可以請她整理成參考卡'),
        button('加檔案', () => renderImport(this, work)),
        button('統一用詞', () => openWording(this), '', '把正文和設定集裡的一種寫法整批換成另一種'),
        button('匯出', () => openExport(this)),
        this.sheetButton = button('投稿資料', () => void openSubmission(this), '', '投稿頁除了正文要填的幾欄：日文書名、一句話、簡介、類型、分級、標籤；可以和她商量怎麼寫'),
      ], () => void this.backToWorks(), () => void this.renameWork()),
      h('div', { class: 'desk-job', hidden: true }),
      h('div', { class: 'desk-body' },
        h('nav', { class: 'desk-scenes' }),
        h('div', { class: 'desk-main' },
          h('div', { class: 'desk-page' }),
          h('div', { class: 'desk-bar' }),
          h('div', { class: 'desk-talk' }),
          this.sayForm())))
    this.offerJa()
    this.renderScenes()
    this.renderJob()
    this.renderOpenCount()
  }

  renderOpenCount() {
    if (this.openButton && this.work) {
      this.openButton.textContent = this.work.open ? `設定集（待確認 ${this.work.open}）` : '設定集'
      this.openButton.classList.toggle('primary', !!this.work.open)
    }
    // The design page has a button of its own for them.
    const mine = this.root.querySelector<HTMLButtonElement>('.desk-open-count')
    if (mine && this.work) {
      mine.textContent = `待確認（${this.work.open ?? 0}）`
      mine.hidden = !this.work.open
    }
  }

  private renderScenes() {
    const nav = this.root.querySelector<HTMLElement>('.desk-scenes')
    if (!nav || !this.work)
      return
    const work = this.work
    const ja = work.target.includes('ja')
    const size = (rows: SceneCard[]) => {
      const paragraphs = rows.reduce((n, s) => n + s.paragraphs, 0)
      return `${this.lengthOf(rows)}・${paragraphs} 段${ja && paragraphs ? `，其中 ${rows.reduce((n, s) => n + s.translated, 0)} 段有日文版本` : ''}`
    }
    // Each scene's bar is its length against the longest scene's: the manuscript's rhythm at a glance.
    const longest = Math.max(1, ...work.scenes.map(s => s.zh))
    const row = (s: SceneCard, n: number) => {
      const bar = h('i', { class: 'len' })
      bar.style.width = `${s.zh * 100 / longest}%`
      const ready = this.waiting.has(`${work.id}:${s.id}`)
      return h('button', { type: 'button', class: `desk-scene${s.id === this.scene?.id ? ' on' : ''}${ready ? ' ready' : ''}`,
        title: `${ready ? '她寫好的東西在這一場等你看\n' : ''}${s.summary || s.title}\n${size([s])}`,
        onclick: () => void this.openScene(s.id) },
      h('span', { class: 'n', textContent: String(n + 1) }), asWritten(h('span', { class: 't', textContent: s.title })), h('small', { textContent: count(s.zh) }), bar)
    }
    if (work.volumes.length < 2) {
      nav.replaceChildren(...work.scenes.map(row))
    }
    else {
      // One heading per volume; its scenes are numbered from 1 and can be folded away.
      const open = this.openVolumes()
      const kids: HTMLElement[] = []
      let start = 0
      work.volumes.forEach((v, index) => {
        const scenes = work.scenes.slice(start, start + v.scenes)
        start += v.scenes
        const shown = open.has(v.id)
        const fold = h('button', { type: 'button', class: 'fold', ariaExpanded: String(shown), title: `${shown ? '收起這一卷' : '展開這一卷'}\n${size(scenes)}`,
          onclick: () => {
            open[shown ? 'delete' : 'add'](v.id)
            this.saveOpenVolumes(open)
            this.renderScenes()
          } },
        h('span', { class: 'a', textContent: shown ? '▾' : '▸' }), asWritten(h('span', { class: 't', textContent: v.title })),
        h('small', { textContent: `${v.scenes} 場・${count(scenes.reduce((n, s) => n + s.zh, 0))} 字` }))
        kids.push(h('div', { class: `desk-volume${scenes.some(s => s.id === this.scene?.id) ? ' on' : ''}` }, fold,
          h('button', { type: 'button', class: 'more', textContent: '⋯', title: '改卷名、併入上一卷', onclick: () => this.openVolume(v, index) })))
        if (shown)
          kids.push(...scenes.map(row))
      })
      nav.replaceChildren(...kids)
    }
    nav.prepend(h('button', { type: 'button', class: `desk-scene idea${this.idea ? ' on' : ''}${this.waiting.has(`${work.id}:idea`) ? ' ready' : ''}`, title: '不看哪一場，跟她設計整部作品：角色、世界觀、大綱，還有接下來怎麼走',
      onclick: () => void this.openIdea() }, h('span', { class: 'n', textContent: '✎' }), h('span', { class: 't', textContent: '故事設計' })))
    if (!work.scenes.length)
      nav.append(h('p', { class: 'panel-note', textContent: '還沒有正文。按「加檔案」帶稿子來，或開一場直接在這裡寫。' }))
    nav.append(h('button', { type: 'button', class: 'desk-scene add', title: isNotes(work) ? '在劇本最後加一節，標題會成為劇本裡的小標題' : '在最後加一個空白的場景，直接在這裡寫',
      onclick: () => this.newScene() }, h('span', { class: 'n', textContent: '＋' }), h('span', { class: 't', textContent: isNotes(work) ? '新的一節' : '新的一場' })))
    if (work.scenes.length) {
      // A scenario is one text for the keeper: it is not cut into volumes.
      if (!isNotes(work))
        nav.append(h('button', { type: 'button', class: 'desk-scene add volume', title: '開新的一卷，裡面先放一個空白的場景；其他卷會收起來',
        onclick: () => this.newVolume() }, h('span', { class: 'n', textContent: '＋' }), h('span', { class: 't', textContent: '新的一卷' })))
      const whole = this.measure(work.scenes)
      nav.append(h('div', { class: 'desk-total', title: `${work.scenes.length} 場。空白與換行不算，標點算。${ja ? this.ratioNote() : ''}` },
        h('strong', { textContent: `全篇 ${count(whole.zh)} 字` }),
        ...(ja ? [h('small', { textContent: `日文${whole.exact ? '' : '約'} ${count(whole.ja)} 字` })] : [])))
    }
  }

  /** Japanese characters a Chinese one comes to where there is no Japanese yet: this work's own
   *  ratio once enough of it is translated, the usual one until then. The server's meter counts the same way. */
  private ratio() {
    const cards = this.work?.scenes ?? []
    const zh = cards.reduce((n, s) => n + s.zh_ja, 0)
    return zh >= limits.measured ? cards.reduce((n, s) => n + s.ja, 0) / zh : 1 / limits.zh_per_ja
  }

  private ratioNote() {
    const measured = (this.work?.scenes ?? []).reduce((n, s) => n + s.zh_ja, 0) >= limits.measured
    return `還沒有日文版本的段落${measured ? '照這部作品譯好的部分換算' : '先用估的'}（中文 1 字約日文 ${this.ratio().toFixed(2)} 字）。`
  }

  /** How long some scenes or paragraphs are: the Chinese as written, and the Japanese it has or would come to. */
  private measure(rows: { zh: number, ja: number, zh_ja: number }[]) {
    const zh = rows.reduce((n, r) => n + r.zh, 0)
    const done = rows.reduce((n, r) => n + r.zh_ja, 0)
    return { zh, ja: rows.reduce((n, r) => n + r.ja, 0) + (zh - done) * this.ratio(), exact: done === zh }
  }

  /** The same as words: 「1,240 字・日文約 1,900 字」, the Japanese only for a work that is to have one. */
  private lengthOf(rows: { zh: number, ja: number, zh_ja: number }[]) {
    const m = this.measure(rows)
    return `${count(m.zh)} 字${this.work?.target.includes('ja') && m.zh ? `・日文${m.exact ? '' : '約'} ${count(m.ja)} 字` : ''}`
  }

  /** The line under a scene's title: how long the scene is and, with paragraphs picked, how long those are.
   *  `typing` is the paragraph being edited as it reads in the editor, not yet saved. */
  private countLine(scene: Scene, typing?: { id: string, text: string }) {
    const now = scene.paragraphs.map(p => typing?.id === p.id && typing.text !== p.zh ? { ...p, zh: typing.text, ja_state: 'stale' as JaState } : p)
    const picked = this.editing ? [] : now.filter(p => this.selected.includes(p.id))
    return this.lengthOf([Desk.lengths(now)])
      + (picked.length ? `　｜　選取的 ${picked.length} 段 ${this.lengthOf([Desk.lengths(picked)])}` : '')
  }

  private static lengths(paragraphs:{ zh: string, ja: string, ja_state: JaState }[]) {
    const done = paragraphs.filter(p => p.ja_state === 'fresh')
    return { zh: paragraphs.reduce((n, p) => n + chars(p.zh), 0), ja: done.reduce((n, p) => n + chars(p.ja), 0), zh_ja: done.reduce((n, p) => n + chars(p.zh), 0) }
  }

  /** A new volume at the end, opening with an empty scene; the other volumes are folded away. */
  private newVolume() {
    const work = this.work
    if (!work)
      return
    const next = Math.max(work.volumes.length, 1) + 1
    void (async () => {
      const answer = await this.input('新的一卷', [
        { label: '卷名', value: `第${'一二三四五六七八九十'[next - 1] ?? next}卷`, max: 40 },
        { label: '這一卷第一場的標題', value: '第 1 場' },
      ], '開這一卷', '加在稿子的最後，先放一個空白的場景；左邊其他卷會收起來，點卷名可以再展開。')
      if (!answer)
        return
      const [title, first] = answer
      try {
        const made = await api<{ scene: string }>(`/works/${work.id}/scenes`, 'POST', { title: first })
        // The scene is on the desk either way; if the volume cannot be started it stays in the last one.
        await api(`/works/${work.id}/volumes`, 'POST', { scene: made.scene, title }).catch(e => this.fail(e))
        this.work = await api<Work>(`/works/${work.id}`)
        const volume = this.volumeOf(made.scene)
        if (volume)
          this.saveOpenVolumes(new Set([volume.id]))
        await this.openScene(made.scene)
      }
      catch (e) {
        this.fail(e)
      }
    })()
  }

  /** The volume a scene sits in. */
  private volumeOf(sceneId: string) {
    let start = 0
    for (const v of this.work?.volumes ?? []) {
      if (this.work!.scenes.slice(start, start + v.scenes).some(s => s.id === sceneId))
        return v
      start += v.scenes
    }
  }

  /** Which volumes are unfolded in the scene list: kept in this browser, one entry per work. */
  private openVolumes() {
    let ids: unknown = []
    try {
      ids = JSON.parse(localStorage.getItem(`cowrite-volumes-${this.work?.id}`) ?? '[]')
    }
    catch {}
    return new Set<string>(Array.isArray(ids) ? ids.filter(id => typeof id === 'string') : [])
  }

  private saveOpenVolumes(open: Set<string>) {
    const known = new Set(this.work?.volumes.map(v => v.id))
    localStorage.setItem(`cowrite-volumes-${this.work?.id}`, JSON.stringify([...open].filter(id => known.has(id))))
  }

  private async changeVolumes(path: string, method: string, body?: Record<string, unknown>) {
    if (!this.work)
      return false
    try {
      this.work.volumes = (await api<{ volumes: Volume[] }>(`/works/${this.work.id}/volumes${path}`, method, body)).volumes
      this.renderScenes()
      this.renderBar()
      return true
    }
    catch (e) {
      this.fail(e)
      return false
    }
  }

  private openVolume(volume: Volume, index: number) {
    const name = h('input', { type: 'text', maxLength: 40, value: volume.title })
    const before = this.work?.volumes[index - 1]
    const actions = [button('改好了', async () => {
      const title = name.value.trim()
      if (title && (title === volume.title || await this.changeVolumes(`/${volume.id}`, 'PUT', { title })))
        this.closeDialog()
    }, 'primary')]
    if (before) {
      actions.push(button(`併入「${before.title}」`, async () => {
        if (await this.changeVolumes(`/${volume.id}`, 'DELETE'))
          this.closeDialog()
      }, '', '這一卷的場景接到上一卷後面，場景和段落都不會動'))
    }
    this.dialog(`${volume.title}（${volume.scenes} 場）`, [h('label', { class: 'desk-field' }, '卷名', name)], actions)
  }

  private startVolume() {
    const work = this.work
    const scene = this.scene
    if (!work || !scene)
      return
    const next = work.volumes.length + 1
    void (async () => {
      const title = (await this.input('從這一場分卷', [{ label: '新的一卷的卷名', value: `第${'一二三四五六七八九十'[next - 1] ?? next}卷`, max: 40 }], '分卷',
        `「${scene.title}」和它後面的場景另外算一卷。場景和段落都不會動，之後可以再併回去。`))?.[0]
      if (!title || !await this.changeVolumes('', 'POST', { scene: scene.id, title }))
        return
      const made = this.volumeOf(scene.id)
      if (made) {
        this.saveOpenVolumes(this.openVolumes().add(made.id))
        this.renderScenes()
      }
    })()
  }

  /** The scene he is on goes one place up or down; nothing in it changes and he stays on it. */
  private async moveScene(to: 'up' | 'down') {
    const work = this.work
    const scene = this.scene
    if (!work || !scene || this.busy)
      return
    try {
      await api(`/works/${work.id}/scenes/${scene.id}/move`, 'POST', { to })
      this.work = await api<Work>(`/works/${work.id}`)
      const volume = this.volumeOf(scene.id)
      if (volume)
        this.saveOpenVolumes(this.openVolumes().add(volume.id))
      this.renderScenes()
      this.renderBar()
    }
    catch (e) {
      this.fail(e)
    }
  }

  /** An empty scene right after the one he is on, in the same volume. */
  private insertScene() {
    const work = this.work
    const scene = this.scene
    if (!work || !scene || this.busy)
      return
    void (async () => {
      const title = (await this.input('後面插一場', [{ label: '場景的標題' }], '插在這裡',
        `新的空白場景接在「${scene.title}」後面，和它同一卷。`))?.[0]
      if (!title)
        return
      try {
        const made = await api<{ scene: string }>(`/works/${work.id}/scenes`, 'POST', { title, after: scene.id })
        this.work = await api<Work>(`/works/${work.id}`)
        await this.openScene(made.scene)
      }
      catch (e) {
        this.fail(e)
      }
    })()
  }

  /** Take the scene he is on out of the manuscript, once he has confirmed it; there is no way back. */
  private deleteScene() {
    const work = this.work
    const scene = this.scene
    if (!work || !scene || this.busy)
      return
    const at = work.scenes.findIndex(s => s.id === scene.id)
    const count = scene.paragraphs.length
    const lost = count
      ? `這一場的 ${count} 段，連同日文版本、版本紀錄、刪掉的段落和在這一場聊過的對話，都會一起消失，之後救不回來。`
      : '這一場沒有段落；在這一場聊過的對話會一起消失。'
    this.dialog(`刪掉「${scene.title}」？`, [h('p', { class: 'panel-note', textContent: `${lost}其他場景不會動。` })], [
      button('刪掉這一場', async () => {
        try {
          await api(`/works/${work.id}/scenes/${scene.id}`, 'DELETE')
          this.closeDialog()
          this.work = await api<Work>(`/works/${work.id}`)
          const next = this.work.scenes[Math.min(at, this.work.scenes.length - 1)]
          this.scene = undefined
          if (next)
            await this.openScene(next.id)
          else
            await this.openIdea()
        }
        catch (e) {
          this.fail(e)
        }
      }, 'danger'),
      button('留著', () => this.closeDialog()),
    ])
  }

  /** Have the Japanese written again from the Chinese as it stands: for when the names changed or
   *  the Japanese reads badly, since only a change to the Chinese makes it stale. With paragraphs
   *  given it is theirs alone, done and read at once; the whole scene is asked about first. */
  private retranslate(ids?: string[]) {
    const work = this.work
    const scene = this.scene
    if (!work || !scene || this.busy)
      return
    const count = scene.paragraphs.filter(p => p.ja_state === 'fresh').length
    const mark = async (read: boolean) => {
      try {
        const got = await api<{ scene: Scene }>(`/works/${work.id}/scenes/${scene.id}/retranslate`, 'POST', ids ? { ids } : undefined)
        this.closeDialog()
        this.scene = got.scene
        this.work = await api<Work>(`/works/${work.id}`)
        this.renderPage()
        if (read)
          void this.read(ids ?? got.scene.paragraphs.map(p => p.id))
      }
      catch (e) {
        this.fail(e)
      }
    }
    if (ids) {
      void mark(true)
      return
    }
    this.dialog(`重譯「${scene.title}」？`, [h('p', { class: 'panel-note', textContent:
      `這一場已經譯好的 ${count} 段會標成過期，照現在的名字表重譯；舊的日文留到新的譯好為止，語音會重錄。中文稿不動，其他場景也不動。五位人物看到的是同一份日文版本，由下一個唸這一場的人來譯。` })], [
      button('重譯，從頭唸給我聽', () => void mark(true), 'primary'),
      button('先標成過期', () => void mark(false)),
      button('不用了', () => this.closeDialog()),
    ])
  }

  async openScene(id: string, keep = false) {
    if (!this.work)
      return
    clearTimeout(this.firstTimer)
    this.leaveCards(id)
    if (!keep || this.scene?.id !== id) {
      this.stopReading()
      this.selected = []
      this.editing = ''
      this.revision = undefined
      this.notes = []
      this.sides = undefined
    }
    try {
      const r = await api<{ scene: Scene, talk: TalkRow[] }>(`/works/${this.work.id}/scenes/${id}`)
      if (this.idea)
        this.notes = []
        this.sides = undefined
      this.scene = r.scene
      this.talk = r.talk
      this.idea = undefined
      // What she wrote for this scene while he was away is waiting for him: it is laid out now.
      const key = `${this.work.id}:${id}`
      const kept = this.waiting.get(key)
      this.waiting.delete(key)
      const known = new Set(r.scene.paragraphs.map(p => p.id))
      if (kept?.revision?.ids.every(p => known.has(p))) {
        this.revision = kept.revision
        this.selected = [...kept.revision.ids]
      }
      if (kept?.notes?.length)
        this.notes = kept.notes
    }
    catch (e) {
      return this.fail(e)
    }
    this.sayHint()
    // The volume of the scene he has just turned to is unfolded; one he folded while in it stays folded.
    const volume = !keep && this.volumeOf(id)
    if (volume)
      this.saveOpenVolumes(this.openVolumes().add(volume.id))
    this.renderScenes()
    this.renderPage()
    this.renderTalk()
  }

  private adopt(scene: Scene) {
    this.scene = scene
    const known = new Set(scene.paragraphs.map(p => p.id))
    this.selected = this.selected.filter(id => known.has(id))
    const card = this.work?.scenes.find(s => s.id === scene.id)
    if (card) {
      card.title = scene.title
      card.paragraphs = scene.paragraphs.length
      card.translated = scene.paragraphs.filter(p => p.ja_state === 'fresh').length
      Object.assign(card, Desk.lengths(scene.paragraphs))
    }
    this.renderScenes()
    this.renderPage()
  }

  private async edit(body: Record<string, unknown>) {
    if (!this.work || !this.scene)
      return false
    try {
      const r = await api<{ scene: Scene & { new?: string } }>(`/works/${this.work.id}/scenes/${this.scene.id}/edit`, 'POST', body)
      if (r.scene.new) {
        // The scene was cut in two: the list has a new entry.
        this.work = await api<Work>(`/works/${this.work.id}`)
      }
      this.adopt(r.scene)
      // What a check found in this part and still waits on the design page: he has been at it.
      if (body.op !== 'plan')
        for (const note of this.waiting.get(`${this.work.id}:idea`)?.notes ?? [])
          if (note.scene === this.scene.id)
            note.fixed = true
      return true
    }
    catch (e) {
      this.fail(e)
      return false
    }
  }

  /** What the scene is for: the beat it carries (once a length is chosen) and the hook it ends on. */
  private planRow(scene: Scene) {
    const row = h('div', { class: 'desk-plan' })
    if (isNotes(this.work)) {
      row.hidden = true
      return row
    }
    const beats = this.beats
    if (beats.length) {
      const pick = h('select', { title: '這一場寫的是哪一拍。標了以後，故事設計頁會顯示這一拍在稿子裡實際落在哪',
        onchange: () => void this.edit({ op: 'plan', beat: pick.value }) },
      h('option', { value: '', textContent: '不是哪一拍' }), ...beats.map(b => h('option', { value: b, textContent: b })))
      if (scene.beat && !beats.includes(scene.beat))
        pick.append(h('option', { value: scene.beat, textContent: `${scene.beat}（另一種篇幅的）` }))
      pick.value = scene.beat ?? ''
      row.append(h('label', {}, '節拍', pick))
    }
    const hook = h('button', { type: 'button', class: `hook${scene.hook ? ' set' : ''}`,
      title: '這一話最後留給讀者的懸念：連載時讓人想點下一話的那一句。請她起草時，她會停在這裡', onclick: async () => {
        const text = (await this.input('這一話的引子', [{ label: '讀者看完這一話，還想知道什麼', value: scene.hook ?? '', max: 200, optional: true }], '存起來',
          `一場當成連載的一話。寫一句就好，例如「門後面站著的是三十年前死掉的搭檔」。${character.name}起草這一場時會停在這裡；空著存就是拿掉。`))?.[0]
        if (text !== undefined && text !== (scene.hook ?? ''))
          void this.edit({ op: 'plan', hook: text })
      } })
    hook.append(scene.hook ? written(scene.hook) : '還沒寫')
    row.append(h('label', {}, '這一話的引子', hook))
    return row
  }

  /** The box that shows the Japanese under each paragraph is offered once there is Japanese to
   *  show: reading aloud writes it whatever the work is headed for. */
  private offerJa() {
    const some = !!(this.work?.target.includes('ja') || this.work?.scenes.some(s => s.translated > 0)
      || this.scene?.paragraphs.some(p => p.ja))
    if (this.jaToggle)
      this.jaToggle.hidden = !some
    // What the posting form asks for is in Japanese too: it is offered with the Japanese version.
    if (this.sheetButton)
      this.sheetButton.hidden = !some
  }

  private renderPage() {
    this.offerJa()
    const page = this.root.querySelector<HTMLElement>('.desk-page')
    const scene = this.scene
    if (page && !scene && this.idea)
      return this.renderIdea(page)
    if (!page || !scene)
      return
    const title = h('h3', { title: '點一下改場景的標題', onclick: async () => {
      const name = (await this.input('改場景的標題', [{ label: '場景的標題', value: scene.title }], '改好了'))?.[0]
      if (name && name !== scene.title)
        void this.edit({ op: 'rename', title: name })
    } })
    title.append(written(scene.title))
    const kids: HTMLElement[] = [title]
    // The Japanese title is hers at the next export unless he writes his own here.
    if (this.showJa && (scene.title_ja || scene.paragraphs.some(p => p.ja)))
      kids.push(h('p', { class: `desk-title-ja${scene.title_ja ? '' : ' none'}`, lang: scene.title_ja ? 'ja' : '',
        textContent: scene.title_ja || '標題還沒有日文',
        title: '這一場標題的日文，匯出日文稿時用它。點一下自己改；留空就交給她，下次匯出日文稿時譯。改了中文標題或重譯這一場以後也會重譯',
        onclick: async () => {
          const text = (await this.input('標題的日文', [{ label: `「${scene.title}」的日文標題`, value: scene.title_ja ?? '', optional: true }], '改好了',
            `留空就交給${character.name}：下次匯出日文稿時她會譯。`))?.[0]
          if (text == null || text === (scene.title_ja ?? '') || !this.work)
            return
          try {
            const got = await api<{ scene: Scene }>(`/works/${this.work.id}/scenes/${scene.id}/title-ja`, 'PUT', { text })
            this.adopt(got.scene)
            this.renderPage()
          }
          catch (e) {
            this.fail(e)
          }
        } }))
    if (scene.paragraphs.length)
      kids.push(h('p', { class: 'desk-count', textContent: this.countLine(scene), title: `空白與換行不算，標點算。${this.work!.target.includes('ja') ? this.ratioNote() : ''}` }))
    if (scene.summary)
      kids.push(asWritten(h('p', { class: 'desk-summary', textContent: scene.summary })))
    kids.push(this.planRow(scene))
    const lastSelected = this.selected[this.selected.length - 1]
    // A work headed for Chinese alone still has a Japanese version of whatever was read aloud.
    const marked = this.work!.target.includes('ja') || scene.paragraphs.some(p => p.ja)
    for (const p of scene.paragraphs) {
      if (this.editing === p.id) {
        kids.push(this.editor(p))
        continue
      }
      const el = h('div', { class: `desk-p${this.selected.includes(p.id) ? ' on' : ''}${this.speaking === p.id ? ' speaking' : ''}`,
        onclick: e => this.pick(p.id, e.shiftKey), ondblclick: () => this.startEdit(p.id) },
      asWritten(h('p', { textContent: p.zh })))
      el.dataset.id = p.id
      if (marked) {
        if (this.showJa && p.ja)
          el.append(h('p', { class: `ja${p.ja_state === 'stale' ? ' stale' : ''}`, lang: 'ja', textContent: p.ja }))
        el.append(h('i', { class: `desk-mark ${p.ja_state}`, title: p.ja_state === 'fresh' ? '有日文版本'
          : p.ja_state === 'stale' ? '日文版本過期了（中文改過，或要求重譯），下次唸的時候重譯' : '還沒有日文版本' }))
      }
      kids.push(el)
      if (this.revision && lastSelected === p.id && this.revision.ids.includes(p.id))
        kids.push(this.revisionCard())
    }
    if (this.revision?.draft)
      kids.push(this.revisionCard())
    else if (!scene.paragraphs.length)
      kids.push(h('p', { class: 'panel-note', textContent: `這個場景還沒有段落。自己寫第一段，或請${character.name}先起草一段，你再改成自己的。` }),
        h('div', { class: 'desk-actions' },
          button('寫第一段', () => void this.addAfter(null), 'primary'),
          button('請她起草', () => void this.askDraft(), '', `${character.name}照設定集和大綱寫一段草稿；你按「採用」才會放進稿子`),
          ...this.pairButton('draft')))
    if (scene.removed.length) {
      const box = h('details', { class: 'desk-removed' }, h('summary', { textContent: `刪掉的段落（${scene.removed.length}）` }))
      for (const p of [...scene.removed].reverse())
        box.append(h('div', {}, asWritten(h('p', { textContent: p.zh })), button('放回去', () => void this.edit({ op: 'restore', id: p.id }))))
      kids.push(box)
    }
    const top = page.scrollTop
    page.replaceChildren(...kids)
    page.scrollTop = top
    this.renderBar()
  }

  /** The page turns to the paragraphs she spoke of and takes them up. */
  /** The paragraphs she spoke of as one stretch of the scene, the ones between them included: a
   *  selection is always paragraphs that stand together, since a revision takes the place of one
   *  stretch. Too long a stretch to revise at once is cut down to the first of them and its neighbours. */
  private stretch(ids: string[]) {
    const all = this.scene?.paragraphs ?? []
    const at = ids.map(id => all.findIndex(p => p.id === id)).filter(n => n >= 0).sort((a, b) => a - b)
    if (!at.length)
      return []
    let last = at[at.length - 1]
    const size = (to: number) => all.slice(at[0], to + 1).reduce((sum, p) => sum + p.zh.length, 0)
    while (last > at[0] && size(last) > 3500)
      last = [...at].reverse().find(n => n < last) ?? at[0]
    return all.slice(at[0], last + 1).map(p => p.id)
  }

  private point(ids: string[]) {
    const here = this.stretch(ids)
    if (this.editing || !here.length)
      return
    this.selected = here
    this.anchor = here[0]
    this.renderPage()
    this.root.querySelector(`.desk-p[data-id="${here[0]}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }

  private pick(id: string, extend: boolean) {
    if (this.editing || !this.scene)
      return
    const order = this.scene.paragraphs.map(p => p.id)
    if (extend && this.anchor && order.includes(this.anchor)) {
      const [a, b] = [order.indexOf(this.anchor), order.indexOf(id)].sort((x, y) => x - y)
      this.selected = order.slice(a, b + 1)
    }
    else if (this.selected.length === 1 && this.selected[0] === id) {
      this.selected = []
      this.anchor = ''
    }
    else {
      this.selected = [id]
      this.anchor = id
    }
    if (this.revision && this.revision.ids.join() !== this.selected.join())
      this.revision = undefined
    this.renderPage()
  }

  private startEdit(id: string) {
    this.stopReading()
    this.selected = [id]
    this.anchor = id
    this.editing = id
    this.revision = undefined
    this.renderPage()
    this.root.querySelector<HTMLTextAreaElement>('.desk-editor textarea')?.focus()
  }

  private editor(p: Paragraph) {
    const area = h('textarea', { value: p.zh, rows: Math.min(14, Math.max(3, Math.ceil(p.zh.length / 34))) })
    const save = async () => {
      const texts = area.value.split(/\n\s*\n/).map(t => t.replace(/\s*\n\s*/g, '').trim()).filter(Boolean)
      if (!texts.length)
        return
      if (await this.edit({ op: 'replace', ids: [p.id], texts })) {
        this.editing = ''
        this.renderPage()
      }
    }
    area.onkeydown = (e) => {
      if (e.key === 'Escape') {
        this.editing = ''
        this.renderPage()
      }
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey))
        void save()
    }
    // The scene's count follows the typing; the list on the left and the whole follow once it is saved.
    area.addEventListener('input', () => {
      const line = this.root.querySelector('.desk-count')
      if (line && this.scene)
        line.textContent = this.countLine(this.scene, { id: p.id, text: area.value })
    })
    const box = h('div', { class: 'desk-editor' }, area,
      h('div', { class: 'desk-actions' },
        button('存起來', () => void save(), 'primary', 'Ctrl+Enter'),
        button('不改了', () => {
          this.editing = ''
          this.renderPage()
        }, '', 'Esc'),
        h('span', { class: 'panel-note', textContent: '中間空一行，會拆成兩段。' })))
    if (p.versions.length) {
      const old = h('details', { class: 'desk-versions' }, h('summary', { textContent: `之前的版本（${p.versions.length}）` }))
      // Newest first; `index` stays the position in the stored list.
      p.versions.map((v, index) => ({ v, index })).reverse().forEach(({ v, index }) => old.append(h('div', {},
        h('small', { textContent: `${v.at}・${v.by === 'user' ? '你' : v.by === character.id ? character.name : v.by}寫的` }),
        h('p', { textContent: v.zh }),
        button('用回這一版', async () => {
          if (await this.edit({ op: 'version', id: p.id, index })) {
            this.editing = ''
            this.renderPage()
          }
        }))))
      box.append(old)
    }
    return box
  }

  private async addAfter(id: string | null) {
    const text = (await this.input('新的一段', [{ label: '段落的內容（Ctrl+Enter 存檔）', long: true }], '加進去', '加好以後點兩下那一段可以再改；中間空一行會拆成兩段。'))?.[0]
    if (text)
      await this.edit({ op: 'insert', id: id ?? '', text })
  }

  private renderBar() {
    const bar = this.root.querySelector<HTMLElement>('.desk-bar')
    const scene = this.scene
    if (!bar || (!scene && !this.idea))
      return
    bar.replaceChildren()
    // While she reads the manuscript aloud: hold her where she is, or end the reading.
    const reading = this.speaking
      ? [button(this.held ? '繼續唸' : '暫停', () => {
          this.held = !this.held
          this.hooks.hold(this.held)
          this.renderBar()
        }, 'primary', this.held ? '從停下來的地方接著唸' : '先停在這裡，等一下從同一句接著唸'),
        button('不唸了', () => this.stopReading(), '', '結束這次朗讀；已經譯好的日文版本留著')]
      : []
    if (this.busy) {
      bar.append(h('span', { class: 'dots' }, h('i'), h('i'), h('i')), h('span', { class: 'busy', textContent: this.busy }),
        ...(reading.length ? [reading[0]] : []),
        button('停下來', () => {
          this.reading++
          this.hooks.quiet()
          void api('/busy', 'DELETE').catch(() => {})
        }))
      return
    }
    if (!scene) {
      bar.append(h('span', { class: 'panel-note', textContent: `在下面跟${character.name}聊。想借書架上的書裡的東西，先到「參考資料」掛上那本書。` }))
      return
    }
    if (this.editing)
      return
    const picked = this.selected
    const order = scene.paragraphs.map(p => p.id)
    const pickAll = () => {
      this.selected = [...order]
      this.anchor = order[0]
      this.revision = undefined
      this.renderPage()
    }
    if (reading.length && !picked.length) {
      bar.append(...reading, h('span', { class: 'panel-note', textContent: this.held
        ? `${character.name}停在標出來的那一段。點一段選它，可以從那裡重新唸。`
        : `${character.name}唸到的那一段會標出來。點一段選它，可以從那裡重新唸。` }))
      return
    }
    bar.append(...reading)
    if (!picked.length) {
      if (order.length)
        bar.append(button('從頭唸給我聽', () => void this.read(order), 'primary'), button('選整場', pickAll),
          button('請她接著寫', () => void this.askDraft(), '', `${character.name}接在這一場最後面寫一段草稿；你按「採用」才會放進稿子`),
          ...this.pairButton('draft'),
          button('對照設定集', () => void this.ask('sync', ''), '', `請${character.name}讀這一場，把正文裡新出現的設定、和設定集不一樣的地方提出來；每一張你按了才會寫進設定集`))
      // Reading aloud writes a Japanese version whatever the work is headed for, so this goes by
      // what the scene has, not by the work's languages.
      if (scene.paragraphs.some(p => p.ja_state === 'fresh'))
        bar.append(button('重譯這一場', () => this.retranslate(), '', '名字表改過，或覺得日文不順時用：這一場的日文版本全部重譯，中文不動'))
      if (this.work && !this.work.volumes.some(v => v.first === scene.id))
        bar.append(button('從這一場分卷', () => this.startVolume(), '', '這一場和後面的場景另外算一卷，左邊可以一卷一卷收起來'))
      const list = this.work?.scenes ?? []
      const at = list.findIndex(s => s.id === scene.id)
      const here = this.volumeOf(scene.id)
      for (const [label, to, other] of [['往上移', 'up', list[at - 1]], ['往下移', 'down', list[at + 1]]] as const) {
        if (at < 0 || !other)
          continue
        const there = this.volumeOf(other.id)
        const hint = there && here && there.id !== here.id
          ? `移到「${there.title}」的${to === 'up' ? '最後' : '最前面'}，在稿子裡的位置不變`
          : `和${to === 'up' ? '上' : '下'}一場「${other.title}」換位置`
        bar.append(button(label, () => void this.moveScene(to), '', hint))
      }
      bar.append(
        button('後面插一場', () => this.insertScene(), '', '在這一場後面加一個空白的場景，留在同一卷'),
        button('刪掉這一場', () => this.deleteScene(), '', '把這一場整個從稿子裡拿掉，會先問一次'))
      bar.append(h('span', { class: 'panel-note', textContent: '點一段選它（Shift 點可以連選），點兩下直接改。下面可以跟她聊這一場。' }))
      return
    }
    const from = order.indexOf(picked[0])
    const single = picked.length === 1
    bar.append(
      button(single ? '唸這段' : `唸這 ${picked.length} 段`, () => void this.read(picked), 'primary'),
      button('從這裡唸下去', () => void this.read(order.slice(from))),
      button('請她改一版', () => this.askRevision()),
      ...this.pairButton('revise'),
    )
    if (scene.paragraphs.some(p => picked.includes(p.id) && p.ja_state === 'fresh'))
      bar.append(button(single ? '重譯這段' : `重譯這 ${picked.length} 段`, () => this.retranslate(picked), '',
        `覺得${single ? '這段' : '這幾段'}的日文不順時用：只重譯選取的段落，譯好就唸給你聽；中文不動`))
    if (single) {
      bar.append(
        button('我自己改', () => this.startEdit(picked[0])),
        button('後面加一段', () => void this.addAfter(picked[0])),
        button('刪掉', () => void this.edit({ op: 'remove', id: picked[0] })))
      if (from > 0) {
        bar.append(button('從這段切出新場景', async () => {
          const name = (await this.input('從這段切出新場景', [{ label: '新場景的標題' }], '切出去', '這一段和它後面的段落會搬到新場景，接在這一場後面。'))?.[0]
          if (name)
            void this.edit({ op: 'split', id: picked[0], title: name })
        }, '', '這一段和它後面的段落搬到一個新場景，接在這一場後面。要把一段拆成兩段，點兩下進去在中間空一行'))
      }
    }
    else {
      bar.append(button('併成一段', () => {
        const text = scene.paragraphs.filter(p => picked.includes(p.id)).map(p => p.zh).join('')
        void this.edit({ op: 'replace', ids: picked, texts: [text] })
      }), sure(`刪掉這 ${picked.length} 段`, '確定刪掉？', async () => {
        if (await this.edit({ op: 'remove', ids: picked })) {
          this.selected = []
          this.renderPage()
        }
      }, '', '把選起來的段落一次刪掉；刪掉的在這一場最下面的「刪掉的段落」可以一段一段放回來'))
    }
    if (picked.length < order.length)
      bar.append(button('選整場', pickAll))
    bar.append(button('取消選取', () => {
      this.selected = []
      this.revision = undefined
      this.renderPage()
    }))
    const size = scene.paragraphs.reduce((n, p) => n + (picked.includes(p.id) ? p.zh.length : 0), 0)
    if (size > limits.revise)
      bar.append(h('span', { class: 'panel-note', textContent: `選了 ${size} 字。請她改一版一次最多 ${limits.revise} 字，要改得分幾次選。` }))
  }

  // ---- her voice ----------------------------------------------------------------------------
  private setBusy(text: string) {
    this.busy = text
    this.renderBar()
    const send = this.root.querySelector<HTMLButtonElement>('.desk-say button[type="submit"]')
    if (send)
      send.disabled = !!text
  }

  private stopReading() {
    this.reading++
    this.hooks.quiet()
  }

  /** Read these paragraphs aloud, in the order given. What has no Japanese yet is translated a few
   *  paragraphs at a time, so the first of them is heard while the rest is still being written. */
  private async read(ids: string[]) {
    if (!this.work || !this.scene || this.busy)
      return
    clearTimeout(this.firstTimer)
    this.hooks.quiet()
    const token = ++this.reading
    const [work, scene] = [this.work, this.scene.id]
    let rest = ids
    let first = true
    try {
      while (rest.length && token === this.reading && this.scene?.id === scene) {
        const waiting = this.scene.paragraphs.some(p => p.id === rest[0] && p.ja_state !== 'fresh')
        if (waiting)
          this.setBusy(first ? `${character.name}在把這段譯成日文…` : `${character.name}在譯後面的段落…`)
        const r = await api<{ lines: DeskLine[], rest: string[], need?: string, scene?: Scene }>(
          `/works/${work.id}/scenes/${scene}/read`, 'POST', { ids: rest })
        if (waiting)
          this.setBusy('')
        if (token !== this.reading || this.scene?.id !== scene)
          return
        if (r.need === 'glossary')
          return this.askNames(() => void this.read(ids))
        if (r.scene)
          this.adopt(r.scene)
        if (!r.lines.length && r.rest.length === rest.length)
          throw new Error('這一段沒有譯出來，再試一次看看')
        this.hooks.speak(r.lines, work.title)
        rest = r.rest
        first = false
      }
    }
    catch (e) {
      this.setBusy('')
      if (token === this.reading)
        this.fail(e)
    }
  }

  /** Before the first reading: how the names are written in Japanese. */
  private askNames(then: () => void) {
    const work = this.work!
    const skip = async () => {
      await api(`/works/${work.id}/names`, 'POST', { skip: true }).catch(() => {})
      this.closeDialog()
      then()
    }
    const propose = async () => {
      this.dialog('名字的日文寫法', [h('p', { textContent: `${character.name}在想這些名字日文要怎麼寫、怎麼念…` })], [])
      try {
        const r = await api<{ glossary: string }>(`/works/${work.id}/names`, 'POST', {})
        work.names = true
        const area = h('textarea', { value: r.glossary, rows: 16, spellcheck: false })
        this.dialog('名字的日文寫法', [
          h('p', { class: 'panel-note', textContent: `這是${character.name}提的寫法。「日文稿」那一欄是投稿用的寫法，括號裡是她念的讀音；不對的直接改，之後在「設定集」的「名字」還能再改。` }),
          area,
        ], [
          button('就照這樣', async () => {
            try {
              await api(`/works/${work.id}/bible/glossary.md`, 'PUT', { text: area.value })
              this.closeDialog()
              then()
            }
            catch (e) {
              this.fail(e)
            }
          }, 'primary'),
          button('先不唸了', () => this.closeDialog()),
        ])
      }
      catch (e) {
        this.dialog('名字的日文寫法', [h('p', { textContent: `沒有提出來：${String((e as Error).message)}` })],
          [button('再請她想一次', () => void propose(), 'primary'), button('不定寫法，直接唸', () => void skip()), button('先不唸了', () => this.closeDialog())])
      }
    }
    this.dialog('先決定名字怎麼寫', [
      h('p', { textContent: `開始譯成日文之前，先請${character.name}為人名、地名和術語提日文的寫法與念法，你看過再開始。這樣每一段譯出來的名字才會一致。` }),
    ], [
      button('請她提', () => void propose(), 'primary'),
      button('不定寫法，直接唸', () => void skip()),
      button('先不唸了', () => this.closeDialog()),
    ])
  }

  private sayForm() {
    const input = h('textarea', { rows: 1, maxLength: 500, placeholder: `跟${character.name}聊這一場，或說想怎麼改…` })
    const submit = h('button', { type: 'submit', disabled: !!this.busy, title: '說給她聽 (Enter)', ariaLabel: '送出', innerHTML: '<svg viewBox="0 0 24 24"><path d="M3 20l18-8L3 4v6l12 2-12 2z"/></svg>' })
    const form = h('form', { class: 'desk-say' }, input, submit)
    attachMic(input, { blockedBy: submit })
    const send = () => {
      const text = input.value.trim()
      if (!text || this.busy || (!this.scene && !this.idea))
        return
      input.value = ''
      void (this.idea ? this.askIdea(text) : this.ask('say', text))
    }
    form.onsubmit = (e) => {
      e.preventDefault()
      send()
    }
    input.onkeydown = (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault()
        send()
      }
    }
    return form
  }

  private async askRevision(previous?: string[]) {
    const answer = await this.input(previous ? '再來一版' : '請她改一版',
      [{ label: previous ? '這一版想往哪個方向改？（可以不填）' : '想怎麼改？（可以不填）', max: 500, optional: true }],
      '請她改', '不填她會放手重寫；只想小修就寫「只修語病」。')
    if (answer)
      void this.ask('revise', answer[0], previous)
  }

  private async askDraft(previous?: string[]) {
    const answer = await this.input(previous ? '再來一版草稿' : '請她起草',
      [{ label: previous ? '這一版想往哪個方向改？（可以不填）' : isNotes(this.work) ? '這一節要寫什麼？（可以不填）' : '這一段要寫什麼？（可以不填）', max: 500, optional: true }],
      '請她寫', isNotes(this.work)
        ? '不填就照設定集和這一節的標題寫。寫好的只是草稿，你採用了才會放進劇本。'
        : '不填就照大綱和這一場的標題寫。寫好的只是草稿，你採用了才會放進稿子。')
    if (answer)
      void this.ask('draft', answer[0], previous)
  }

  async ask(task: 'say' | 'revise' | 'sync' | 'draft', text: string, previous?: string[]) {
    if (!this.work || !this.scene || this.busy)
      return
    clearTimeout(this.firstTimer)
    this.stopReading()
    const [work, scene, ids] = [this.work.id, this.scene.id, [...this.selected]]
    const row: TalkRow = { kind: task, user: text || (task === 'revise' ? '（請她改一版）' : task === 'sync' ? '（對照設定集）' : task === 'draft' ? '（請她起草）' : ''), ids, lines: [] }
    this.talk.push(row)
    this.renderTalk()
    this.setBusy(task === 'revise' ? `${character.name}在改這一段…` : task === 'sync' ? `${character.name}在拿這一場對照設定集…` : task === 'draft' ? `${character.name}在起草…` : `${character.name}在想怎麼回你…`)
    try {
      const r = await api<Reply>(`/works/${work}/scenes/${scene}/say`, 'POST', { task, text, ids, previous: previous ?? [] })
      if (this.scene?.id !== scene) {
        // He has turned to another page: what she wrote is kept for when he comes back to the scene.
        if (r.live && task === 'draft' && r.texts?.length)
          this.keepWaiting(work, scene, { revision: { ids: [], texts: r.texts, draft: true }, notes: r.notes })
        else if (r.live && task === 'revise' && r.texts?.length && r.ids?.length)
          this.keepWaiting(work, scene, { revision: { ids: r.ids, texts: r.texts }, notes: r.notes })
        else if (r.live)
          this.keepWaiting(work, scene, { notes: r.notes })
        else
          this.hooks.note(`（${character.name}這次沒接上：${r.problem ?? ''}。回到那一場再試一次。）`)
        return
      }
      if (!r.live) {
        this.dropRow(row)
        this.hooks.note(`（${character.name}這次沒接上：${r.problem ?? ''}。再說一次看看。）`)
        return
      }
      // He may have left this scene and come back while she wrote: the talk is then a fresh list.
      this.dropRow(row)
      if (!this.talk.some(t => t.kind === task && t.user === row.user && t.lines.length === r.lines.length && t.lines.every((l, n) => l.zh === r.lines[n].zh)))
        this.talk.push({ ...row, lines: r.lines, points: r.points })
      this.notes = r.notes ?? []
      // What she spoke of is taken up on the page: he need not look for it, and 改一版 is ready for it.
      const points = this.stretch(r.points ?? [])
      if (task === 'say' && points.length) {
        this.selected = points
        this.anchor = points[0]
        this.revision = undefined
        requestAnimationFrame(() => this.root.querySelector(`.desk-p[data-id="${points[0]}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }))
      }
      if (task === 'draft' && r.texts?.length) {
        this.selected = []
        this.revision = { ids: [], texts: r.texts, draft: true }
      }
      if (task === 'revise' && r.texts?.length && r.ids?.length) {
        this.selected = r.ids
        this.revision = { ids: r.ids, texts: r.texts }
      }
      this.hooks.speak(r.lines, this.work!.title)
    }
    catch (e) {
      this.dropRow(row)
      this.fail(e)
    }
    finally {
      this.setBusy('')
      if (this.scene?.id === scene) {
        this.renderTalk()
        this.renderPage()
      }
    }
  }

  /** The row that stood for what he asked while she wrote, where the talk on screen still has it. */
  private dropRow(row: TalkRow) {
    const at = this.talk.indexOf(row)
    if (at >= 0)
      this.talk.splice(at, 1)
  }

  /** She finished something for a page he is no longer looking at (`where` is a scene, or `idea`
   *  for the design page): it waits there, the page is marked in the list, and he is told where
   *  to find it. */
  /** The cards of hers he has not answered stay where they were laid out: turning to another
   *  page and back, what a check found or what she proposed for the bible is still there. */
  private leaveCards(next: string) {
    const here = this.idea ? 'idea' : this.scene?.id
    if (!this.work || !here || here === next || !this.notes.length)
      return
    const key = `${this.work.id}:${here}`
    this.waiting.set(key, { ...this.waiting.get(key), notes: this.notes })
  }

  private keepWaiting(work: string, where: string, kept: Waiting) {
    this.waiting.set(`${work}:${where}`, kept)
    if (this.work?.id !== work)
      return
    const place = where === 'idea' ? '「故事設計」' : `「${this.work.scenes.find(s => s.id === where)?.title ?? ''}」那一場`
    this.hooks.note(kept.revision
      ? `（寫好了，放在${place}。回到那裡就看得到，你採用了才會放進稿子。）`
      : kept.sides
        ? `（兩人都說完了，放在${place}。回到那裡再選。）`
        : kept.notes?.length
          ? `（回你了，提的小卡放在${place}。回到那裡就看得到，你按了才會寫進設定集。）`
          : `（回你了，在${place}。回到那裡就看得到。）`)
    this.renderScenes()
  }

  /** Ask her and the guest in the room for the same draft, or the same revision of the picked paragraphs. */
  private async askPair(task: 'draft' | 'revise', previous?: Version[]) {
    const guest = this.hooks.guest()
    if (!guest)
      return this.hooks.note('（房間裡要有客人，才能請兩人各寫各的。）')
    if (!this.work || !this.scene || this.busy)
      return
    const name = this.pairName(task)
    const where = task === 'revise' ? '只改你選的段落，其他的不動。' : this.scene.paragraphs.length ? '接在這一場最後面，不會動到已經寫的。' : ''
    const answer = await this.input(previous ? '兩人各再來一版' : name,
      [{ label: previous ? '這一版想往哪個方向改？（可以不填）' : task === 'draft' ? '這一段要寫什麼？（可以不填）' : '想怎麼改？（可以不填）', max: 500, optional: true }],
      '請她們寫', `${character.name}和${guest.name}各寫各的，互相看不到。${where}寫好以後並排給你比，你採用的那一版才會放進稿子。大約要等一到三分鐘。`)
    if (!answer || !this.work || !this.scene || this.busy)
      return
    clearTimeout(this.firstTimer)
    this.stopReading()
    const [work, scene, ids, text] = [this.work.id, this.scene.id, task === 'revise' ? [...this.selected] : [], answer[0]]
    const user = text || `（請${name}）`
    const row: TalkRow = { kind: task, user, ids, lines: [] }
    this.talk.push(row)
    this.renderTalk()
    this.setBusy(`${character.name}和${guest.name}各自在寫…`)
    try {
      const r = await api<Reply>(`/works/${work}/scenes/${scene}/say`, 'POST', { both: true, task, text, ids,
        previous: Object.fromEntries((previous ?? []).map(v => [v.speaker, v.texts])) })
      if (this.scene?.id !== scene) {
        // He has turned to another page: the two versions are kept for when he comes back to the scene.
        if (r.live && r.versions?.length)
          this.keepWaiting(work, scene, { revision: { ids: r.ids ?? [], texts: [], draft: task === 'draft', pair: r.versions, missing: r.missing } })
        else
          this.hooks.note(`（這次沒寫出來：${r.problem ?? ''}。回到那一場再請一次。）`)
        return
      }
      if (!r.live || !r.versions?.length) {
        this.dropRow(row)
        this.hooks.note(`（這次沒接上：${r.problem ?? ''}。再請一次看看。）`)
        return
      }
      this.dropRow(row)
      this.talk.push({ ...row, lines: r.lines })
      this.notes = []
      this.selected = r.ids ?? []
      this.revision = { ids: r.ids ?? [], texts: [], draft: task === 'draft', pair: r.versions, missing: r.missing }
      this.hooks.speak(r.lines, this.work!.title)
    }
    catch (e) {
      this.dropRow(row)
      this.fail(e)
    }
    finally {
      this.setBusy('')
      if (this.scene?.id === scene) {
        this.renderTalk()
        this.renderPage()
        if (this.revision?.pair)
          this.openPair()
      }
    }
  }

  /** The button for it, there only while a guest sits in the room. */
  private pairButton(task: 'draft' | 'revise') {
    const doing = task === 'revise' ? '改選取的段落' : this.scene?.paragraphs.length ? '接在這一場最後面寫一段草稿' : '寫這一段草稿'
    const el = button(this.pairName(task), () => void this.askPair(task), 'pair-only',
      `${character.name}和來訪的客人各自${doing}，互相看不到；並排比過以後，你採用的那一版才會放進稿子`)
    // A guest may sit down or leave after the page is drawn: `seatGuest` keeps it in step.
    el.hidden = !this.hooks.guest()
    return [el]
  }

  /** What the pair is asked for, named after the single button beside it: 起草, 接著寫, 改一版. */
  private pairName(task: 'draft' | 'revise') {
    return task === 'revise' ? '兩人各改一版' : this.scene?.paragraphs.length ? '兩人各接著寫一段' : '兩人各起草一版'
  }

  private seatGuest() {
    const here = !!this.hooks.guest()
    for (const el of this.root.querySelectorAll<HTMLElement>('.pair-only'))
      el.hidden = !here
  }

  private dropPair() {
    this.revision = undefined
    this.closeDialog()
    this.renderPage()
  }

  /** The two versions waiting in the manuscript: he opens them side by side from here. */
  private pairCard() {
    const rev = this.revision!
    const box = h('div', { class: 'desk-revision' },
      h('small', { textContent: rev.draft ? '兩人的草稿（接在這一場最後）・還沒放進稿子' : '兩人的版本・原文還沒有動' }))
    for (const v of rev.pair!)
      box.append(h('p', { class: 'desk-pair-line', textContent: `${v.name}（${v.texts.join('').length} 字）：${v.said}` }))
    box.append(h('div', { class: 'desk-actions' },
      button('並排比較', () => this.openPair(), 'primary'),
      button('都不要', () => this.dropPair(), '', '兩個版本都不用，稿子不變')))
    return box
  }

  /** Both versions side by side: the manuscript changes only with the one he takes. */
  private openPair() {
    const rev = this.revision
    if (!rev?.pair || !this.scene)
      return
    const take = async (v: Version) => {
      const done = await this.edit(rev.draft ? { op: 'append', texts: v.texts, by: v.speaker } : { op: 'replace', ids: rev.ids, texts: v.texts, by: v.speaker })
      if (done) {
        this.selected = []
        this.dropPair()
      }
    }
    const body: HTMLElement[] = []
    if (rev.missing?.length)
      body.push(h('p', { class: 'panel-note', textContent: `${rev.missing.join('、')}這次沒有寫好，只有一個版本。` }))
    if (!rev.draft) {
      const original = h('details', { class: 'desk-pair-original' }, h('summary', { textContent: '原文' }))
      for (const p of this.scene.paragraphs.filter(p => rev.ids.includes(p.id)))
        original.append(asWritten(h('p', { textContent: p.zh })))
      body.push(original)
    }
    body.push(h('div', { class: `desk-pair${rev.pair.length < 2 ? ' one' : ''}` }, ...rev.pair.map(v => h('div', {},
      h('small', { class: 'who', textContent: `${v.name}・${v.texts.join('').length} 字` }),
      h('p', { class: 'said', textContent: v.said }),
      h('div', { class: 'desk-pair-text' }, ...v.texts.map(t => asWritten(h('p', { textContent: t }))))))))
    this.dialog(rev.draft ? '兩人的草稿' : '兩人的版本', body, [
      ...rev.pair.map(v => button(`採用${v.name}的`, () => void take(v), 'primary',
        rev.draft ? '把這一版接在這一場最後面；放進去以後就是你的稿子' : '用這一版取代選取的段落；原文會留在版本紀錄裡')),
      button('兩人各再來一版', () => {
        const pair = rev.pair!
        this.closeDialog()
        void this.askPair(rev.draft ? 'draft' : 'revise', pair)
      }, '', '兩個人各自換一個做法再寫一次；現在這兩版先留著，新的寫好才換掉'),
      button('都不要', () => this.dropPair(), '', '兩個版本都不用，稿子不變'),
    ], true)
    this.overlay?.firstElementChild?.classList.add('pair')
  }

  private revisionCard() {
    const rev = this.revision!
    if (rev.pair)
      return this.pairCard()
    const box = h('div', { class: 'desk-revision' }, h('small', { textContent: rev.draft ? `${character.name}的草稿（接在這一場最後）` : `${character.name}的版本` }))
    for (const t of rev.texts)
      box.append(asWritten(h('p', { textContent: t })))
    if (rev.draft) {
      box.append(h('div', { class: 'desk-actions' },
        button('採用', async () => {
          if (await this.edit({ op: 'append', texts: rev.texts, hers: true })) {
            this.revision = undefined
            this.renderPage()
          }
        }, 'primary', '把這份草稿接在這一場最後面；放進去以後就是你的稿子，可以自己改或請她改'),
        button('再來一版', () => void this.askDraft(rev.texts)),
        button('不用', () => {
          this.revision = undefined
          this.renderPage()
        }, '', '不用這份草稿，稿子不變')))
      return box
    }
    box.append(h('div', { class: 'desk-actions' },
      button('採用', async () => {
        if (await this.edit({ op: 'replace', ids: rev.ids, texts: rev.texts, hers: true })) {
          this.revision = undefined
          this.selected = []
          this.renderPage()
        }
      }, 'primary', '用這個版本取代選取的段落；原文會留在版本紀錄裡'),
      button('再來一版', () => this.askRevision(rev.texts)),
      button('退回', () => {
        this.revision = undefined
        this.renderPage()
      }, '', '不用這個版本，原文不變')))
    return box
  }

  private renderTalk() {
    const el = this.root.querySelector<HTMLElement>('.desk-talk')
    if (!el)
      return
    const rows = this.talk.slice(-12)
    el.replaceChildren(...rows.flatMap((r) => {
      const out: HTMLElement[] = []
      if (r.user)
        out.push(h('p', { class: 'you', textContent: r.user }))
      // Where two of them spoke, each stretch is under its speaker's name.
      let last: HTMLElement | undefined
      let by = ''
      for (const l of r.lines) {
        const who = l.speaker ?? character.id
        if (!last || who !== by) {
          last = h('p', { class: who === character.id ? 'her' : 'her other' })
          if (who !== character.id)
            last.dataset.name = characters.find(c => c.id === who)?.name ?? who
          out.push(last)
          by = who
        }
        last.textContent += l.zh
      }
      const points = (r.points ?? []).filter(id => this.scene?.paragraphs.some(p => p.id === id))
      if (points.length && last) {
        last.append(' ', h('button', { type: 'button', class: 'desk-point', textContent: points.length > 1 ? `▸ 她說的那 ${points.length} 段` : '▸ 她說的那一段',
          title: '跳到那裡並選起來', onclick: () => this.point(points) }))
        // What she just proposed she can also carry out: a revision of those paragraphs to her own
        // words, for him to take or leave like any other.
        if (r === rows.at(-1) && r.kind === 'say') {
          const said = r.lines.map(l => l.zh).join('')
          last.append(' ', h('button', { type: 'button', class: 'desk-point', textContent: '照她說的改', disabled: !!this.busy,
            title: `不用自己動手：請${character.name}照她剛才說的把那幾段改一版（要加的行也一起寫），你看過再決定採不採用`,
            onclick: () => {
              this.point(points)
              void this.ask('revise', `照你剛才說的改：${said}`.slice(0, 480))
            } }))
        }
      }
      return out
    }))
    if (this.sides)
      el.append(this.sidesCard(this.sides))
    for (const note of this.notes) {
      const rewrite = note.before !== undefined
      const card = h('div', { class: 'desk-note' },
        h('small', { textContent: `${character.name}想${noteVerb(note)}設定集${rewrite ? '的這一條' : ''}・${NOTE_FILE[note.file] ?? note.file}・${noteName(note)}` }),
        note.drop
          ? h('div', { class: 'desk-fix-pair' },
              h('div', {}, h('small', { textContent: '現在' }), asWritten(h('p', { class: 'pre', textContent: note.before }))),
              h('div', { class: 'new' }, h('small', { textContent: '改成' }), h('p', { class: 'pre', textContent: '（整條刪掉，刪掉以後沒有復原）' })))
          : rewrite && note.body !== note.before
          ? h('div', { class: 'desk-fix-pair' },
              h('div', {}, h('small', { textContent: '現在' }), asWritten(h('p', { class: 'pre', textContent: note.before }))),
              h('div', { class: 'new' }, h('small', { textContent: '改成' }), asWritten(h('p', { class: 'pre', textContent: note.body }))))
          : rewrite ? h('span') : asWritten(h('p', { textContent: note.body })),
        ...(note.rename || note.move
          ? [h('p', { class: 'panel-note', textContent: [
              note.rename && `「${note.title}」改叫「${note.rename}」；其他條目裡提到舊名稱的地方不會跟著改`,
              note.move && (rewrite ? `把這一條${noteWhere(note)}` : `新的一條，${noteWhere(note)}`),
              rewrite && note.body === note.before && '內容不動'].filter(Boolean).join('。') + '。' })]
          : []),
        ...(note.fixed ? [h('p', { class: 'panel-note', textContent: `她提出這件事以後，你改過「${note.part}」。改好了就按「改好了」收掉這張卡；還沒改完、想留著提醒自己就按「記下」。` })] : []),
        h('div', { class: 'desk-actions' },
          button(note.drop ? '刪掉' : !rewrite ? '記下' : note.body !== note.before ? '改掉' : '照這樣改', async () => {
            try {
              await api(`/works/${this.work!.id}/notes/${note.id}`, 'POST', {})
              this.notes = this.notes.filter(n => n !== note)
              if (note.file === 'open') {
                // It is among the open questions now: the count at the top says so, and where to find it.
                this.work!.open = (this.work!.open ?? 0) + 1
                this.renderOpenCount()
                this.hooks.note(`（「${note.title}」記進待確認了，共 ${this.work!.open} 條。${this.idea ? '按這一頁的' : '回故事設計按'}「待確認（${this.work!.open}）」，或上面的「設定集」，可以一條一條和${character.name}定下來。）`)
              }
              this.renderTalk()
              void this.refreshIdea()
            }
            catch (e) {
              // A rewrite of an entry he has changed since is gone on the server as well.
              if (rewrite) {
                this.notes = this.notes.filter(n => n !== note)
                this.renderTalk()
              }
              this.fail(e)
            }
          }, 'primary', note.drop ? '把這一條從設定集拿掉，沒有復原' : rewrite && note.body !== note.before ? '用「改成」的內容取代這一條現在的內容；改掉以後舊的內容不會留著' : ''),
          // What she found sits in a part of the manuscript: he is taken there and she is asked how
          // that part would change, where she can point at the lines and write them out.
          ...(note.scene && this.work?.scenes.some(s => s.id === note.scene)
            ? [button(`到「${note.part}」談怎麼改`, async () => {
                const ask = `這是你檢查時自己提出的「${note.title}」，下面是你當時寫的：\n${note.body.slice(0, 380)}\n（以上的問題和改法都是你寫的，不是我說的。）照你的改法，這一節要改哪幾行、各改成什麼？`
                await this.openScene(note.scene!)
                if (this.scene?.id === note.scene)
                  void this.ask('say', ask)
              }, '', `打開那一節並問${character.name}這件事在那一節要怎麼改；她會指出是哪幾行，可以再按「照她說的改」。這張卡不會記進待確認，要留著就先按「記下」`)]
            : []),
          button(note.fixed ? '改好了' : note.drop ? '不用刪' : rewrite ? '不用改' : '不用記', () => {
            this.notes = this.notes.filter(n => n !== note)
            this.renderTalk()
          }, note.fixed ? 'primary' : '', note.fixed ? `收掉這張卡，不記進待確認。${character.name}下次檢查會重讀改過的劇本，這件事不會再提` : '')))
      el.append(card)
    }
    el.hidden = !el.childElementCount
    el.scrollTop = el.scrollHeight
    // Several cards: the first of them is the one that matters most, so that is where he starts.
    const first = el.querySelector<HTMLElement>('.desk-note')
    if (first && (this.notes.length > 1 || this.sides))
      el.scrollTop += first.getBoundingClientRect().top - el.getBoundingClientRect().top - 8
  }

  // ---- dialogs over the desk -----------------------------------------------------------------
  dialog(title: string, body: HTMLElement[], actions: HTMLElement[], wide = false) {
    this.closeDialog()
    const input = this.root.querySelector<HTMLTextAreaElement>('.desk-say textarea')
    if (input) cancelMic(input)
    this.overlay = h('div', { class: 'desk-overlay' },
      h('div', { class: `desk-dialog${wide ? ' wide' : ''}` },
        h('header', {}, h('h3', { textContent: title }), h('button', { type: 'button', class: 'close', textContent: '×', ariaLabel: '關閉', onclick: () => this.closeDialog() })),
        h('div', { class: 'desk-dialog-body' }, ...body),
        h('div', { class: 'desk-actions' }, ...actions)))
    this.root.append(this.overlay)
  }

  closeDialog() {
    this.overlay?.remove()
    this.overlay = undefined
    this.inputDone?.(null)
    this.inputDone = undefined
  }

  /** Ask him for a line or a few: a dialog of the desk's own, since not every window the player
   *  runs in has the browser's prompt. Resolves to the trimmed values, or null when he closes it.
   *  A field may be left empty only when it is `optional`. */
  private input(title: string, fields: { label: string, value?: string, max?: number, long?: boolean, optional?: boolean }[], ok = '好', note = '') {
    return new Promise<string[] | null>((resolve) => {
      const boxes = fields.map(f => f.long
        ? h('textarea', { rows: 5, maxLength: f.max ?? 2000, value: f.value ?? '' })
        : h('input', { type: 'text', maxLength: f.max ?? 60, value: f.value ?? '' }))
      const done = () => {
        const values = boxes.map(b => b.value.trim())
        if (values.some((v, i) => !v && !fields[i].optional))
          return
        this.inputDone = undefined
        this.closeDialog()
        resolve(values)
      }
      for (const box of boxes) {
        box.onkeydown = (e: KeyboardEvent) => {
          if (e.key === 'Enter' && !e.isComposing && (box instanceof HTMLInputElement || e.ctrlKey || e.metaKey)) {
            e.preventDefault()
            done()
          }
          if (e.key === 'Escape')
            this.closeDialog()
        }
      }
      const body: HTMLElement[] = fields.map((f, i) => h('label', { class: 'desk-field' }, f.label, boxes[i]))
      if (note)
        body.push(h('p', { class: 'panel-note', textContent: note }))
      this.dialog(title, body, [button(ok, done, 'primary'), button('取消', () => this.closeDialog())])
      this.inputDone = resolve
      boxes[0].focus()
      if (boxes[0] instanceof HTMLInputElement)
        boxes[0].select()
    })
  }
}
