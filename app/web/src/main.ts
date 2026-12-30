import { DISCUSS_TEXT, finishDiscussion, openDiscussion } from './discuss'
import { character, characterPrefix, characters } from './character'
import type { Line, PlayerState, StoryData } from './player'
import { AudioMix } from './audio'
import { AMBIENTS, ambientById } from './ambient'
import { Backlog } from './backlog'
import { PairLog } from './pairlog'
import type { PairPast } from './pairlog'
import type { ChatMode } from './chat'
import { VOICED_MODES } from './chat'
import type { SpokenLine } from './talk'
import { ChatPanel } from './chat'
import { chatThumbnail } from './chat-image'
import { FigureView, figureUrl } from './figure'
import { MusicPanel } from './music-panel'
import { isNovel, Player, reportHeard, resumeAt } from './player'
import { CharacterStage } from './stage'
import { TalkVoice } from './talk'
import type { Script } from './hans'
import { currentScript, setScript, zh } from './hans'
import './style.css'
import { AISettings, LOGIN_AGAIN } from './ai-settings'
import { Together } from './together'
import { PartyTrpg, partyTurn } from './party'
import { TrioTrpg } from './trio'
import type { PairHooks } from './pairplay'
import { AutoTrpg, AutoTrpgPanel, extendButtons, foesAt, tableThinking } from './autotrpg'
import type { TableState } from './autotrpg'
import { TableLog, TrpgPanel } from './trpg'
import { Interject } from './interject'
import { attachMic, initMicSettings, micActive } from './mic'
import { Desk } from './cowrite'
import { beforeResult, DiceTray, parseRoll } from './dice'
import type { Activity } from './activity'
import { LOCKED, modeRules, sit } from './activity'

import { chapterBook, initChapters, renderChapters, setChapterBook, updateChapterHighlight, updateChapterTools } from './chapters'
import { $, textButton } from './dom'
import { closePanels, togglePanel } from './panels'
import type { RoomTime } from './settings'
import { saveSettings, settings } from './settings'
import './window-size'
import { askAboutBook, askForBook, canContinue, hasMore, initShelf, moreLabel, openLibrary, refreshStories, renderShelfPane, requestMore, sendRequest, shelfTab, startChat } from './shelf'

const aiSettings = new AISettings()

const stage = new CharacterStage($<HTMLCanvasElement>('#character'))
let mix: AudioMix
let player: Player
let together: Together | undefined
let autoTrpg: AutoTrpg | undefined
let autoPanel: AutoTrpgPanel | undefined
let trio: TrioTrpg | undefined
let trioPanel: AutoTrpgPanel | undefined
let party: PartyTrpg | undefined
let partyPanel: AutoTrpgPanel | undefined
const partyInput = document.createElement('div')
partyInput.id = 'party-turn'
partyInput.hidden = true
document.querySelector('#box')!.append(partyInput)
/** The table being listened to right now. */
const activePair = () => party?.active ? party : trio?.active ? trio : autoTrpg?.active ? autoTrpg : undefined
const pairActive = () => !!activePair()
function stopPairs() {
  autoTrpg?.interrupt()
  party?.interrupt()
  void trio?.release()
  partyInput.hidden = true
}
/** The pair last heard in the box: its lines can still be read back once the listening has stopped. */
let lastPair: AutoTrpg | undefined
const panelFor = (game?: AutoTrpg) => game?.isTrio ? trioPanel : game?.isParty ? partyPanel : autoPanel
const tableKey = (game?: AutoTrpg) => `${game?.isTrio ? 'trio:' : game?.isParty ? 'party:' : ''}${game?.state?.id ?? ''}`
const trioNames = (game: AutoTrpg) => `${character.name}、${game.guest?.name ?? '客人'}和${game.second?.name ?? '第二位玩家'}`
const trioStats = (state?: TableState | null) => [state?.sheet, state?.second_sheet].flatMap(s =>
  s ? [`${s.name} HP ${s.hp}/${s.hp_max}・SAN ${s.san}/${s.san_max}`] : []).join('　')
/** Who is talking in a pair: she lights up, and the one listening relaxes to neutral rather than
 *  holding her last face through the other's turn. */
function pairSpeaking(id: string, emotion?: string) {
  together?.setSpeaker(id, emotion)
  if (id !== character.id)
    stage.setEmotion('neutral')
  else if (emotion)
    stage.setEmotion(emotion)
}
let trpgPanel: TrpgPanel | undefined
let tableLog: TableLog | undefined

let talk: TalkVoice | undefined
/** The chat her voice is answering in; an answer to an interjection counts as 閒聊. */
let talkMode: ChatMode = 'talk'
let interject: Interject | undefined
/** 一起寫故事: the writing desk. Her voice there is her chat voice. */
const desk = new Desk($('#desk'), {
  speak: (lines, title) => {
    // A guest asked alongside her speaks in her own voice, kept with her own recordings.
    speak(lines.map(l => l.speaker && l.speaker !== character.id ? { ...l, url: `/c/${l.speaker}/api/voice/${l.key}` } : l), 'talk')
    $('#story-part').textContent = `《${title}》`
  },
  guest: () => together?.settled,
  quiet: () => quietTalk(),
  hold: on => on ? talk?.pause() : talk?.resume(),
  note: text => say(text),
  tell: text => void askForBook(text),
  seated: (on) => {
    if (on) {
      sit('cowrite')
      chat.toggle(false)
      closePanels()
      $('#story-part').textContent = '寫故事'
      syncActivity()
    }
    else {
      leaveSeat()
    }
  },
})
$('#dock-cowrite').onclick = () => void desk.enter()

// ---- 防誤觸 ---------------------------------------------------------------------------------
// What the room is doing decides which tabs and entry points can be used (see activity.ts).

/** The three-person table waiting for the listener was left: it no longer holds the room. */
let partyLeft = false
/** The two characters' game is what the room is doing: being heard, or the three-person table
 *  waiting for the listener's move with the guest still in the room. */
function pairHeard() {
  return pairActive() || (!partyLeft && !!party?.onStage && lastPair === party && party.state?.status === 'waiting')
}
function activity(): Activity {
  if (pairHeard())
    return 'trpg'
  if (player?.story && player.state !== 'ended')
    return 'listening'
  return settings.seat || 'idle'
}

function storyPlaying() {
  return !!player?.story && !player.paused && ['loading', 'speaking', 'gap'].includes(player.state)
}

/** The character answering out loud in 閒聊 takes over from a playing story: it pauses. */
function speak(lines: SpokenLine[], mode: ChatMode, replay = false) {
  stopPairs()
  together?.skip()
  together?.setSpeaker()
  if (!talk)
    return
  if (storyPlaying())
    player.togglePause()
  // Her chat voice takes over the box, so the story history rolls up (the story stays paused).
  backlog?.hide()
  closePairLog()
  pausedForHistory = false
  $('#story-part').textContent = mode === 'discuss' ? `《${chat.info('discuss').title ?? ''}》` : mode === 'trpg' ? (chat.game?.title ? `《${chat.game.title}》` : '') : `與${character.name}閒聊`
  talkMode = mode
  replay ? talk.replay(lines) : talk.say(lines)
}

/** The story controls hand the voice back to the story. */
function quietTalk() {
  talk?.stop()
}

const chat = new ChatPanel({
  spoke(text, emotion) {
    // While a story plays or she is talking, those own the face and the subtitle box; the reply
    // then shows in the dock instead.
    if (storyPlaying() || talk?.active)
      return false
    if (emotion)
      stage.setEmotion(emotion)
    say(text)
    return true
  },
  voiced(lines, mode) {
    speak(lines, mode)
  },
  userSaid(text, mode, imageUrl) {
    // A move at the table: the book that was being read goes back on the shelf first.
    if (mode === 'trpg')
      putAwayBook()
    const roll = mode === 'trpg' ? parseRoll(text) : null
    if (roll)
      dice.roll(roll)
    // In the box, like a visual novel: your line stays up while she thinks of an answer.
    if (!chat.docked || storyPlaying())
      return
    talk?.stop()
    say(text, '', '你')
    if (imageUrl) zhEl.append(chatThumbnail(imageUrl))
    if (roll)
      shown = diceLine(text)
  },
  replay(lines) {
    speak(lines, chat.mode, true)
  },
  storyChanged(id) {
    if (!$('#panel-library').hidden && shelfTab === 'story')
      refreshStories()
    // A part of the open book may have been rewritten under the lines being told.
    if (player?.story?.id === id)
      void player.reload()
  },
  play(id) {
    void playStory(id)
  },
  trpgSetup() {
    // 開新的一團 is a step away from this table: the shelf where games are set up opens for it.
    leaveSeat()
    openLibrary('trpg')
  },
  rules(writing) {
    return modeRules(activity(), pairHeard(), writing)
  },
  cleared(mode) {
    // 收掉這一團 from anywhere: the table is empty, so nobody is sitting at it.
    if (mode === 'trpg' && settings.seat === 'trpg')
      leaveSeat()
  },
  lookBack() {
    tableLog?.open ? closeHistory() : openHistory()
  },
  changed() {
    // While a three-person game is in the box, 跑團 means that game: the dock would show the solo
    // table's sheet and input instead, so its tab goes back to the game's own turn.
    if (chat.docked && chat.mode === 'trpg' && party?.state && (party.active || lastPair === party)) {
      chat.setMode('talk')
      chat.toggle(false)
      return
    }
    settings.chatMode = chat.mode
    saveSettings()
    // The chat scroll-back follows the conversation: new lines appear, another mode's lines
    // replace it, and it rolls up with the dock.
    renderTable()
    if (tableLog?.open)
      chat.docked && VOICED_MODES.includes(chat.mode) && chat.transcript().length ? tableLog.sync() : tableLog.hide()
    if (!$('#panel-library').hidden && shelfTab !== 'story')
      renderShelfPane(shelfTab)
    const busy = chat.info('story').busy
    for (const b of document.querySelectorAll<HTMLButtonElement>('#panel-library .more-btn'))
      b.disabled = busy
    updateChapterTools()
    syncActivity()
  },
}, settings.chatMode)
initChapters({
  player: () => player,
  playStory,
  writing: () => chat.info('story').busy,
  ask: askAboutBook,
  locked: () => { const act = activity(); return act === 'idle' ? '' : LOCKED[act].tip },
})
trpgPanel = new TrpgPanel($('#trpg-card'), chat, () => {
  putAwayBook()
  sit('trpg')
  startChat('trpg')
})
tableLog = new TableLog($('#box'), () => ({ key: chat.mode, entries: chat.transcript() }), (line) => {
  if (!storyPlaying())
    talk?.replay([line])
})
initShelf({
  chat,
  player: () => player,
  trpgPanel: () => trpgPanel,
  autoPanel: () => autoPanel,
  trioPanel: () => trioPanel,
  partyPanel: () => partyPanel,
  playStory,
  startDiscuss,
  closeStory,
  shelveStory,
  forgetStory,
  openDesk: (work) => {
    togglePanel('#panel-library', false)
    void desk.enter(work)
  },
})

