import { jsonBody, request } from './api'
import { character, characters } from './character'

export const LOGIN_AGAIN = 'Claude Code 的登入過期了：雙擊專案資料夾裡的 Login-Claude.cmd，在跳出的視窗輸入 /login 重新登入。'

interface Profile {
  name: string
  kind: string
  command?: string
  base_url?: string
  model?: string
  talk_model?: string
  reasoning_effort?: string
  talk_reasoning_effort?: string
  api_key_env?: string
  api_key?: string
  clear_api_key?: boolean
  no_auth?: boolean
  has_api_key?: boolean
  installed?: boolean | null
  /** What its last call told of its sign-in; null until one has. */
  signed_in?: boolean | null
}
interface ModelInfo {
  kind: string
  models: { id: string, name: string, version?: string, efforts: string[], default_effort: string, variants?: Record<string, string> }[]
  default_model: string
  efforts: string[]
  source: string
  error: string
  recent: { character: string, mode: string, model: string, reasoning_effort: string, reported_model: string }[]
}
interface Settings {
  revision: number
  default_provider: string
  allow_character_switch: boolean
  together_mode: 'each' | 'host'
  live_greetings: boolean
  character_providers: Record<string, string>
  conversation_providers: Record<string, string>
  providers: Record<string, Profile>
}

const KINDS: [string, string][] = [['claude', 'Claude Code'], ['codex', 'Codex CLI'], ['antigravity', 'Antigravity CLI'],
  ['grok-build', 'Grok Build CLI'], ['openai-compatible', '相容 API']]
const DOCS: Record<string, string> = {
  codex: 'https://learn.chatgpt.com/docs/cli',
  antigravity: 'https://antigravity.google/docs/getting-started?tab=cli',
  'grok-build': 'https://docs.x.ai/build/overview',
}

const esc = (s: string) => s.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]!))
const EFFORT_NAMES: Record<string, string> = { none: '無', minimal: '最低', low: '低', medium: '中', high: '高', xhigh: '特高', max: '最大', ultra: 'Ultra' }
const effortName = (value: string) => value ? `${EFFORT_NAMES[value] ?? value}（${value}）` : '工具未回報'

/** Settings panel: general options on the first page, AI providers in a submenu with one page per provider. */
export class AISettings {
  private data: Settings | null = null
  private view: 'main' | 'list' | 'edit' = 'main'
  private editing = ''
  private dirty = false
  private status = ''
  private advancedOpen = true
  private modelInfo = new Map<string, ModelInfo>()
  private loadingModels = new Set<string>()
  private panel = document.querySelector<HTMLElement>('#panel-settings')!
  private main = this.panel.querySelector<HTMLElement>('#settings-main')!
  private root = this.panel.querySelector<HTMLElement>('#ai-settings')!
  private title = this.panel.querySelector<HTMLElement>('header h2')!
  private back = this.panel.querySelector<HTMLButtonElement>('#settings-back')!
  private live = this.panel.querySelector<HTMLInputElement>('#live-greetings')!
  private liveNote = this.panel.querySelector<HTMLElement>('#live-greetings-note')!
  private liveHint = this.liveNote.textContent!

  constructor() {
    this.root.addEventListener('keydown', e => e.stopPropagation())
    this.panel.querySelector<HTMLButtonElement>('#open-ai')!.onclick = () => this.show('list')
    this.live.onchange = () => void this.saveLive()
    this.back.onclick = () => this.show(this.view === 'edit' ? 'list' : 'main')
    void this.load()
  }

  /** Called whenever the panel opens: back to the first page, fresh data unless edits are pending. */
  reset() {
    this.show('main')
    if (!this.dirty) void this.load()
  }

  async load() {
    try {
      const r = await fetch('/api/ai-settings', { cache: 'no-store' })
      if (!r.ok) throw new Error('接口設定讀取失敗')
      this.data = await r.json()
      this.dirty = false
      if (!(this.editing in this.data!.providers) && this.view === 'edit') this.view = 'list'
      this.render()
    } catch (e) {
      this.data = null
      this.status = String(e instanceof Error ? e.message : e)
      this.render()
    }
  }

