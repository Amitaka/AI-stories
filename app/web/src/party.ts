import { AutoTrpg } from './autotrpg'
import { textButton } from './dom'
import { attachMic, cancelMic } from './mic'

export class PartyTrpg extends AutoTrpg {
  get isParty() { return true }

  async act(text: string) { await this.move('act', { text }) }
  async pass() { await this.move('pass') }
  /** Talk it over with the guest first; she answers and the turn is still the listener's. */
  async ask(text: string) { await this.move('ask', { text }) }
  async roll() { await this.move('roll') }

  private async move(action: string, body?: object) {
    await this.takeAndPlay(action, body, this.lines.length)
  }
}

/** Only mounts input once playback has reached the waiting seat; never while reading old lines. */
export function partyTurn(root: HTMLElement, game: PartyTrpg, visible: boolean) {
  const state = game.table
  const ready = visible && state?.status === 'waiting' && game.position >= game.lines.length
    && ['user', 'rolls', 'conversation'].includes(state.stage)
  root.hidden = !visible || !state
  if (!visible || !state) return
  const stats = [state.sheet, state.user_sheet].filter(Boolean).map(s => `${s!.name} HP ${s!.hp}/${s!.hp_max}・SAN ${s!.san}/${s!.san_max}`).join('　')
  const choices = state.stage === 'user' || state.stage === 'conversation' ? state.choices ?? [] : []
  const asks = state.stage === 'user' ? state.asks_left ?? 0 : 0
  const key = `${state.id}|${state.stage}|${state.status}|${stats}|${ready}|${asks}|${choices.join('|')}`
  if (root.dataset.state === key) return
  root.dataset.state = key
  root.replaceChildren()
  const hp = document.createElement('p')
  hp.textContent = stats
  root.append(hp)
  if (state.stage === 'conversation') {
    const fates = document.createElement('p')
    fates.textContent = `${state.sheet?.name ?? '客人'}：${state.fates?.guest ?? ''}；${state.user_sheet?.name ?? '你'}：${state.fates?.user ?? ''}`
    root.append(fates)
  }
  if (!ready) return
  const form = document.createElement('form')
  const input = document.createElement('textarea')
  input.placeholder = state.stage === 'conversation' ? '想聊這一團的什麼？' : '你的探索者要做什麼？'
  input.maxLength = 2000
  const note = document.createElement('p')
  let sending = false
  const send = async (run: () => Promise<void>) => {
    if (sending) return
    sending = true
    for (const b of actions) b.disabled = true
    try { await run() }
    catch (e) {
      sending = false
      note.textContent = (e as Error).message
      for (const b of actions) b.disabled = false
    }
  }
  const row = document.createElement('div')
  row.className = 'mic-row'
  row.append(input)
  form.append(row)
  // Talking it over first: the same box, but what is typed goes to the guest instead of being
  // the action. Pressing the button with words already typed asks her at once; pressing it
  // empty switches the box over, so it works whichever comes first.
  let consulting = false
  const action = input.placeholder
  form.onsubmit = (e) => {
    e.preventDefault()
    if (input.value.trim()) void send(() => consulting ? game.ask(input.value) : game.act(input.value))
  }
  form.onkeydown = e => e.stopPropagation()
  const submit = textButton(form, '送出', true, () => form.requestSubmit())
  if (asks) {
    const consult = textButton(form, '先跟她商量', false, () => {
      if (!consulting && input.value.trim()) return void send(() => game.ask(input.value))
      cancelMic(input)
      consulting = !consulting
      form.classList.toggle('consulting', consulting)
      input.placeholder = consulting ? '想跟她商量什麼？' : action
      submit.textContent = consulting ? '問她' : '送出'
      consult.textContent = consulting ? '不商量了' : '先跟她商量'
      note.textContent = consulting ? `寫好按「問她」。她回你以後還是輪到你，這不算你的行動（這一輪還能商量 ${asks} 次）。` : ''
      input.focus()
    })
    consult.classList.add('party-consult')
    consult.title = `先問問她的想法，她回你以後還是輪到你（這一輪還能商量 ${asks} 次）`
  }
  if (state.stage !== 'conversation') textButton(form, '這一輪先看著', false, () => void send(() => game.pass()))
  if (state.pending) textButton(form, `🎲 ${state.pending.label}（${state.pending.target}）`, false, () => void send(() => game.roll()))
  // Her suggestions sit in the same row: one press sends it as this turn's action, or, once the
  // game is over, as the next thing to talk about.
  for (const choice of choices) textButton(form, choice, false, () => void send(() => game.act(choice))).classList.add('party-choice')
  const actions = form.querySelectorAll('button')
  for (const button of actions) button.type = 'button'
  attachMic(input, { blockedBy: submit })
  form.append(note)
  root.append(form)
}