// ---- subtitles ----------------------------------------------------------------------------
const box = $('#box')
const jaEl = $('#ja')
const zhEl = $('#zh')
const hint = $('#hint')
const nextMark = $('#next-mark')
const figure = new FigureView($('#figure') as HTMLButtonElement)
/** The line in the subtitle box and how much of it has been spoken (story line or chat reply). */
let shown: { ja: string, zh: string, progress: () => number } | undefined

const dice = new DiceTray(box, () => mix && { ctx: mix.ctx, out: mix.sfx })
/** A dice result in the box: the number and the verdict stay covered until the dice stop. */
function diceLine(text: string): NonNullable<typeof shown> {
  const open = beforeResult(text).length / text.length
  return { ja: '', zh: text, progress: () => dice.settled ? 1 : open }
}

function renderText(el: HTMLElement, text: string, fraction: number) {
  const n = Math.round(text.length * fraction)
  el.innerHTML = ''
  el.append(text.slice(0, n))
  if (n < text.length) {
    const rest = document.createElement('span')
    rest.className = 'rest'
    rest.textContent = text.slice(n)
    el.append(rest)
  }
}

/** Who is talking in the box: the character, or the listener's own line in 閒聊. */
function speaker(name: string, id?: string) {
  const tag = $('#name')
  tag.textContent = name
  const who = characters.find(c => id ? c.id === id : c.name === name)
  tag.classList.toggle('you', !who)
  tag.style.background = who ? `linear-gradient(135deg, ${who.accent}, color-mix(in srgb, ${who.accent}, white 35%))` : ''
}

function say(zh: string, ja = '', who = character.name) {
  shown = undefined
  zhEl.classList.remove('recap')
  speaker(who)
  zhEl.textContent = zh
  jaEl.textContent = ja
}

function showLine(line: Line, story: StoryData, card = true) {
  zhEl.classList.remove('together-thinking')
  together?.setSpeaker()
  speaker(character.name)
  // Instant mode shows the whole line as soon as its voice is ready.
  shown = { ja: line.ja, zh: line.zh, progress: () => settings.typewriter ? player.spoken() : player.state === 'loading' ? 0 : 1 }
  if (line.heading && card) {
    const el = $('#part-card')
    el.hidden = false
    el.querySelector('.ja')!.textContent = line.heading.ja
    el.querySelector('.zh')!.textContent = line.heading.zh
    // Restart the fade animation.
    el.style.animation = 'none'
    void el.offsetWidth
    el.style.animation = ''
  }
  figure.show(line.figure ? characterPrefix + figureUrl(story.id, line.figure) : '')
  const part = [...story.parts].reverse().find(p => p.start <= line.index)
  $('#story-part').textContent = part ? part.zh : ''
  updateChapterHighlight()
  if (backlog?.open)
    backlog.sync()
}

function showTalkLine(line: SpokenLine) {
  // A guest who is listening along answers a remark made mid-story in her own voice.
  const who = characters.find(c => c.id === line.speaker) ?? character
  speaker(who.name, who.id)
  if (together?.guest)
    together.setSpeaker(who.id, line.emotion)
  stage.setEmotion(who.id === character.id ? line.emotion : 'neutral')
  nextMark.hidden = true
  hint.textContent = ''
  shown = {
    ja: line.ja,
    zh: line.zh,
    progress: () => !talk || talk.current !== line ? 1 : settings.typewriter ? talk.spoken() : talk.state === 'loading' ? 0 : 1,
  }
}

function onState(state: PlayerState, paused: boolean) {
  if (state === 'idle' || state === 'ended')
    figure.show()
  together?.update()
  if (together?.active || pairActive()) {
    interject?.sync()
    syncActivity()
    return
  }
  zhEl.classList.remove('together-thinking')
  $('#btn-play').classList.toggle('paused', paused || state === 'idle' || state === 'ended')
  nextMark.hidden = state !== 'waiting'
  hint.textContent = talk?.active ? '' : state === 'loading' ? `${character.name}正在準備這一句…` : paused ? (backlog?.open ? '暫停中' : '暫停中 · 滾輪往上可以回顧') : ''
  if (!paused)
    pausedForHistory = false
  backlog?.update()
  interject?.sync()
  syncActivity()
}

function tick() {
  if (player) {
    const mouth = mix.mouthOpen()
    stage.mouth = together?.frame(mouth) ?? mouth
    if (shown) {
      zhEl.classList.remove('recap')
      const f = shown.progress()
      // Convert the whole line first so the spoken/unspoken split stays put while it types.
      renderText(zhEl, zh(shown.zh), f)
      renderText(jaEl, shown.ja, f)
    }
  }
  requestAnimationFrame(tick)
}

// ---- ending -------------------------------------------------------------------------------

function showEnding(story: StoryData) {
  const el = $('#ending')
  const line = el.querySelector('.ending-line')!
  const actions = el.querySelector('.ending-actions')!
  const note = el.querySelector('.ending-note')!
  actions.innerHTML = ''
  note.textContent = ''
  const fromNovel = isNovel(story.kind)
  const more = hasMore(story)
  const finishedBook = story.kind === 'relay'
  const ending = character.ending
  const button = (label: string, primary: boolean, fn: () => void) => textButton(actions, label, primary, fn)
  line.textContent = fromNovel ? (more ? ending.novel_more : ending.novel_done)
    : ending.original
  if (canContinue(story)) {
    button(fromNovel ? '繼續聽後續' : moreLabel(story), true, async () => {
      el.hidden = true
      await requestMore(story, true)
    })
  }
  // With a guest in the room the button says what it does: she is seen off first (startDiscuss).
  const guest = together?.settled
  if (!finishedBook)
    button(guest ? `先請${guest.name}回去再聊` : DISCUSS_TEXT.ending, false, () => void startDiscuss(story.id))
  button('換別的故事', !more && fromNovel, async () => {
    await sendRequest(story.id, 'other')
    el.hidden = true
    // A different story is a fresh start: she picks without the finished book's conversation.
    if (chat.info('story').turns > 0)
      await chat.reset('story')
    chat.show('story')
    void chat.send(`《${story.title}》聽完了，想換別的故事，推薦幾個吧`, 'story')
  })
  button('從頭再聽一次', false, () => {
    el.hidden = true
    void player.open(story.id, 0)
  })
  el.dataset.book = story.id
  el.hidden = false
}

/** × or Esc on the card. Closing the one shown for a finished book puts that book back on the
 *  shelf; the cards of a table (picks, sheet, ending) just close. */
function dismissEnding() {
  const el = $('#ending')
  const book = el.hidden ? undefined : el.dataset.book
  el.hidden = true
  if (book && player?.story?.id === book && player.state === 'ended')
    shelveStory()
}
$('#ending .ending-close').addEventListener('click', dismissEnding)

// ---- story history (scroll back in the subtitle box) --------------------------------------
// Wheel up over the room unrolls the lines already told; wheel down past the newest line, Esc,
// 回到現在, or a click on the room rolls it back to the current line. Opening it pauses a playing
// story (reading back and replaying need quiet); closing resumes only if it was the one to pause.

