import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { findBrowser, launch, sleep } from './cdp.mjs'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

// ---- the player settings saved in Edge (Start-AI.cmd opens the player in Edge's Default profile) ----
export async function readUserSettings(c, ORIGIN, log, launchBrowser = launch) {
  const src = path.join(process.env.LOCALAPPDATA || '', 'Microsoft/Edge/User Data/Default/Local Storage/leveldb')
  const edge = findBrowser('edge')
  const none = { settings: null, script: 'hant' }
  if (!edge || !fs.existsSync(src)) return none
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-story-settings-'))
  const dst = path.join(tmp, 'Default/Local Storage/leveldb')
  fs.mkdirSync(dst, { recursive: true })
  for (const f of fs.readdirSync(src))
    if (f !== 'LOCK') try { fs.copyFileSync(path.join(src, f), path.join(dst, f)) } catch {}
  let page
  try {
    page = await launchBrowser(edge, tmp, ['--headless=new', '--disable-gpu'], `${ORIGIN}/api/status`)
    // Until the page is on the player's origin (a blank or error document has no localStorage).
    for (let i = 0; i < 40 && await page.evaluate('location.origin').catch(() => '') !== ORIGIN; i++) {
      await sleep(500)
      if (i % 8 === 7) await page.evaluate(`location.replace(${JSON.stringify(`${ORIGIN}/api/status`)}); true`).catch(() => {})
    }
    const [raw, script] = await page.evaluate(`[localStorage.getItem(${JSON.stringify(`ai-settings-${c}`)}), localStorage.getItem('ui-script')]`)
    return { settings: raw ? JSON.parse(raw) : null, script: script === 'hans' ? 'hans' : 'hant' }
  }
  catch (e) { log('讀不到 Edge 裡的播放器設定：', e.message); return none }
  finally {
    await page?.close()
    fs.rmSync(tmp, { recursive: true, force: true })
  }
}

/** Where a character's floating pet (GPT's cloud) sits in her setup_reference.png, as fractions
 *  [left, top, right, bottom], from the slots on the rig's `pet` bone; null without one. Covers
 *  leave the pet out. */
export function petBox(c) {
  let rig
  try { rig = JSON.parse(fs.readFileSync(path.join(ROOT, 'characters', c, 'spine_rig/character.json'), 'utf8')) } catch { return null }
  const bones = new Map(rig.bones.map(b => [b.name, b]))
  if (!bones.has('pet')) return null
  let x = 0, y = 0
  for (let b = bones.get('pet'); b; b = bones.get(b.parent)) { x += b.x ?? 0; y += b.y ?? 0 }
  const skin = rig.skins?.[0]?.attachments ?? {}
  const boxes = rig.slots.filter(s => s.bone === 'pet').flatMap(s => Object.values(skin[s.name] ?? {}))
    .filter(a => a.type === 'region' || a.width)
    .map(a => [x + (a.x ?? 0) - a.width / 2, y + (a.y ?? 0) - a.height / 2, x + (a.x ?? 0) + a.width / 2, y + (a.y ?? 0) + a.height / 2])
  if (!boxes.length) return null
  const { x: sx = 0, y: sy = 0, width, height } = rig.skeleton
  // Room for the pet's float, and the soft edge of the drawing.
  const pad = 16
  const [l, b, r, t] = [Math.min(...boxes.map(v => v[0])) - pad, Math.min(...boxes.map(v => v[1])) - pad, Math.max(...boxes.map(v => v[2])) + pad, Math.max(...boxes.map(v => v[3])) + pad]
  const fx = v => Math.min(1, Math.max(0, (v - sx) / width)), fy = v => Math.min(1, Math.max(0, 1 - (v - sy) / height))
  return [fx(l), fy(t), fx(r), fy(b)]
}