  private show(view: 'main' | 'list' | 'edit', editing = this.editing) {
    this.view = view
    this.editing = editing
    this.render()
    this.panel.scrollTop = 0
    if (view === 'edit') void this.loadModels(editing)
  }

  private async loadModels(id: string, refresh = false) {
    if (this.loadingModels.has(id)) return
    this.loadingModels.add(id)
    try {
      this.modelInfo.set(id, await request(`/api/ai-settings/${encodeURIComponent(id)}/models?refresh=${refresh}`, { cache: 'no-store' }, '模型清單讀取失敗'))
    } catch (e) {
      this.modelInfo.set(id, { kind: this.data!.providers[id]?.kind, models: [], default_model: '', efforts: [], source: '',
        error: String(e instanceof Error ? e.message : e), recent: [] })
    } finally {
      this.loadingModels.delete(id)
      if (this.view === 'edit' && this.editing === id) this.render()
    }
  }

  private name(id: string) { return this.data?.providers[id]?.name ?? id }

  private render() {
    const view = this.view
    this.main.hidden = view !== 'main'
    this.root.hidden = view !== 'list' && view !== 'edit'
    this.back.hidden = view === 'main'
    this.title.textContent = view === 'main' ? '設定' : 'AI 接口'
    const summary = this.panel.querySelector<HTMLElement>('#ai-summary')!
    const activeProvider = this.data?.allow_character_switch
      ? this.data.character_providers[character.id] || this.data.default_provider : this.data?.default_provider
    summary.textContent = activeProvider ? this.name(activeProvider) : ''
    this.live.disabled = !this.data
    if (this.data) this.live.checked = this.data.live_greetings !== false
    if (view === 'main') return
    if (!this.data) {
      this.root.innerHTML = `<p class="panel-note">${esc(this.status || '正在讀取接口設定…')}</p>
        <button class="text-btn" id="ai-reload" type="button">重新讀取</button>`
      this.get('ai-reload').onclick = () => void this.load()
      return
    }
    if (view === 'list') this.renderList()
    else this.renderEdit()
    this.root.insertAdjacentHTML('beforeend', `<div class="ai-save-bar">
      <span id="ai-save-status" class="panel-note" role="status" aria-live="polite"></span>
      <button class="text-btn" id="ai-reload" type="button">還原</button>
      <button class="text-btn primary" id="ai-save" type="button">儲存</button></div>`)
    this.get('ai-save-status').textContent = this.dirty ? '有未儲存的變更' : this.status
    this.get('ai-save-status').classList.toggle('dirty', this.dirty)
    this.get<HTMLButtonElement>('ai-reload').disabled = !this.dirty
    this.get<HTMLButtonElement>('ai-save').disabled = !this.dirty
    this.get('ai-reload').onclick = () => { this.status = ''; void this.load() }
    this.get('ai-save').onclick = () => void this.save()
  }

  private get<T extends HTMLElement>(id: string) { return this.root.querySelector<T>(`#${id}`)! }

  private changed() {
    this.dirty = true
    this.status = ''
    const s = this.root.querySelector<HTMLElement>('#ai-save-status')
    if (s) { s.textContent = '有未儲存的變更'; s.classList.add('dirty') }
    this.root.querySelectorAll<HTMLButtonElement>('#ai-save, #ai-reload').forEach(b => { b.disabled = false })
  }

  private options(select: HTMLSelectElement, value: string, inherit = false) {
    if (inherit) select.add(new Option('沿用預設', ''))
    for (const [id, p] of Object.entries(this.data!.providers)) select.add(new Option(p.name, id))
    select.value = value
  }