let backlog: Backlog | undefined
let pausedForHistory = false
/** The voiced chats have their own scroll-back in the same place: what the two of you said. */
function tableReady() {
  return !!tableLog && chat.docked && VOICED_MODES.includes(chat.mode) && !storyPlaying() && !pairActive()
    && !together?.active && chat.transcript().length > 0
}
/** An AI 跑團 has its own too: every line the two have said, up to the one in the box. */
let pairLog: PairLog | undefined
let pausedForPair = false
function pairPast(): PairPast | undefined {
  const pair = activePair() ?? lastPair
  if (!pair?.state || (!pair.active && (player?.story || talk?.active)))
    return undefined
  return {
    key: pair.state.id,
    // Once the listening has stopped, the line it stopped on is part of what was said.
    lines: pair.lines.slice(0, pair.position + (pair.active ? 0 : 1)),
    heads: pair.heads(),
    clip: line => pair.clipUrl(line),
    quiet: !pair.active || pair.paused,
  }
}
function pairReady() {
  return !!pairLog && !!pairPast()?.lines.length
}
/** Rolls the pair's scroll-back up; the playback it paused goes on. */
function closePairLog() {
  if (!pairLog?.open)
    return
  pairLog.hide()
  const pair = activePair()
  if (pausedForPair && pair?.paused)
    pair.controls('pause')
  pausedForPair = false
}
function openHistory() {
  if (tableLog?.open)
    return
  if (tableReady()) {
    backlog?.hide()
    closePairLog()
    tableLog!.show()
    return
  }
  if (pairLog?.open)
    return
  if (pairReady()) {
    backlog?.hide()
    // Reading back and hearing a line again need quiet, like a story's.
    const pair = activePair()
    if (pair && !pair.paused) {
      pair.controls('pause')
      pausedForPair = true
    }
    pairLog!.show()
    return
  }
  if (!backlog || !player?.story || talk?.active || pairActive() || backlog.open)
    return
  if (together?.active && !together.isPaused) {
    together.controls('pause')
    pausedForHistory = true
  }
  else if (!together?.active && storyPlaying()) {
    player.togglePause()
    pausedForHistory = true
  }
  backlog.show()
  onState(player.state, player.paused)
}
function closeHistory() {
  if (tableLog?.open) {
    tableLog.hide()
    return
  }
  if (pairLog?.open) {
    closePairLog()
    return
  }
  if (!backlog?.open)
    return
  backlog.hide()
  if (pausedForHistory && player?.paused) {
    if (together?.active) together.controls('pause')
    else player.togglePause()
  }
  pausedForHistory = false
  onState(player.state, player.paused)
}
$('#history .now').addEventListener('click', closeHistory)
/** The scroll-back that is unrolled right now, the table's or the story's. */
function scrollback() {
  return tableLog?.open ? tableLog : pairLog?.open ? pairLog : backlog?.open ? backlog : undefined
}

/** Wheel deltas in pixels, whatever unit the device reports. */
const wheelPx = (e: WheelEvent) => e.deltaY * (e.deltaMode === 1 ? 32 : e.deltaMode === 2 ? 400 : 1)
document.addEventListener('wheel', (e) => {
  const view = scrollback() ?? (tableReady() ? tableLog : pairReady() ? pairLog : backlog)
  if (e.ctrlKey || !view || (view === backlog && (!player?.story || talk?.active || pairActive())))
    return
  // Panels, the chat, the chat dock and dialogs (the 角色書) scroll on their own.
  if ((e.target as HTMLElement).closest('.panel, #panel-chat, #talk-dock, #party-turn, #zh.recap, #ending, #splash, dialog'))
    return
  const dy = wheelPx(e)
  if (!view.open) {
    if (dy < 0) {
      e.preventDefault()
      openHistory()
    }
    return
  }
  if (dy > 0 && view.atBottom) {
    e.preventDefault()
    closeHistory()
  }
  else if (!(e.target as HTMLElement).closest('#history ol')) {
    // Over the room or the current line: scroll the history as if the pointer were on it, and
    // fast-forward when heading back down, so a few notches return to the present.
    e.preventDefault()
    view.scroll(dy > 0 ? dy * 4 : dy)
  }
}, { passive: false })

// A click anywhere outside an open side panel closes it. The control bar and the chat are left
// out: their own buttons toggle panels, and chatting should not dismiss the shelf. A click on the
// room (not the box or the controls) also rolls the story history back up.
document.addEventListener('pointerdown', (e) => {
  const target = e.target as HTMLElement
  if (!target.closest('#box, #controls, .panel, #panel-chat, #ending, #splash, dialog'))
    closeHistory()
  if (target.closest('.panel, #controls, #now-playing, #panel-chat, #ending, #splash'))
    return
  closePanels()
})

/** Counts the times 聊書 was asked for, so only the latest one opens after a guest has left. */
let discussAsked = 0

async function startDiscuss(id: string) {
  const asked = ++discussAsked
  if (together?.visiting) {
    // 聊書 is between the two of you, and a guest sitting silently behind it would be odd: she is
    // seen off first, and the talk starts once she has gone.
    const book = player.story?.id
    $('#ending').hidden = true
    closePanels()
    await together.sendHome()
    // Something else took the room while she said goodbye: leave it be.
    if (asked !== discussAsked || together.visiting || player.story?.id !== book || storyPlaying() || pairActive()
        || !$('#ending').hidden)
      return
  }
  // Take the voice before opening: preparation may last longer than the current sentence.
  if (storyPlaying()) player.togglePause()
  stopPairs()
  together?.skip()
  quietTalk()
  $('#ending').hidden = true
  closePanels()
  // 聊書 has the room to itself: the finished book in the player goes back on the shelf.
  putAwayBook()
  discussOpening = true
  sit('discuss')
  chat.show('discuss')
  try {
    await openDiscussion(id)
    chat.show('discuss')
  }
  catch (e) {
    // Nothing was opened: there is no conversation to sit at.
    discussOpening = false
    leaveSeat()
    say(e instanceof Error ? e.message : DISCUSS_TEXT.failure)
    return
  }
  // The next answer from the server names the book.
  setTimeout(() => { discussOpening = false; syncActivity() }, 5000)
}

/** The deleted book may be the one open in the player, or the one it reopens on start-up. */
function forgetStory(id: string) {
  if (chapterBook?.id === id) {
    setChapterBook(null)
    if (!$('#panel-chapters').hidden)
      togglePanel('#panel-chapters', false)
  }
  if (settings.lastStory === id) {
    settings.lastStory = ''
    saveSettings()
  }
  if (player?.story?.id === id)
    closeStory()
}

/** Puts the open book away: the room goes back to waiting. */
function closeStory() {
  player.stop()
  $('#ending').hidden = true
  $('#story-title').textContent = `${character.name}說故事`
  $('#story-part').textContent = ''
  renderChapters()
  syncActivity()
}

/** 跑團 takes the room: the open book goes back on the shelf (where it was is kept there), and
 *  the player no longer reopens it on its own the next time it starts. */
function putAwayBook() {
  if (settings.lastStory) {
    settings.lastStory = ''
    saveSettings()
  }
  if (player?.story) {
    together?.skip()
    backlog?.hide()
    pausedForHistory = false
    closeStory()
  }
  renderTable()
}

/** 放回書架 from the shelf: the book goes back and she asks what to read next, as on a start
 *  with no book open. */
function shelveStory() {
  if (!player?.story)
    return
  putAwayBook()
  stage.setEmotion('neutral')
  say(...HELLO[dayPart()])
}

// Switching to another character leaves whatever the room is doing, as its own way out would: the
// book goes back on the shelf, 聊書 is wrapped up, a table is left where it stands. The room is
// waiting for a story the next time it is come back to.
document.addEventListener('character-switch', () => {
  if (settings.seat === 'discuss')
    finishDiscussion()
  sit('')
  stopPairs()
  if (settings.lastTable) {
    settings.lastTable = ''
    saveSettings()
  }
  putAwayBook()
})

/** 放回記錄: the game that reached its ending goes back to the records (where it was heard to is
 *  kept there), the guest called in for it goes home, and she waits as with no book open. */
async function shelveTable(game = autoTrpg) {
  if (!game?.table)
    return
  $('#ending').hidden = true
  closePairLog()
  try {
    await game.release()
    // Cleared below, whether or not this game was the one in the box.
    if (lastPair === game)
      lastPair = undefined
    await game.discard()
  }
  catch (e) {
    say(`（${(e as Error).message}）`)
    return
  }
  roomIdle()
}

function listenToTable(game: AutoTrpg, run: () => Promise<void>) {
  if (lastPair !== game) lastPair = undefined
  for (const other of [autoTrpg, trio, party]) {
    if (!other || other === game) continue
    if (game.isTrio || other.isTrio) void other.release()
    else other.interrupt()
  }
  partyInput.hidden = true
  togglePanel('#panel-library', false)
  $('#ending').hidden = true
  chat.toggle(false)
  quietTalk()
  together?.skip()
  closePairLog()
  putAwayBook()
  run().catch(e => say(`（${(e as Error).message}）`))
}

/** The game that was in the box is gone from the table: the room goes back to waiting for a story. */
function roomIdle() {
  $('#ending').hidden = true
  closePairLog()
  partyInput.hidden = true
  dice.hide()
  hint.replaceChildren()
  zhEl.classList.remove('together-thinking')
  $('#story-title').textContent = `${character.name}說故事`
  $('#story-part').textContent = ''
  tableShown = false
  renderTable()
  stage.setEmotion('neutral')
  say(...HELLO[dayPart()])
  syncActivity()
}

/** With no book open, the corner names what the room is doing: the game on the table while the
 *  dock is on 跑團, otherwise her usual sign. */
let tableShown = false
function renderTable() {
  if (player?.story || pairActive())
    return
  const game = chat.mode === 'trpg' ? chat.game : null
  if (!game && !tableShown)
    return
  tableShown = !!game
  $('#story-title').textContent = game ? `和${character.name}跑團` : `${character.name}說故事`
  $('#story-part').textContent = game?.title ? `《${game.title}》` : ''
}

