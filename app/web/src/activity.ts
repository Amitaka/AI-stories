/**
 * 防誤觸: what the room is doing, and which ways of talking to her that leaves open.
 *
 * - listening: a book is open and not finished. Only 插話 (and, while she is writing, a look at
 *   點故事 without sending anything).
 * - discuss:   聊書, from one of its entry points. Only 聊書.
 * - trpg:      單人跑團 at the table, or an AI 自動跑團 / 三人跑團 being heard. Only 跑團.
 * - cowrite:   一起寫故事, at the writing desk. No tab: the desk has its own place to talk.
 * - idle:      none of these. 點故事 and 閒聊, and the shelf's way into each of the others.
 *
 * Each one other than idle is left through its own exit button.
 */
import type { ChatMode } from './chat'
import { saveSettings, settings } from './settings'

export type Activity = 'idle' | 'listening' | 'discuss' | 'trpg' | 'cowrite'
/** 聊書 and the solo table have no state of their own in the player: they are sat down at. */
export type Seat = '' | 'discuss' | 'trpg' | 'cowrite'

export function sit(seat: Seat) {
  if (settings.seat === seat)
    return
  settings.seat = seat
  saveSettings()
}

export interface ModeRules {
  /** The tabs the dock shows. */
  allowed: ChatMode[]
  /** Tabs that can be looked at but not written in. */
  readOnly: ChatMode[]
}

/** `pair`: the 跑團 is two characters playing, which has no tab of its own in the dock. */
export function modeRules(activity: Activity, pair: boolean, writing: boolean): ModeRules {
  switch (activity) {
    case 'idle': return { allowed: ['story', 'talk'], readOnly: [] }
    case 'listening': return writing ? { allowed: ['story'], readOnly: ['story'] } : { allowed: [], readOnly: [] }
    case 'discuss': return { allowed: ['discuss'], readOnly: [] }
    case 'trpg': return { allowed: pair ? [] : ['trpg'], readOnly: [] }
    case 'cowrite': return { allowed: [], readOnly: [] }
  }
}

/** What the shelf, the chapter panel and the character switch say while they are locked. */
export const LOCKED: Record<Exclude<Activity, 'idle'>, { note: string, tip: string }> = {
  listening: { note: '正在聽', tip: '正在聽故事，先放回書架' },
  discuss: { note: '正在聊', tip: '正在聊書，先按「聊完了」' },
  trpg: { note: '正在跑團', tip: '正在跑團，先離開這一桌' },
  cowrite: { note: '正在寫', tip: '正在寫故事，先離開創作桌' },
}