  private state(p: Profile) {
    if (p.kind === 'openai-compatible') return p.has_api_key || p.no_auth ? ['ok', '已設定金鑰'] : ['warn', '未設定金鑰']
    if (!p.installed) return ['warn', '未安裝']
    if (p.kind !== 'claude' || p.signed_in == null) return ['ok', '已安裝']
    return p.signed_in ? ['ok', '已登入'] : ['warn', '登入過期']
  }

  private renderList() {
    const data = this.data!
    this.root.innerHTML = `
      <label class="ai-row">預設接口<select id="ai-default"></select></label>
      <label class="ai-row">一起聽的聊天<select id="ai-together"><option value="each">各自的接口（預設）</option><option value="host">主人的接口一次寫完（較快、較省）</option></select></label>
      <label class="check"><input id="ai-switch" type="checkbox">各人物使用不同接口</label>
      <div id="ai-assignments"></div>
      <h3>接口</h3>
      <ul class="ai-list" id="ai-list"></ul>
      <button class="text-btn" id="ai-add" type="button">＋ 新增相容 API</button>`
    const def = this.get<HTMLSelectElement>('ai-default')
    const together = this.get<HTMLSelectElement>('ai-together')
    together.value = data.together_mode || 'each'
    together.onchange = () => { data.together_mode = together.value as 'each' | 'host'; this.changed() }
    this.options(def, data.default_provider)
    def.onchange = () => { data.default_provider = def.value; this.changed() }
    const toggle = this.get<HTMLInputElement>('ai-switch')
    toggle.checked = data.allow_character_switch
    toggle.onchange = () => { data.allow_character_switch = toggle.checked; this.changed(); this.render() }
    const assignments = this.get('ai-assignments')
    assignments.hidden = !data.allow_character_switch
    for (const c of characters) {
      const label = document.createElement('label')
      label.className = 'ai-row'
      label.append(c.name)
      const select = document.createElement('select')
      this.options(select, data.character_providers[c.id] || '', true)
      select.onchange = () => {
        if (select.value) data.character_providers[c.id] = select.value
        else delete data.character_providers[c.id]
        this.changed()
      }
      label.append(select)
      assignments.append(label)
    }
    const list = this.get('ai-list')
    for (const [id, p] of Object.entries(data.providers)) {
      const [cls, text] = this.state(p)
      const li = document.createElement('li')
      li.innerHTML = `<button type="button" class="menu-row"><span>${esc(p.name)}</span>
        <small class="${cls}">${text}</small><span class="chev">›</span></button>`
      li.querySelector('button')!.onclick = () => this.show('edit', id)
      list.append(li)
    }
    this.get('ai-add').onclick = () => {
      let i = 1
      while (`custom-${i}` in data.providers) i++
      data.providers[`custom-${i}`] = { name: `自訂 API ${i}`, kind: 'openai-compatible' }
      this.changed()
      this.show('edit', `custom-${i}`)
    }
  }