// ---- 防誤觸: locks and the way out of each activity -----------------------------------------

/** Leave 聊書 or the solo table: she waits for a story again, the conversation stays as it was. */
function leaveSeat() {
  if (!settings.seat)
    return
  sit('')
  quietTalk()
  tableLog?.hide()
  syncActivity()
  renderTable()
  $('#story-part').textContent = ''
  stage.setEmotion('neutral')
  say(...HELLO[dayPart()])
}

/** What a pair's stop button does: back to the records once it is kept there, otherwise left for now. */
function pairExit(game: AutoTrpg | undefined) {
  return game?.table?.logged && !game.busy ? '放回記錄' : game?.isParty ? '先離開這一桌' : '先不聽了'
}
function leavePairTable(game: AutoTrpg | undefined) {
  if (!game)
    return
  if (game.table?.logged && !game.busy)
    return void shelveTable(game)
  const leaving = game.isParty
  if (game.isTrio) void game.release()
  else game.interrupt()
  if (leaving) {
    partyLeft = true
    partyInput.hidden = true
  }
  pairQuiet(leaving ? '這一團先留在桌上。想回來的時候，到書架的「跑團」按「繼續聽」。' : '這一團先聽到這裡。想接著聽，到書架的「跑團」按「繼續聽」。')
  syncActivity()
}

/** The way out of whatever the room is doing (the shelf's lock card and the dock's button). */
function leaveActivity() {
  switch (activity()) {
    case 'listening':
      shelveStory()
      break
    case 'discuss':
      finishDiscussion()
      leaveSeat()
      break
    case 'trpg':
      if (pairHeard())
        leavePairTable(activePair() ?? lastPair)
      else
        leaveSeat()
      break
    case 'cowrite':
      desk.leave()
      break
  }
}

function exitLabel(act: Activity) {
  return act === 'listening' ? '放回書架' : act === 'discuss' ? '聊完了' : act === 'cowrite' ? '離開創作桌' : pairHeard() ? pairExit(activePair() ?? lastPair) : '先離開這一桌'
}

function lockText(act: Exclude<Activity, 'idle'>) {
  if (act === 'listening')
    return `正在聽《${player?.story?.title ?? ''}》。書架可以翻、可以寫評價；想換一本聽、聊天或跑團，先把書放回書架，聽到哪裡會記著。`
  if (act === 'discuss')
    return `正在和${character.name}聊《${chat.info('discuss').title ?? ''}》。想做別的事，先按「聊完了」；這次聊的會留著，下次可以接著聊。`
  if (act === 'cowrite')
    return `正在和${character.name}寫故事。想聽書、聊天或跑團，先離開創作桌；稿子和聊過的都會留著。`
  if (pairHeard())
    return `正在聽跑團。想做別的事，先按「${exitLabel(act)}」。`
  const title = chat.game?.title ? `《${chat.game.title}》` : ''
  return `正在跑團${title}。想做別的事，先離開這一桌；這一團會留在桌上，之後從書架的「跑團」回來。`
}

// The shelf while something else has the room: browsing, folding cards and 我的評價 work; whatever
// would take the room somewhere else waits for the way out on top.
const shelfLock = document.createElement('div')
shelfLock.id = 'shelf-lock'
shelfLock.hidden = true
const shelfLockText = document.createElement('p')
const shelfLockExit = document.createElement('button')
shelfLockExit.type = 'button'
shelfLockExit.className = 'text-btn primary'
shelfLockExit.onclick = () => {
  leaveActivity()
  if (!$('#panel-library').hidden)
    openLibrary()
}
shelfLock.append(shelfLockText, shelfLockExit)
$('#panel-library header').after(shelfLock)
/** Shelf controls that leave the room as it is; the rest are held while the shelf is soft-locked. */
const SHELF_FREE = '.head, .review, .source-link, [data-free]'
$('#panel-library').addEventListener('click', (e) => {
  if (!$('#panel-library').classList.contains('soft-locked'))
    return
  const control = (e.target as Element).closest('button, a, [role="button"]')
  if (!control || !control.closest('.shelf-pane') || control.closest(SHELF_FREE))
    return
  e.preventDefault()
  e.stopImmediatePropagation()
  // Point at the way out instead.
  shelfLock.classList.remove('nudge')
  void shelfLock.offsetWidth
  shelfLock.classList.add('nudge')
  shelfLock.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
}, true)

// The dock's way out of 聊書 and the solo table, beside the tabs.
const dockLeave = document.createElement('button')
dockLeave.type = 'button'
dockLeave.className = 'dock-leave text-btn'
dockLeave.hidden = true
dockLeave.onclick = () => leaveActivity()
$('#talk-dock .dock-modes').append(dockLeave)

/** Whether a seat left from the last time the player was open was checked against the server. */
let seatChecked = false
/** 聊書 is being opened: the server may not have named the book yet. */
let discussOpening = false
let syncing = false
/** Put every lock in line with what the room is doing now. */
function syncActivity() {
  if (syncing)
    return
  syncing = true
  try {
    // The book talked about is gone (deleted, or the seat was kept from the last time the player
    // was open for a conversation that no longer exists): nothing to sit at.
    const discuss = chat.info('discuss')
    if (settings.seat === 'discuss' && chat.polled && !discussOpening && !discuss.title && !discuss.busy)
      leaveSeat()
    // A table kept from the last time the player was open that has since been cleared.
    if (!seatChecked && chat.polled) {
      seatChecked = true
      if (settings.seat === 'trpg' && !chat.game && !chat.info('trpg').turns)
        sit('')
      // The desk was left open the last time: sit back down at it.
      if (settings.seat === 'cowrite' && !desk.open)
        void desk.enter()
    }
    if (partyLeft && party?.active)
      partyLeft = false
    const act = activity()
    document.body.dataset.activity = act
    // The dock: only the tabs the room allows, closed when it allows none.
    const rules = chat.rules()
    if (chat.docked && !rules.allowed.length)
      chat.toggle(false)
    else if (rules.allowed.length && !rules.allowed.includes(chat.mode))
      chat.setMode(rules.allowed[0])
    chat.refresh()
    const seated = act === 'discuss' || (act === 'trpg' && !pairHeard())
    $('#dock-cowrite').hidden = act !== 'idle'
    dockLeave.hidden = !seated
    dockLeave.textContent = exitLabel(act)
    // Controls that take the room somewhere else.
    const free = act === 'idle' || act === 'listening'
    $<HTMLButtonElement>('#btn-invite').disabled = !free
    $<HTMLButtonElement>('#btn-chapters').disabled = !free
    const chip = document.querySelector<HTMLButtonElement>('#visit-chip')
    if (chip)
      chip.disabled = !free
    const switcher = document.querySelector<HTMLButtonElement>('#char-current')
    if (switcher) {
      // Nothing holds the switch: the room is tidied on the way out.
      switcher.title = act === 'idle' ? '切換人物'
        : act === 'listening' ? `切換人物；${character.name}會先把書放回書架，聽到哪裡會記著`
          : act === 'discuss' ? '切換人物；這次聊的會留著，下次可以接著聊'
            : act === 'cowrite' ? '切換人物；稿子是共用的，換一位也能接著改'
            : '切換人物；這一團會留在桌上，之後從書架的「跑團」回來'
    }
    // The shelf: soft-locked, with the way out on top.
    const locked = act !== 'idle'
    shelfLock.hidden = !locked
    $('#panel-library').classList.toggle('soft-locked', locked)
    if (act !== 'idle') {
      shelfLockText.textContent = lockText(act)
      shelfLockExit.textContent = exitLabel(act)
    }
    updateChapterTools()
  }
  finally {
    syncing = false
  }
}

async function playStory(id: string, start?: number) {
  setChapterBook(null)
  // Opening a book is a way out of nothing else: it comes from the shelf, the ending or 點故事.
  sit('')
  void autoTrpg?.release()
  void trio?.release()
  void party?.release()
  partyInput.hidden = true
  togglePanel('#panel-library', false)
  backlog?.hide()
  closePairLog()
  pausedForHistory = false
  quietTalk()
  $('#ending').hidden = true
  try {
    await player.open(id, start)
  }
  catch (e) {
    say(String((e as Error).message))
    return
  }
  settings.lastStory = id
  saveSettings()
  $('#story-title').textContent = player.story!.title
  renderChapters()
  syncActivity()
}

// ---- settings -----------------------------------------------------------------------------
function applySettings() {
  mix?.setVolumes(settings)
  box.classList.toggle('hide-ja', !settings.showJa)
  $('#panel-chat').classList.toggle('show-ja', settings.showJa)
  box.classList.toggle('dim', settings.dimBox)
  $('#top').hidden = settings.hideTop
  box.classList.toggle('no-work', settings.hideWork)
  $('#btn-auto').classList.toggle('on', settings.autoplay)
  if (player)
    player.autoplay = settings.autoplay
  saveSettings()
}
function ambientSound() {
  return ambientById(settings.ambientSound || character.ambient)
}
const ambientPick = $<HTMLSelectElement>('#ambient-sound')
for (const a of AMBIENTS)
  ambientPick.add(new Option(a.id === ambientById(character.ambient).id ? `${a.label}（${character.name}的預設）` : a.label, a.id))
