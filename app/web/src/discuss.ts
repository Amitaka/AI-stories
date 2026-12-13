/** Shared discussion copy and the book-local HTTP interface. */
export const DISCUSS_TEXT = {
  tab: '聊書', placeholder: '說說你的想法，或問她怎麼看…', reset: '重新聊一次',
  resetTip: '這次聊的先記進讀後筆記，再從頭聊這本書', ending: '聊聊這本書',
  open: '聊聊這本', resume: '繼續聊', books: '聊聊聽過的書', discussed: '聊過',
  notes: '讀後筆記', save: '儲存筆記', clear: '清除筆記', loading: '讀取中…',
  saved: '已儲存', cleared: '已清除', failure: '現在沒辦法開始聊這本書，等一下再試試。',
  notesFailure: '讀後筆記讀取或儲存失敗，等一下再試試。', limit: '最多 1500 字',
  busy: '她還在翻書準備，等一下就好。',
  unsaved: '讀後筆記還沒儲存，確定要關閉嗎？',
  range: '她手上的原文', rangeTip: '她手上只拿著一部分原文。選一集，她就翻回那一集再聊。',
  recent: '最近聽的段落',
}

/** One heard 集 and how much of its script she holds: all of it, some parts, or only a digest. */
export interface DiscussEpisode { episode: number, first: number, last: number, text: 'full' | 'part' | 'none' }
/** `limited`: the heard script exceeds what she can hold, so the 集 she turns back to matters. */
export type DiscussScope = 'full' | 'episode' | 'overview'
export interface DiscussRange { story_id: string, scope: DiscussScope, limited: boolean, focus: number | null, episodes: DiscussEpisode[] }

export async function focusDiscussion(story_id: string, episode: number | null, scope?: DiscussScope): Promise<DiscussRange> {
  const r = await fetch('/api/discuss/focus', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ story_id, episode, scope }),
  })
  const data = await r.json()
  if (!r.ok || !data.ok) throw new Error(data.reason === 'busy' ? DISCUSS_TEXT.busy : DISCUSS_TEXT.failure)
  return data.range
}

export interface DiscussBook {
  story_id: string
  title: string
  has_history: boolean
  has_notes: boolean
  notes_updated: string | null
  last: string
}
export interface DiscussState { story_id: string | null, title: string | null, books: DiscussBook[], notes_books?: DiscussBook[], range?: DiscussRange | null }

export async function discussionBooks(): Promise<DiscussState> {
  const r = await fetch('/api/discuss', { cache: 'no-store' })
  if (!r.ok) throw new Error(DISCUSS_TEXT.failure)
  return r.json()
}

export async function openDiscussion(story_id: string) {
  const r = await fetch('/api/discuss/open', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ story_id }),
  })
  const data = await r.json()
  if (!r.ok || !data.ok) throw new Error(data.reason === 'busy' ? DISCUSS_TEXT.busy : DISCUSS_TEXT.failure)
}

/** 「聊完了」: she writes the rest of this talk into her notes now, so small talk picks up from it. */
export function finishDiscussion() {
  // keepalive: it is also sent on the way out to another character's room.
  fetch('/api/discuss/finish', { method: 'POST', keepalive: true }).catch(() => {})
}

export async function bookNotes(story_id: string, method = 'GET', text = '') {
  const r = await fetch(`/api/stories/${encodeURIComponent(story_id)}/discuss/notes`, {
    method, headers: { 'Content-Type': 'application/json' },
    ...(method === 'PUT' ? { body: JSON.stringify({ text }) } : {}),
  })
  if (!r.ok) throw new Error(DISCUSS_TEXT.notesFailure)
  return r.json() as Promise<{ text?: string }>
}