  private renderEdit() {
    const data = this.data!
    const id = this.editing
    const p = data.providers[id]
    const api = p.kind === 'openai-compatible'
    const doc = DOCS[p.kind]
    const info = this.modelInfo.get(id)
    const catalog = info?.kind === p.kind ? info : undefined
    this.root.innerHTML = `
      <label class="ai-field">名稱<input id="ai-name" maxlength="100"></label>
      <label class="ai-field">連接方式<select id="ai-kind"></select></label>
      ${api ? `
        <label class="ai-field">API 網址<input id="ai-url" type="url" placeholder="https://服務網址/v1"></label>
        <label class="ai-field">API 金鑰<input id="ai-key" type="password" autocomplete="new-password"
          placeholder="${p.has_api_key ? '已設定，留空保留' : '尚未設定'}"></label>` : ''}
      ${catalog?.models.length ? '<label class="ai-field">選擇模型<select id="ai-model-choice"></select></label>' : ''}
      <label class="ai-field">模型 ID<input id="ai-model" list="ai-model-options" placeholder="${api ? '必填' : '留空使用下方顯示的預設'}"></label>
      <datalist id="ai-model-options"></datalist>
      <label class="ai-field">推理強度<select id="ai-effort"></select></label>
      <div id="ai-effective" class="ai-effective" role="status"></div>
      <details class="ai-more" ${this.advancedOpen ? 'open' : ''}>
        <summary>進階</summary>
        ${catalog?.models.length ? '<label class="ai-field">閒聊／跑團選擇模型<select id="ai-talk-model-choice"></select></label>' : ''}
        <label class="ai-field">閒聊／跑團模型<input id="ai-talk-model" list="ai-model-options" placeholder="留空沿用上方模型"></label>
        <label class="ai-field">閒聊／跑團推理強度<select id="ai-talk-effort"></select></label>
        <p id="ai-model-note" class="panel-note"></p>
        <button class="text-btn" id="ai-model-refresh" type="button">重新讀取模型資訊</button>
        <div id="ai-recent" class="panel-note"></div>
        ${api ? `
          <label class="ai-field">從環境變數讀取金鑰<input id="ai-key-env" placeholder="例如 DEEPSEEK_API_KEY"></label>
          <label class="check"><input id="ai-no-auth" type="checkbox">不需要金鑰</label>
          ${p.has_api_key ? '<label class="check"><input id="ai-clear-key" type="checkbox">清除已存金鑰</label>' : ''}`
        : '<label class="ai-field">執行檔路徑<input id="ai-command" placeholder="留空自動尋找"></label>'}
      </details>
      <p class="panel-note">${api ? '金鑰只保存在本機伺服器。更換網址需重新填寫金鑰。'
        : p.installed && p.signed_in === false ? LOGIN_AGAIN
        : `需先安裝並登入。${p.installed ? '' : '目前尚未找到執行檔。'}`}
        ${doc ? `<a href="${doc}" target="_blank" rel="noopener noreferrer">安裝說明</a>` : ''}</p>
      ${id.startsWith('custom-') ? '<button class="text-btn danger" id="ai-delete" type="button">刪除此接口</button>' : ''}`
    const kind = this.get<HTMLSelectElement>('ai-kind')
    for (const [k, n] of KINDS) kind.add(new Option(n, k))
    kind.value = p.kind
    kind.onchange = () => { p.kind = kind.value; p.reasoning_effort = ''; p.talk_reasoning_effort = ''; this.changed(); this.render() }
    const fields: [string, keyof Profile][] = [['ai-name', 'name'], ['ai-command', 'command'], ['ai-url', 'base_url'],
      ['ai-key', 'api_key'], ['ai-key-env', 'api_key_env'], ['ai-model', 'model'], ['ai-talk-model', 'talk_model']]
    for (const [fid, key] of fields) {
      const input = this.root.querySelector<HTMLInputElement>(`#${fid}`)
      if (!input) continue
      input.value = String(p[key] ?? '')
      input.oninput = () => {
        Object.assign(p, { [key]: input.value })
        this.changed()
        if (key === 'model' || key === 'talk_model') this.renderModelControls(p, catalog)
      }
    }
    this.root.querySelector<HTMLDetailsElement>('.ai-more')!.ontoggle = e => {
      this.advancedOpen = (e.currentTarget as HTMLDetailsElement).open
    }
    this.get('ai-model-refresh').onclick = () => void this.loadModels(id, true)
    this.get<HTMLButtonElement>('ai-model-refresh').disabled = this.loadingModels.has(id)
    this.renderModelControls(p, catalog)
    for (const [fid, key] of [['ai-clear-key', 'clear_api_key'], ['ai-no-auth', 'no_auth']] as const) {
      const input = this.root.querySelector<HTMLInputElement>(`#${fid}`)
      if (!input) continue
      input.checked = !!p[key]
      input.onchange = () => { p[key] = input.checked; this.changed() }
    }
    const del = this.root.querySelector<HTMLButtonElement>('#ai-delete')
    if (del) del.onclick = () => {
      delete data.providers[id]
      if (data.default_provider === id) data.default_provider = Object.keys(data.providers)[0]
      for (const map of [data.character_providers, data.conversation_providers])
        for (const [k, v] of Object.entries(map)) if (v === id) delete map[k]
      this.changed()
      this.show('list')
    }
  }