ambientPick.value = ambientSound().id
ambientPick.onchange = () => {
  settings.ambientSound = ambientPick.value === ambientById(character.ambient).id ? '' : ambientPick.value
  saveSettings()
  void mix?.setAmbient(ambientPick.value)
}
for (const key of ['voice', 'music', 'ambient'] as const) {
  const input = $<HTMLInputElement>(`#vol-${key}`)
  input.value = String(settings[key])
  input.oninput = () => {
    settings[key] = Number(input.value)
    applySettings()
  }
}
for (const [id, key] of [['#typewriter', 'typewriter'], ['#show-ja', 'showJa'], ['#dim-box', 'dimBox'],
  ['#hide-top', 'hideTop'], ['#hide-work', 'hideWork']] as const) {
  const input = $<HTMLInputElement>(id)
  input.checked = settings[key]
  input.onchange = () => {
    settings[key] = input.checked
    applySettings()
  }
}
// Display script is shared by all five characters, so it lives outside the per-character settings.
const uiScript = $<HTMLSelectElement>('#ui-script')
uiScript.value = currentScript()
uiScript.onchange = () => void setScript(uiScript.value as Script)
initMicSettings(ducked => mix?.setMicDucked(ducked))
// What she remembers is kept out of sight until he asks to see it; one choice for all five rooms.
// Her persona sheet is kept the same way.
for (const name of ['show-memory', 'show-persona']) {
  const input = $<HTMLInputElement>(`#${name}`)
  const apply = () => document.body.classList.toggle(name, input.checked)
  try {
    input.checked = localStorage.getItem(`ai-${name}`) === '1'
  }
  catch {}
  apply()
  input.onchange = () => {
    try {
      localStorage.setItem(`ai-${name}`, input.checked ? '1' : '0')
    }
    catch {}
    apply()
  }
}

// Everything every character remembers, at once and after three warnings: what the 記得的事 window
// holds in each room. Each piece goes through the same route as its own 清除 button there, so an
// in-flight consolidation loses to it and the list of talked-about books follows the notes.
const forgetAll = $<HTMLButtonElement>('#forget-all')
forgetAll.onclick = async () => {
  const names = characters.map(c => c.name).join('、')
  const status = $('#forget-all-status')
  const warnings = [
    `確定要清除所有人物的記憶嗎？\n\n${names}的閒聊記憶、選書心得、說書心得、讀書紀錄，以及每一本書的讀後筆記都會清空。`,
    '第二次確認：清除後無法復原，沒有備份。\n\n她們會忘記從閒聊認識的你、你喜歡怎麼聽故事、哪些書講過或被你刪過，還有聊每本書時記下的事。',
    `最後一次確認：按「確定」後，${characters.length} 位人物的記憶會立刻清除。`,
  ]
  if (!warnings.every(text => confirm(text)))
    return
  forgetAll.disabled = true
  status.hidden = false
  status.textContent = '清除中…'
  const failed: string[] = []
  for (const c of characters) {
    const api = `/c/${c.id}/api`
    try {
      const erase = async (path: string) => {
        if (!(await fetch(api + path, { method: 'DELETE' })).ok)
          throw new Error(path)
      }
      for (const path of ['/talk-memory', '/picking', '/telling', '/reading'])
        await erase(path)
      const shelf = await fetch(`${api}/discuss`, { cache: 'no-store' })
      if (!shelf.ok)
        throw new Error('discuss')
      for (const book of (await shelf.json()).notes_books as { story_id: string, has_notes: boolean }[]) {
        if (book.has_notes)
          await erase(`/stories/${encodeURIComponent(book.story_id)}/discuss/notes`)
      }
    }
    catch { failed.push(c.name) }
  }
  status.textContent = failed.length
    ? `${failed.join('、')}的記憶沒有清乾淨，其他人物已清除。請再按一次。`
    : '所有人物的記憶都清除了。'
  forgetAll.disabled = false
}

// The numbers of every room's 統計, back to zero: listening time, the days and the chat topics.
const clearStats = $<HTMLButtonElement>('#clear-stats')
clearStats.onclick = async () => {
  const names = characters.map(c => c.name).join('、')
  const status = $('#clear-stats-status')
  const warnings = [
    `確定要清除所有人物的統計嗎？\n\n${names}房間裡累計的聆聽時間、每天的紀錄和閒聊話題都會歸零，每本書聽到哪裡、聽過幾次與讀書紀錄也會清掉，書架上的書都回到沒聽過。`,
    '再確認一次：清除後無法復原，沒有備份。之後聽的會從零開始算。',
  ]
  if (!warnings.every(text => confirm(text)))
    return
  clearStats.disabled = true
  status.hidden = false
  status.textContent = '清除中…'
  const failed: string[] = []
  for (const c of characters) {
    try {
      if (!(await fetch(`/c/${c.id}/api/stats`, { method: 'DELETE' })).ok)
        throw new Error(c.id)
    }
    catch { failed.push(c.name) }
  }
  status.textContent = failed.length
    ? `${failed.join('、')}的統計沒有清掉，其他人物已清除。請再按一次。`
    : '所有人物的統計都清除了。'
  clearStats.disabled = false
  // The shelf and the room still show the old places in each book.
  if (!failed.length)
    setTimeout(() => location.reload(), 1200)
}

// ---- ui scale -----------------------------------------------------------------------------
// The layout is drawn for about 1100x800. A bigger window or full screen zooms the whole UI
// layer up by the tighter of the two ratios; a small or narrow window stays at 1.
function fitUi() {
  const scale = Math.min(3, Math.max(1, Math.min(innerWidth / 1100, innerHeight / 800)))
  $('#ui').style.zoom = String(scale)
}
fitUi()
addEventListener('resize', fitUi)

// ---- status + clock ---------------------------------------------------------------------
// ---- time of day: daylight room or the lamp-lit night room ----------------------------
type DayPart = 'morning' | 'afternoon' | 'evening' | 'night'
/** Same boundaries as day_part() in the server's greetings.py. */
function dayPart(h = new Date().getHours()): DayPart {
  return h >= 5 && h < 11 ? 'morning' : h >= 11 && h < 17 ? 'afternoon' : h >= 17 && h < 22 ? 'evening' : 'night'
}
const HELLO: Record<DayPart, [string, string]> = {
  morning: ['早安～早上想聽什麼故事呢？在對話框跟我說，或是從書架挑一本吧。', 'おはよう。どんなお話にする？'],
  afternoon: ['午安～下午想聽什麼故事呢？在對話框跟我說，或是從書架挑一本吧。', 'こんにちは。どんなお話にする？'],
  evening: ['今晚想聽什麼故事呢？在對話框跟我說，或是從書架挑一本吧。', '今夜はどんなお話にする？'],
  night: ['這麼晚了，想聽什麼故事呢？在對話框跟我說，或是從書架挑一本吧。', 'こんな時間だけど、どんなお話にする？'],
}

/** The window is lit 6:00-17:00; the room crossfades when that changes. */
function clockTime(): RoomTime {
  const h = new Date().getHours()
  return h >= 6 && h < 17 ? 'day' : 'night'
}
const forceTime = $<HTMLInputElement>('#force-time')
const roomTime = $('#room-time')
/** The forced choice wins while the lock is on; the greeting and the AI still go by the real clock. */
function daylight() {
  const time = settings.forceTime ? settings.forcedTime : clockTime()
  document.body.dataset.time = time
  forceTime.checked = settings.forceTime
  roomTime.classList.toggle('on', settings.forceTime)
  for (const b of roomTime.querySelectorAll<HTMLButtonElement>('button'))
    b.setAttribute('aria-pressed', String(b.dataset.time === time))
}
forceTime.onchange = () => {
  settings.forceTime = forceTime.checked
  // Lock in whatever the room shows now, so turning it on never jumps.
  if (settings.forceTime)
    settings.forcedTime = clockTime()
  saveSettings()
  daylight()
}
for (const b of roomTime.querySelectorAll<HTMLButtonElement>('button')) {
  // Picking one while the lock is off turns the lock on.
  b.onclick = () => {
    settings.forceTime = true
    settings.forcedTime = b.dataset.time as RoomTime
    saveSettings()
    daylight()
  }
}
daylight()
// The title screen: who is telling tonight, and her own line.
$('#splash-who').textContent = `${character.name} · ${character.room}`
$('#splash-ja').textContent = character.title[0]
$('#splash-line').textContent = character.title[1]

function clock() {
  const d = new Date()
  $('#clock').textContent = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  daylight()
}
clock()
setInterval(clock, 10_000)

interface TtsStatus {
  state: 'loading' | 'error' | 'ready' | 'off'
  error?: string
  /** This character has no reference audio yet: her lines are shown, not spoken. */
  silent?: boolean
  current?: string | null
  by_character?: Record<string, { running: number, foreground: number, background: number }>
}

function ttsStatusText(tts: TtsStatus) {
  if (tts.silent || tts.state === 'off') return '還沒放語音 · 只顯示字幕'
  if (tts.state === 'loading') return '語音模型載入中…'
  if (tts.state === 'error') return `語音模型錯誤：${tts.error}`
  if (!tts.by_character) return tts.current ? '正在預錄語音…' : ''

  const work = characters.flatMap(({ id, name }) => {
    const counts = tts.by_character?.[id]
    return counts ? [{ name, ...counts }] : []
  })
  const recording = work.filter(({ running }) => running > 0)
  if (recording.length) {
    return recording.map(({ name, foreground, background }) => foreground
      ? `${name}在預錄 · 剩 ${foreground} 句${background ? `（其他書 ${background} 句）` : ''}`
      : `${name}在背景預錄其他書 · 剩 ${background} 句`).join('／')
  }
  return work.map(({ name, foreground, background }) => `${name}等待預錄 · 剩 ${foreground + background} 句`).join('／')
}

