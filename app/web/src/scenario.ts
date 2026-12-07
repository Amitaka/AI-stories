export interface Players { min: number | null, max: number | null, secret: boolean, source: string }
export interface ScenarioSeats { players?: Players, disabled?: boolean, reason?: string }
export function playerCount(p?: Players) {
  return p?.min == null || p.max == null ? '人數還沒確認'
    : `${p.min === p.max ? p.min : `${p.min}～${p.max}`} 位探索者${p.secret ? '・有秘密設定或對抗' : ''}`
}
/** The shelf badge for where a kept scenario came from: pixiv, her own, a file the user brought, or one he wrote at the writing desk. */
export function sourceLabel(source: string) {
  return source === 'pixiv' ? 'pixiv' : source === 'file' ? '匯入' : source === 'cowrite' ? '創作桌' : '原創'
}
/** The link to the original work, named after the site it is on. */
export function originLabel(url: string) {
  return /pixiv\.net/.test(url) ? '在 pixiv 看原作' : /booth\.pm/.test(url) ? '在 BOOTH 看原作' : '看原作'
}