  private renderModelControls(p: Profile, info?: ModelInfo) {
    const models = info?.models ?? []
    const match = (model: string) => models.find(m => m.id === model || Object.values(m.variants ?? {}).includes(model))
    const version = (model: string) => { const v = match(model)?.version; return v ? `（${v} 版）` : '' }
    const datalist = this.get<HTMLDataListElement>('ai-model-options')
    datalist.replaceChildren(...models.map(m => new Option(m.name + version(m.id), m.id)))
    for (const [id, field, input, effortField] of [
      ['ai-model-choice', 'model', 'ai-model', 'reasoning_effort'],
      ['ai-talk-model-choice', 'talk_model', 'ai-talk-model', 'talk_reasoning_effort'],
    ] as const) {
      const choice = this.root.querySelector<HTMLSelectElement>(`#${id}`)
      if (!choice) continue
      choice.replaceChildren(new Option(field === 'talk_model' ? '沿用上方模型'
        : p.kind === 'openai-compatible' ? '尚未選擇'
        : info?.default_model ? `工具預設（${info.default_model}）` : '工具預設', ''),
        ...models.map(m => new Option(`${m.name}${version(m.id)} · ${m.id}`, m.id)), new Option('手動指定模型 ID', '__custom__'))
      choice.value = !p[field] ? '' : match(p[field]!)?.id || '__custom__'
      choice.onchange = () => {
        if (choice.value === '__custom__') { this.get<HTMLInputElement>(input).focus(); return }
        p[field] = choice.value
        this.get<HTMLInputElement>(input).value = p[field]!
        const selected = match(choice.value || (field === 'talk_model' ? p.model : '') || info?.default_model || '')
        if (p.kind === 'antigravity' && selected && p[effortField] && !selected.efforts.includes(p[effortField]!)) p[effortField] = ''
        this.changed()
        this.renderModelControls(p, info)
      }
    }
    const baseModel = p.model || info?.default_model || ''
    const talkModel = p.talk_model || baseModel
    const fallback = p.kind === 'codex' ? ['low', 'medium', 'high', 'xhigh', 'max', 'ultra']
      : p.kind === 'claude' ? ['low', 'medium', 'high', 'max']
      : p.kind === 'antigravity' ? ['low', 'medium', 'high', 'xhigh', 'max']
      : p.kind === 'grok-build' ? ['low', 'medium', 'high']
      : p.kind === 'openai-compatible' ? ['none', 'minimal', 'low', 'medium', 'high', 'xhigh'] : []
    for (const [id, field, model] of [['ai-effort', 'reasoning_effort', baseModel], ['ai-talk-effort', 'talk_reasoning_effort', talkModel]] as const) {
      const select = this.get<HTMLSelectElement>(id)
      const supported = match(model)?.efforts ?? info?.efforts ?? fallback
      const row = match(model)
      const defaultEffort = Object.entries(row?.variants ?? {}).find(([, id]) => id === model)?.[0] || row?.default_effort || ''
      const defaultText = field === 'talk_reasoning_effort' ? '沿用上方推理強度／模型預設'
        : row && !supported.length ? '此模型不支援調整' : defaultEffort ? `模型預設 · ${effortName(defaultEffort)}` : '工具／模型預設'
      select.replaceChildren(new Option(defaultText, ''), ...supported.map(e => new Option(effortName(e), e)))
      if (p[field] && !supported.includes(p[field]!)) select.add(new Option(`${p[field]}（請確認此模型支援）`, p[field]))
      select.value = p[field] || ''
      select.disabled = p.kind === 'antigravity' && !!row && !supported.length && !p[field]
      select.onchange = () => {
        p[field] = select.value
        if (p.kind === 'antigravity' && row?.variants && model !== row.id) {
          const modelField = field === 'reasoning_effort' ? 'model' : 'talk_model'
          p[modelField] = row.id
          this.get<HTMLInputElement>(modelField === 'model' ? 'ai-model' : 'ai-talk-model').value = row.id
        }
        this.changed()
        this.renderModelControls(p, info)
      }
    }
    const effective = (model: string, effort: string | undefined, talk = false) => {
      const row = match(model)
      if (p.kind === 'antigravity' && row) {
        const fixed = Object.entries(row.variants ?? {}).find(([, id]) => id === model)?.[0] || ''
        if (talk && p.talk_model && !p.talk_reasoning_effort && (!row.efforts.includes(effort || '') || (fixed && effort !== fixed))) effort = ''
        effort = effort || fixed || row.default_effort
        const invalid = effort && (!row.efforts.includes(effort) || (fixed && effort !== fixed))
        return `${row.variants?.[effort || ''] || model} · ${!row.efforts.length && !effort ? '強度不可調' : effortName(effort || '')}${invalid ? '（強度不相容，請調整）' : ''}`
      }
      return `${model ? model + version(model) : '工具預設（尚未回報模型名稱）'} · ${effortName(effort || row?.default_effort || '')}`
    }
    this.get('ai-effective').replaceChildren(...[
      `點故事：${effective(baseModel, p.reasoning_effort)}`,
      `閒聊／跑團：${effective(talkModel, p.talk_reasoning_effort || p.reasoning_effort, true)}`,
    ].map(text => { const line = document.createElement('p'); line.textContent = text; return line }))
    this.get('ai-model-note').textContent = info?.error || (p.kind === 'openai-compatible' ? '只有支援 reasoning_effort 的 API／模型可使用此選項；不支援時請選預設。'
      : info?.source ? `模型資訊來源：${info.source.startsWith('Codex') ? 'Codex CLI' : info.source}。儲存後，下一則訊息採用上方設定。`
      : this.loadingModels.has(this.editing) ? '正在讀取模型資訊…' : '工具尚未回報預設值，可手動指定模型與推理強度。')
    const recent = this.get('ai-recent')
    recent.replaceChildren(...(info?.recent ?? []).map(r => {
      const line = document.createElement('p')
      const who = characters.find(c => c.id === r.character)?.name || r.character
      const mode = ({story: '點故事', talk: '閒聊', trpg: '跑團'} as Record<string, string>)[r.mode] || r.mode
      line.textContent = `最近呼叫 · ${who}／${mode}：${r.reported_model || r.model || '工具未回報模型'} · ${effortName(r.reasoning_effort)}`
      return line
    }))
  }

  /** The switch on the first page saves the moment it is flipped, apart from the provider edits. */
  private async saveLive() {
    const value = this.live.checked
    this.live.disabled = true
    try {
      const result = await request<object>('/api/ai-settings/live-greetings', jsonBody({ value }, 'PUT'), '儲存失敗')
      if (this.data) Object.assign(this.data, result)
      this.liveNote.textContent = this.liveHint
    } catch (e) {
      this.live.checked = !value
      this.liveNote.textContent = `沒有存成功：${e instanceof Error ? e.message : e}`
    } finally {
      this.live.disabled = !this.data
    }
  }

  private async save() {
    const button = this.get<HTMLButtonElement>('ai-save')
    button.disabled = true
    // The chat no longer offers per-conversation overrides, so drop any left from older versions.
    const body = { ...this.data!, conversation_providers: {} }
    try {
      this.data = await request('/api/ai-settings', jsonBody(body, 'PUT'), '儲存失敗')
      this.dirty = false
      this.status = '已儲存，下一則訊息生效。'
      this.render()
    } catch (e) {
      this.status = String(e instanceof Error ? e.message : e)
      const s = this.get('ai-save-status')
      s.textContent = this.status
      s.classList.remove('dirty')
      button.disabled = false
    }
  }
}