// Claude Code signed out: every reply she writes through it fails, and most of them fail quietly
// (an interjection falls back to a stock line). Closed, it stays away until the sign-in works
// again and is lost a second time. Never shown while a video is being recorded.
const loginNotice = $('#login-notice')
let loginNoticeClosed = false
loginNotice.querySelector('span')!.textContent = LOGIN_AGAIN
loginNotice.querySelector('button')!.onclick = e => {
  e.stopPropagation()
  loginNoticeClosed = true
  loginNotice.hidden = true
}
function showLoginNotice(signedOut: unknown) {
  const out = Array.isArray(signedOut) && signedOut.includes('claude')
  if (!out) loginNoticeClosed = false
  loginNotice.hidden = !out || loginNoticeClosed || '__introCapture' in window
}

async function pollStatus() {
  try {
    const s = await (await fetch('/api/status')).json()
    $('#tts-status').textContent = ttsStatusText(s.tts)
    showLoginNotice(s.signed_out)
  }
  catch {
    $('#tts-status').textContent = '故事伺服器離線'
  }
}
setInterval(pollStatus, 4000)
void pollStatus()

// ---- start --------------------------------------------------------------------------------
// The whole title screen is the start button: a click anywhere on it, or Enter / Space.
const splash = $('#splash')
// Only the recorder installs this object before the player loads.
const capture = (window as Window & { __introCapture?: {
  player?: { ready: boolean, showJa: () => boolean, duck: (on: boolean) => void,
    room: (lines: SpokenLine[]) => Promise<void> }
} }).__introCapture
let recordingRoomDone: ((finished: boolean) => void) | undefined
if (capture) capture.player = {
  ready: false,
  showJa: () => settings.showJa,
  duck: on => mix.setRecordingDucked(on),
  room: lines => new Promise((resolve, reject) => {
    if (!talk || talk.active || storyPlaying() || pairActive() || desk.open)
      return reject(new Error('房間正在播放，請先等她說完或離開目前畫面'))
    if (lines.some(line => line.speaker && line.speaker !== character.id && line.speaker !== together?.guest?.id))
      return reject(new Error('要說話的客人還沒入座'))
    recordingRoomDone = finished => {
      recordingRoomDone = undefined
      if (finished) resolve()
      else reject(new Error('房間台詞中途停止'))
    }
    talk.say(lines)
  }),
}
let started = false
splash.addEventListener('click', () => void start())
addEventListener('keydown', (e) => {
  if (started || (e.key !== 'Enter' && e.code !== 'Space') || (e.target as HTMLElement).closest('dialog, input, textarea, select'))
    return
  e.preventDefault()
  void start()
})

