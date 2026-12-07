export interface Character {
  id: string
  name: string
  accent: string
  room: string
  relations?: Record<string, string>
  background_day: string
  background_night: string
  /** Changes when either room image is saved again; appended to the image URLs. */
  background_version?: string
  /** Default ambient bed, an id from ambient.ts (characters/<id>/character.json). */
  ambient?: string
  /** What she says when a story finishes (from characters/<id>/greetings.json). */
  ending: { novel_more: string, novel_done: string, original: string }
  /** Her line on the title screen, [Japanese, Chinese] (greetings.json "title"). */
  title: [string, string]
}

export const characters: Character[] = await fetch('/api/characters', { cache: 'no-store' }).then(async r => {
  if (!r.ok) throw new Error('人物設定讀取失敗')
  return r.json()
})
const wanted = new URLSearchParams(location.search).get('character') ?? localStorage.getItem('ai-character')
export const character = characters.find(c => c.id === wanted) ?? characters[0]
export const characterPrefix = `/c/${character.id}`
localStorage.setItem('ai-character', character.id)

const nativeFetch = window.fetch.bind(window)
window.fetch = (input, init) => {
  if (typeof input === 'string' && input.startsWith('/api/') && input !== '/api/characters'
    && !input.startsWith('/api/ai-settings') && !input.startsWith('/api/presence')
    && !input.startsWith('/api/stt'))
    input = characterPrefix + input
  return nativeFetch(input, init)
}
