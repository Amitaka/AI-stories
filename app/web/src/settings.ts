import { character } from './character'
import type { ChatMode } from './chat'
import type { MusicMode } from './music'
import type { Seat } from './activity'

export type ShelfGroup = 'books'
export type RoomTime = 'day' | 'night'

const settingsKey = `ai-settings-${character.id}`
export const settings = {
  voice: 0.9,
  music: 0.45,
  ambient: 0.35,
  /** Ambient bed picked in the music panel; empty follows the character's own (character.json). */
  ambientSound: '',
  showJa: false,
  dimBox: false,
  hideTop: false,
  /** Keep the chibi work window away; the status line still shows. */
  hideWork: false,
  /** Lock the room to forcedTime instead of following the clock. */
  forceTime: false,
  forcedTime: 'night' as RoomTime,
  typewriter: true,
  autoplay: true,
  musicMode: 'shuffle' as MusicMode,
  lastStory: '',
  /** The AI 自動跑團 game being listened to when the player was closed; it is taken up again on the next start. */
  lastTable: '',
  chatMode: 'story' as ChatMode,
  /** 聊書 or 單人跑團 entered from its entry point; only its exit button gives the room back. */
  seat: '' as Seat,
  shelfTab: 'story' as ChatMode,
  /** Which bookshelf submenus are expanded: books. */
  shelfOpen: { books: true } as Record<ShelfGroup, boolean>,
  /** Categories inside 點的書 the listener opened or closed; one never touched opens only when it holds the open book. */
  shelfCats: {} as Record<string, boolean>,
  version: 2,
}
try {
  const saved = JSON.parse(localStorage.getItem(settingsKey) ?? '{}')
  // Version 2 hides the Japanese line by default; settings saved before that start hidden too.
  if ((saved.version ?? 1) < 2)
    delete saved.showJa
  // The ambient volume used to be the rain volume.
  if ('rain' in saved) {
    saved.ambient ??= saved.rain
    delete saved.rain
  }
  Object.assign(settings, saved, { version: 2 })
}
catch {}
export function saveSettings() {
  try {
    localStorage.setItem(settingsKey, JSON.stringify(settings))
  }
  catch {}
}