async function start() {
  if (started)
    return
  started = true
  mix = new AudioMix(settings.musicMode)
  await mix.resume()
  void dice.preload()
  new MusicPanel(mix.music, (mode) => {
    settings.musicMode = mode
    saveSettings()
  })
  player = new Player(mix, stage, {
    sentenceEnd: async () => { await together?.sentenceEnd() },
    beforeVoice: () => together?.beforeVoice() ?? Promise.resolve(false),
    boundary: (story, index, ending) => together?.boundary(story, index, ending) ?? Promise.resolve(),
    position: (story, index) => { void together?.position(story, index) },
    opened: (story, start) => together?.opened(story, start),
    isWriting: () => !!together?.guest && chat.info('story').busy,
    stopped: () => together?.cancel(),
    cancelInterlude: () => together?.cancel(),
    line: showLine,
    state: onState,
    ended: showEnding,
    reloaded: () => { if (!chapterBook) renderChapters() },
    error: msg => say(`（出了點狀況：${msg}）`),
  })
  backlog = new Backlog(box, player, mix, stage, (id, emotion) => {
    together?.setSpeaker(id, emotion)
    if (!id || id === character.id) stage.setEmotion(emotion || player.line?.emotion || 'neutral')
  }, () => together?.isPaused ?? false)
  together = new Together(player, mix, (line, who, waiting, note, label = '聊天中') => {
    shown = undefined
    speaker(who.name)
    stage.setEmotion(who.id === character.id ? line?.emotion || 'think' : 'neutral')
    jaEl.textContent = line?.ja || ''
    zhEl.textContent = waiting ? note || `${who.name} 還在想要說什麼…` : line?.zh || ''
    zhEl.classList.toggle('together-thinking', !!waiting)
    nextMark.hidden = true
    hint.replaceChildren()
    const skip = document.createElement('button')
    skip.type = 'button'; skip.className = 'together-skip'
    skip.textContent = waiting ? '跳過 ⏭' : `${label} · 跳過 ⏭`
    skip.onclick = e => { e.stopPropagation(); together?.skip() }
    hint.append(skip)
  }, (line, url, before) => backlog?.addInterlude(line, url, before), () => chat.info('story').busy,
  () => onState(player.state, player.paused),
  () => !!talk?.active || pairActive() || (['talk', 'discuss', 'trpg'] as const).some(mode => chat.info(mode).busy),
  (emotion = 'neutral') => stage.setEmotion(emotion),
  () => !$('#panel-library').hidden && shelfTab === 'trpg',
  roomForVisit)
  // Read before the game below reports its first state, which clears it.
  const leftTable = settings.lastTable
  const pairHooks = (get: () => AutoTrpg | undefined): PairHooks => ({
    show(line, who, note) {
      zhEl.classList.toggle('together-thinking', !line)
      speaker(who.name, who.id)
      if (who.id === character.id)
        stage.setEmotion(line?.emotion || 'think')
      nextMark.hidden = true
      const game = get()
      const table = game?.table
      // Closing the player in the middle of this leaves the game to be taken up again next time.
      const key = tableKey(game)
      if (table && settings.lastTable !== key) {
        settings.lastTable = key
        saveSettings()
      }
      $('#story-title').textContent = game?.isTrio ? `${trioNames(game)}跑團`
        : game?.isParty ? `和${character.name}、${game.guest?.name ?? ''}跑團` : `${character.name}和${game?.guest?.name ?? ''}跑團`
      $('#story-part').textContent = table?.title ? `《${table.title}》` : game?.isTrio ? 'AI 三人跑團' : 'AI 自動跑團'
      hint.replaceChildren()
      const place = document.createElement('span')
      if (game?.isTrio) place.className = 'trio-hint'
      const sheet = table?.sheet
      const stats = game?.isTrio ? trioStats(table) : sheet ? `${sheet.name} HP ${sheet.hp}・SAN ${sheet.san}` : ''
      place.textContent = `跑團中 · ${line?.place ?? '準備中'}${stats ? ` · ${stats}` : ''}`
      const stop = document.createElement('button')
      stop.type = 'button'
      stop.className = 'pair-stop'
      // A game in the records is simply put back; one still being played is only left for now.
      stop.textContent = pairExit(game)
      stop.title = table?.logged && !game?.busy ? '停下來，把這一團放回跑團記錄；聽到哪裡會記著' : ''
      stop.onclick = (e) => {
        e.stopPropagation()
        leavePairTable(get())
      }
      hint.append(place)
      const foes = game?.isTrio && table && line ? foesAt(table.turns, line.turnIndex, line.lineIndex) : []
      if (foes.length) {
        const opponents = document.createElement('span')
        opponents.className = 'trio-foes'
        opponents.textContent = '對手：'
        for (const [index, foe] of foes.entries()) {
          if (index) opponents.append('、')
          const entry = document.createElement('span')
          entry.classList.toggle('fallen', foe.fallen)
          entry.textContent = `${foe.name}（${foe.state}）`
          opponents.append(entry)
        }
        opponents.title = opponents.textContent ?? ''
        hint.append(opponents)
      }
      hint.append(stop)
      const roll = line?.dice ? parseRoll(line.zh) : null
      if (roll)
        dice.roll(roll)
      else
        dice.hide()
      zhEl.classList.toggle('recap', !!line?.recap)
      if (line?.recap) {
        // Long and read at the listener's own pace: written once (the typing loop would put it back
        // at the top every frame), small, in its paragraphs, and scrolled inside the box.
        shown = undefined
        jaEl.textContent = ''
        zhEl.textContent = zh(line.zh.replace(/^(第 \d+ 集前情提要)：/, '$1\n'))
        zhEl.scrollTop = 0
        // Nothing is spoken and the game waits here, so the bar says how to go on.
        place.textContent = '前情提要（沒有語音）· 滾輪可以往下看 · 讀完按播放鍵開始這一集'
          + (game?.isTrio && stats ? ` · ${stats}` : '')
      }
      else if (line) {
        shown = roll ? diceLine(line.zh) : { ja: line.ja, zh: line.zh, progress: () => settings.typewriter && !line.dice ? get()!.spoken() : 1 }
      }
      else {
        shown = undefined
        jaEl.textContent = ''
        zhEl.textContent = note ?? ''
      }
      lastPair = get()
      if (party) partyTurn(partyInput, party, get()?.isParty === true)
      pairLog?.sync()
      syncActivity()
    },
    present: (guest, slot) => slot === 'second' ? together?.presentSecond(guest) : guest ? together?.showGuest(guest) : together?.hideGuest(),
    visitor: () => together?.settled?.id,
    thinking: tableThinking,
    speaking: pairSpeaking,
    finished: () => showTableEnding(get()!.table!, get()),
    stopped() {
      const table = get()?.table
      if (table?.status === 'choosing')
        return showTablePicks(panelFor(get()))
      if (table?.status === 'resting')
        return showEpisodeEnd(table, get())
      if (get()?.isParty && table?.status === 'waiting') {
        partyTurn(partyInput, party!, true)
        hint.replaceChildren()
        textButton(hint, table.logged ? '放回記錄' : '先離開這一桌', false, () => {
          partyInput.hidden = true
          if (table.logged) void shelveTable(party)
          else { leavePairTable(party); openLibrary('trpg') }
        })
        syncActivity()
        return
      }
      pairQuiet(table?.status === 'failed'
        ? `（這一團卡住了：${table.error || '出了點狀況'}。到書架的「跑團」按「接著跑」可以再試一次。）`
        : '這一團先停在這裡了。想繼續的話，到書架的「跑團」按「接著跑」。')
    },
    changed() {
      // Put away from its card while its last line was still in the box (a game waiting for the
      // listener's turn is not being played, but it is still what the room shows).
      const gone = get()
      if (gone && lastPair === gone && !gone.state && !gone.active && !player?.story) {
        lastPair = undefined
        void gone.release()
        roomIdle()
      }
      if (gone?.isParty && party) partyTurn(partyInput, party, party.active || lastPair === party)
      // The listening stopped some other way than the player closing: nothing to take up again.
      if (gone && settings.lastTable === tableKey(gone)
        && !gone.active && !(gone.isParty && gone.state?.status === 'waiting')) {
        settings.lastTable = ''
        saveSettings()
      }
      if (!$('#panel-library').hidden && shelfTab === 'trpg')
        panelFor(gone)?.render()
      syncActivity()
    },
  })
  autoTrpg = new AutoTrpg(mix, pairHooks(() => autoTrpg), '/api/autotrpg')
  trio = new TrioTrpg(mix, pairHooks(() => trio))
  party = new PartyTrpg(mix, pairHooks(() => party), '/api/party')
  const makeTablePanel = (card: string, game: AutoTrpg) => new AutoTrpgPanel($(card), game, {
    visitor: () => together?.settled,
    visiting: () => together?.visiting,
    listen: run => listenToTable(game, run),
    shelve: () => void shelveTable(game),
  })
  autoPanel = makeTablePanel('#autotrpg-card', autoTrpg)
  trioPanel = makeTablePanel('#trio-card', trio)
  partyPanel = makeTablePanel('#party-card', party)
  pairLog = new PairLog(box, mix, pairPast, (id, emotion) => {
    // After a replay the room goes back to the line the playback is paused on.
    const pair = activePair()
    const held = id ? undefined : pair?.lines[pair.position]
    pairSpeaking(id ?? held?.speaker ?? character.id, id ? emotion : held?.emotion)
  })
  talk = new TalkVoice(mix, {
    line: (line) => {
      showTalkLine(line)
      interject?.renderHint()
      if (desk.open)
        desk.spoke(line)
    },
    // She has said everything: the face of her last sentence does not stay on while the room is quiet.
    done: (finished) => {
      stage.setEmotion('neutral')
      recordingRoomDone?.(finished)
      if (interject?.busy && together?.guest)
        together.setSpeaker()
      interject?.talkDone(finished)
      if (desk.open)
        desk.talkDone()
    },
    error: msg => say(`（${character.name}的聲音出了點狀況：${msg}）`),
    // Listening time counts the host's own voice; a guest's line is not in her recordings.
    heard: line => {
      if (!recordingRoomDone && (!line.speaker || line.speaker === character.id))
        reportHeard({ mode: talkMode, key: line.key })
    },
  })
  const interjectInput = $<HTMLTextAreaElement>('#interject-input')
  const interjectSend = $<HTMLButtonElement>('#interject-send')
  attachMic(interjectInput, { blockedBy: interjectSend })
  interject = new Interject({
    form: $<HTMLFormElement>('#interject'),
    input: interjectInput,
    send: interjectSend,
    hint,
    box,
    tab: $('#dock-interject'),
    name: character.name,
  }, {
    place: () => player.story ? { story: player.story.id, index: player.index } : undefined,
    stopped: () => !!player.story && (player.paused
      ? ['loading', 'speaking', 'gap', 'waiting'].includes(player.state)
      : player.state === 'waiting'),
    paused: () => player.paused,
    // A guest who has sat down hears the remark too; one on her way in or out is not to be talked over.
    blocked: () => together?.visiting && !together.settled ? 'guest'
      : together?.active || pairActive() || autoTrpg?.onStage || trio?.secondOnStage || backlog?.open || !$('#ending').hidden
        || player.state === 'idle' || player.state === 'ended'
        || (talk?.active && !interject?.busy) ? 'busy' : undefined,
    docked: () => chat.docked,
    undock: () => chat.toggle(false),
    dock: mode => chat.show(mode as ChatMode),
    pause: () => {
      if (storyPlaying())
        player.togglePause()
    },
    said(text) {
      talk?.stop()
      nextMark.hidden = true
      stage.setEmotion('think')
      say(text, '', '你')
    },
    guest: () => together?.settled,
    speak: (lines) => {
      talkMode = 'talk'
      const story = player.story?.id ?? ''
      talk?.say(lines.map(l => l.speaker && l.speaker !== character.id
        ? { ...l, url: `/api/together/${encodeURIComponent(story)}/audio/${l.speaker}/${l.key}` } : l))
    },
    restore() {
      if (player.story && player.line)
        showLine(player.line, player.story, false)
      // The stops near a remark answered with a guest in the room are dropped: learn which are left.
      if (player.story && together?.settled)
        void together.position(player.story, player.index)
      onState(player.state, player.paused)
    },
    resume: () => player.resume(),
    voiceInputActive: () => micActive(interjectInput),
    error: msg => say(`（${msg}）`),
  })
  // Opening or closing the chat dock gives or takes the room for the bar.
  new MutationObserver(() => interject?.sync()).observe($('#talk-dock'), { attributes: true, attributeFilter: ['hidden'] })
  applySettings()
  void mix.setAmbient(ambientSound().id)
  // The title fades out while the bars fade in and the subtitle box rises into place.
  splash.classList.add('leaving')
  document.body.classList.add('entering')
  document.body.classList.remove('title')
  setTimeout(() => {
    splash.hidden = true
    document.body.classList.remove('entering')
  }, 800)
  // The first scan may unpack zips for a few seconds; don't hold up the rest of start-up.
  void mix.music.refresh()
  setInterval(() => void mix.music.refresh(), 60_000)
  requestAnimationFrame(tick)

  await stage.ready.catch(e => say(`${character.name}的模型載入失敗：${e.message}`))
  const fromUrl = new URLSearchParams(location.search).get('story')
  const wanted = fromUrl ?? settings.lastStory
  if (wanted && (fromUrl || await shouldReopen(wanted))) {
    void playStory(wanted).catch(() => void openLibrary())
  }
  else if (await reopenTable(leftTable)) {
    // The saved pair has started playing.
  }
  else {
    stage.setEmotion('neutral')
    // A game left on the table: the box shows where it stopped instead of the usual hello.
    const left = chat.mode === 'trpg' && chat.game?.status === 'playing'
      ? chat.transcript('trpg').filter(e => e.who === 'hinata').at(-1)?.lines?.at(-1) : undefined
    if (left)
      say(left.zh, left.ja)
    else
      say(...HELLO[dayPart()])
    chat.toggle(true)
    void together.restore()
  }
  if (capture?.player) capture.player.ready = true
}

/** A table that still has something to hear can be reopened where the listener left off. */
async function reopenTable(id: string): Promise<boolean> {
  const game = id.startsWith('trio:') ? trio : id.startsWith('party:') ? party : autoTrpg
  if (!id || !game) return false
  await game.refresh()
  const table = game.table
  if (!table || tableKey(game) !== id || !(game.unheard || game.busy || (game.isParty && table.status === 'waiting'))) return false
  await together?.restore()
  if (together?.visiting && together.settled?.id !== table.guest) return false
  stage.setEmotion('neutral')
  listenToTable(game, () => game.play())
  return true
}

/** Keep a book closed on start-up if there are no new lines after its ending. */
async function shouldReopen(id: string): Promise<boolean> {
  try {
    const res = await fetch(`/api/stories/${encodeURIComponent(id)}`)
    if (!res.ok)
      return true
    const s = await res.json() as StoryData
    return resumeAt(s.progress, s.items.length) !== null
  }
  catch {
    return true
  }
}

/** Leave the game's subtitle line behind. */
function pairQuiet(text: string) {
  dice.hide()
  hint.replaceChildren()
  zhEl.classList.remove('together-thinking')
  stage.setEmotion('neutral')
  say(text)
}

/** The story controls give the room back to the story: the game partner goes home. */
function leavePair() {
  if (autoTrpg?.onStage && !autoTrpg.active) void autoTrpg.release()
  if (trio && !trio.active) void trio.release()
  if (party?.onStage && !party.active) void party.release()
}

function roomForVisit() {
  if (pairActive()) {
    stopPairs()
    pairQuiet('這一團先聽到這裡。想接著聽，到書架的「跑團」按「繼續聽」。')
  }
  leavePair()
}

/** The keeper's picks wait for the listener: the card the endings use, one button a scenario. */
function showTablePicks(panel = autoPanel) {
  hint.replaceChildren()
  zhEl.classList.remove('together-thinking')
  stage.setEmotion('neutral')
  const el = $('#ending')
  delete el.dataset.book
  const actions = el.querySelector<HTMLElement>('.ending-actions')!
  actions.innerHTML = ''
  el.querySelector('.ending-note')!.textContent = '滑鼠停在書名上可以看簡介。也可以先關掉，之後到書架的「跑團」再選。'
  el.querySelector('.ending-line')!.textContent = `${character.name}挑了這幾本，要讓她們玩哪一本？`
  panel?.pickButtons(actions, () => { el.hidden = true })
  el.hidden = false
}

/** An episode has been heard to its break: the next one is written when the listener asks for it. */
function showEpisodeEnd(state: TableState, game = autoTrpg) {
  dice.hide()
  hint.replaceChildren()
  zhEl.classList.remove('together-thinking')
  stage.setEmotion('neutral')
  const el = $('#ending')
  delete el.dataset.book
  const actions = el.querySelector('.ending-actions')!
  actions.innerHTML = ''
  const sheet = state.sheet
  const note = el.querySelector('.ending-note')!
  const stats = game?.isTrio ? trioStats(state) : sheet ? `探索者 ${sheet.name}（${sheet.occupation}）HP ${sheet.hp}・SAN ${sheet.san}` : ''
  note.textContent = (stats ? `${stats}。` : '')
    + '故事還沒結束。這一團留在書架「跑團」的跑團記錄，之後也可以從那裡接著聽下一集。'
  // The recap keeps its paragraphs in a small box of its own that scrolls; the other cards
  // replace the note's text, which takes the box away with it.
  const recap = state.recaps?.find(r => r.episode === state.episode)?.text
  if (recap) {
    const box = document.createElement('span')
    box.className = 'ending-recap'
    box.tabIndex = 0
    box.textContent = `第 ${state.episode} 集前情提要
${recap}`
    note.prepend(box)
  }
  el.querySelector('.ending-line')!.textContent = `${state.title ? `《${state.title}》` : '這一團'}第 ${state.episode} 集聽完了。`
  if (state.continuable && game) {
    textButton(actions, `下一集（第 ${state.episode + 1} 集）`, true, () => {
      listenToTable(game, () => game.next())
    })
  }
  const start = state.episodes.find(e => e.episode === state.episode)?.line ?? 0
  textButton(actions, '這一集再聽一次', false, () => {
    if (game) listenToTable(game, () => game.play(start))
  })
  textButton(actions, '放回記錄', false, () => void shelveTable(game))
  el.hidden = false
}

function showTableEnding(state: TableState, game = autoTrpg) {
  hint.replaceChildren()
  const el = $('#ending')
  delete el.dataset.book
  const actions = el.querySelector('.ending-actions')!
  const note = el.querySelector('.ending-note')!
  actions.innerHTML = ''
  const investigators = game?.isTrio ? (['guest', 'second'] as const).map((seat) => {
    const sheet = seat === 'guest' ? state.sheet : state.second_sheet
    const fate = state.fates?.[seat]
    const name = sheet ? `${sheet.name}（${sheet.occupation}）` : seat === 'guest' ? game.guest?.name : game.second?.name
    return name ? `探索者 ${name}${fate ? `：${fate}` : ''}。` : ''
  }).join('') : state.sheet ? `探索者 ${state.sheet.name}（${state.sheet.occupation}）${state.outcome ? `：${state.outcome}` : ''}。` : ''
  note.textContent = investigators
    + (state.logged ? '這一團留在書架「跑團」的跑團記錄，之後可以再聽。' : '')
  const partner = characters.find(c => c.id === state.guest)
  const players = game?.isTrio ? trioNames(game) : `${character.name}和${partner?.name ?? '客人'}`
  el.querySelector('.ending-line')!.textContent = `${players}的${state.title ? `《${state.title}》` : '這一團'}跑完了。`
  // The scenario may have more in it (a collection, a scene not reached): the same investigator goes on.
  const extendable = state.extendable && !game?.isTrio
  if (extendable && game) {
    extendButtons(actions, game, (length) => {
      el.hidden = true
      void game?.resume(length).catch(e => say(`（${(e as Error).message}）`))
    })
  }
  textButton(actions, '再跑一團', !extendable, () => {
    el.hidden = true
    if (game?.isTrio) void game.release()
    panelFor(game)?.newSetup()
    openLibrary('trpg')
  })
  textButton(actions, '從頭再聽一次', false, () => {
    if (game) listenToTable(game, () => game.play(0))
  })
  if (state.logged)
    textButton(actions, '放回記錄', false, () => void shelveTable(game))
  el.hidden = false
}

function playPause() {
  if (activePair()?.controls('pause')) {
    // Played on by hand: closing the scroll-back no longer decides it, and a replay gives way.
    pausedForPair = false
    pairLog?.update()
    return
  }
  leavePair()
  if (together?.controls('pause')) { backlog?.update(); return }
  // While the character is chatting out loud, play means: stop talking and go back to the story.
  if (talk?.active) {
    quietTalk()
    if (player?.paused)
      player.togglePause()
    return
  }
  player?.togglePause()
}
$('#btn-play').onclick = playPause
$('#btn-next').onclick = () => {
  if (activePair()?.controls('next')) return
  leavePair()
  if (together?.controls('next')) return
  quietTalk()
  player?.next()
}
$('#btn-prev').onclick = () => {
  if (activePair()?.controls('prev')) return
  leavePair()
  if (together?.controls('prev')) return
  quietTalk()
  player?.prev()
}
$('#btn-auto').onclick = () => {
  settings.autoplay = !settings.autoplay
  applySettings()
  if (settings.autoplay && player?.state === 'waiting')
    player.next()
}
$('#btn-library').onclick = () => {
  if (!$('#panel-library').hidden)
    return togglePanel('#panel-library', false)
  syncActivity()
  openLibrary()
}
$('#btn-chapters').onclick = () => {
  // While a shelf book's chapters are up, the button switches to the playing book instead of closing.
  const showing = !$('#panel-chapters').hidden && !chapterBook
  setChapterBook(null)
  renderChapters()
  togglePanel('#panel-chapters', !showing)
}
$('#chapters-back').onclick = () => openLibrary('story')
$('#btn-settings').onclick = () => {
  if ($('#panel-settings').hidden) aiSettings.reset()
  togglePanel('#panel-settings')
}
/** The chat button / C: while a story is told, talking to her means cutting in; the other chats are the tabs beside it. */
function toggleChat() {
  if (chat.docked)
    return chat.toggle(false)
  if (interject?.possible && interject.open())
    return
  // 防誤觸: the dock opens on what the room allows (nothing during an AI 跑團).
  if (chat.rules().allowed.length)
    chat.toggle(true)
}
$('#btn-chat').onclick = toggleChat
$('#btn-music').onclick = () => togglePanel('#panel-music')
$('#now-playing').onclick = () => togglePanel('#panel-music', true)
box.onclick = () => {
  if (together?.active || pairActive()) return
  if (player?.state === 'waiting')
    player.next()
}

document.addEventListener('keydown', (e) => {
  if (!player || ['INPUT', 'TEXTAREA', 'SELECT'].includes((e.target as HTMLElement).tagName))
    return
  // At the writing desk the keys belong to the manuscript, not to a story's playback.
  if (desk.open)
    return
  if (e.code === 'Space') {
    e.preventDefault()
    playPause()
  }
  else if (e.code === 'ArrowRight' || e.code === 'Enter') {
    $('#btn-next').click()
  }
  else if (e.code === 'ArrowLeft') {
    $('#btn-prev').click()
  }
  else if (e.code === 'KeyA') {
    $('#btn-auto').click()
  }
  else if (e.code === 'KeyC') {
    e.preventDefault()
    toggleChat()
  }
  else if (e.code === 'KeyT') {
    // Pause and say something about the story to her, and to a guest who is listening along.
    e.preventDefault()
    interject?.open()
  }
  else if (e.code === 'KeyI') {
    e.preventDefault()
    if ($<HTMLButtonElement>('#btn-invite').disabled)
      return
    together?.toggle()
  }
  else if (e.code === 'KeyL') {
    scrollback() ? closeHistory() : openHistory()
  }
  else if (e.code === 'ArrowUp' || e.code === 'PageUp') {
    e.preventDefault()
    const view = scrollback()
    if (view)
      view.scroll(e.code === 'PageUp' ? -240 : -60)
    else
      openHistory()
  }
  else if ((e.code === 'ArrowDown' || e.code === 'PageDown') && scrollback()) {
    e.preventDefault()
    const view = scrollback()!
    if (view.atBottom)
      closeHistory()
    else
      view.scroll(e.code === 'PageDown' ? 240 : 60)
  }
  else if (e.code === 'End' && scrollback()) {
    closeHistory()
  }
  else if (e.code === 'KeyM') {
    togglePanel('#panel-music')
  }
  else if (e.code === 'Escape') {
    if (scrollback()) {
      closeHistory() // Esc first just returns to the current line
      return
    }
    dismissEnding()
    closePanels()
    chat.toggle(false)
  }
})
