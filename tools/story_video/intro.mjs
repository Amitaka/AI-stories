// Puts an animated title card in front of a recorded 跑團 video. See docs/story-video.md.
//
//   node tools/story_video/intro.mjs --table <跑團記錄的編號> [--character claude] [--title "媽媽"] [--script hant|hans]
//        [--in <影片>] [--out <影片>]
//
// The card is rendered frame by frame from intro.html and cross-fades into the video. The whole
// video is encoded again with it (about a third of its length), so run this in the background;
// make.mjs puts the card in while it converts a new recording, which costs nothing extra.
import { spawn } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { findBrowser, launch, sleep } from './cdp.mjs'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(HERE, '../..')
const W = 1920, H = 1080, FPS = 30
/** How long the card runs, the cross-fade at its end included. */
const CARD_S = 6.2, FADE_S = 1
/** The recording opens on the player's title screen fading away; the video is joined after this much of it. */
const SKIP_S = 0.3

function run(cmd, cmdArgs) {
  return new Promise((res, rej) => {
    const p = spawn(cmd, cmdArgs, { stdio: ['ignore', 'ignore', 'pipe'] })
    let err = ''
    p.stderr.on('data', d => { err += d; if (err.length > 2e6) err = err.slice(-1e6) })
    p.on('error', rej)
    p.on('close', code => code === 0 ? res(err) : rej(new Error(`${cmd} 失敗：${err.slice(-800)}`)))
  })
}

/** What the card says for a 跑團記錄. table: { title, credit, sheet, second_sheet }, title: the Chinese
 *  title or undefined. secondName: the second player of an AI 三人跑團, who plays second_sheet. */
export function tableIntro({ table, host, guestName, secondName, title, script = 'hant', toHans }) {
  const t = script === 'hans' ? toHans : s => s
  const zh = title?.replace(/[{}]/g, '')
  const plays = sheet => sheet?.name ? t(`飾 ${sheet.name}`) : ''
  return {
    script, accent: host.accent || '#d99058', label: t(secondName ? 'AI 三人跑團' : 'AI 自動跑團'),
    // The scenario's own title stays as written, under the Chinese one when there is one.
    title: zh ? t(zh) : table.title, ja: zh ? table.title : '',
    cast: [[t('主持人'), host.name, ''], [t('探索者'), guestName, plays(table.sheet)],
      ...(secondName ? [[t('探索者'), secondName, plays(table.second_sheet)]] : [])],
    credit: table.credit?.author ? `${t('劇本')}　${table.credit.author}（pixiv）` : t(`原創劇本　${host.name}`),
  }
}

async function renderFrames(data, dir) {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-story-intro-'))
  const page = await launch(findBrowser('chrome', 'edge'), profile, ['--headless=new', '--disable-gpu', '--hide-scrollbars',
    '--force-device-scale-factor=1', '--allow-file-access-from-files', `--window-size=${W},${H}`])
  try {
    await page.send('Page.enable')
    await page.send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false })
    await page.send('Page.navigate', { url: pathToFileURL(path.join(HERE, 'intro.html')).href })
    for (let i = 0; i < 60 && !await page.evaluate(`typeof render === 'function' && document.readyState === 'complete'`).catch(() => false); i++) await sleep(250)
    await page.evaluate(`render(${JSON.stringify(data)})`)
    const frames = Math.round(CARD_S * FPS)
    for (let i = 0; i < frames; i++) {
      await page.evaluate(`seek(${(i / FPS) * 1000})`)
      const shot = await page.send('Page.captureScreenshot', { format: 'png', clip: { x: 0, y: 0, width: W, height: H, scale: 1 } })
      fs.writeFileSync(path.join(dir, `f${String(i).padStart(4, '0')}.png`), Buffer.from(shot.data, 'base64'))
    }
  }
  finally {
    await page.close()
    fs.rmSync(profile, { recursive: true, force: true })
  }
}

/**
 * The ffmpeg arguments that put the card in front of `input` in one encode: the card's frames,
 * then the recording from `start` seconds (plus SKIP_S) on, cross-faded. Everything is encoded
 * together, so the video is one stream from its first frame; a card encoded apart and joined to
 * a copied video leaves two sets of stream headers in the file, and some players stall on that.
 */
export function introArgs(frames, input, start = 0) {
  const lead = CARD_S - FADE_S
  return [
    '-framerate', String(FPS), '-i', path.join(frames, 'f%04d.png'), '-ss', (start + SKIP_S).toFixed(2), '-i', input,
    '-filter_complex',
    `[0:v]scale=${W}:${H}:in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p,fps=${FPS},settb=AVTB[card];`
      + `[1:v]setpts=PTS-STARTPTS,fps=${FPS},scale=${W}:${H}:flags=lanczos,format=yuv420p,settb=AVTB[main];`
      + `[card][main]xfade=transition=fade:duration=${FADE_S}:offset=${lead},format=yuv420p[v];`
      // The card itself is silent; the sound comes in with the room. A recording's audio is stamped in
      // milliseconds, and the silence put in front of it then comes out with timestamps one sample
      // apart followed by a jump, which stalls some players on the card; so the samples are made
      // continuous first and counted out again at the end.
      + `[1:a]aresample=48000:async=1:first_pts=0,afade=t=in:d=0.6,adelay=${Math.round(lead * 1000)}:all=1,asetpts=N/SR/TB[a]`,
    '-map', '[v]', '-map', '[a]', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
  ]
}
/** The encoder settings every video of the tool is written with. */
export const ENCODE = ['-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-profile:v', 'high', '-pix_fmt', 'yuv420p',
  '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart']
/** The card is silent for this long, which a check for silent stretches should not report. */
export const INTRO_SILENT_S = CARD_S

/** Renders the card's frames into a new temp folder and returns it; the caller removes it. */
export async function cardFrames(data) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-story-intro-frames-'))
  await renderFrames(data, dir)
  return dir
}

/** Writes `output`: the card, then `input` from SKIP_S on, encoded again as one video. `output` may be `input`. */
export async function addIntro(input, output, data) {
  // An ASCII path for the result while it is written; the temp folders are removed afterwards.
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-story-intro-work-'))
  const frames = await cardFrames(data)
  try {
    await run('ffmpeg', ['-v', 'error', '-y', ...introArgs(frames, input), ...ENCODE, path.join(tmp, 'out.mp4')])
    // Across drives a rename fails, so the result is copied into place.
    fs.copyFileSync(path.join(tmp, 'out.mp4'), output)
  }
  finally {
    fs.rmSync(tmp, { recursive: true, force: true })
    fs.rmSync(frames, { recursive: true, force: true })
  }
}

// ---- command line ------------------------------------------------------------------------
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const fail = (msg) => { console.error(`\n錯誤：${msg}`); process.exit(1) }
  const args = {}
  const argv = process.argv.slice(2)
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i], val = () => argv[++i]
    if (a === '--character' || a === '-c') args.character = val()
    else if (a === '--table') args.table = val()
    else if (a === '--title') args.title = val()
    else if (a === '--script') args.script = val()
    else if (a === '--in') args.in = val()
    else if (a === '--out') args.out = val()
    else fail(`看不懂的參數 ${a}`)
  }
  if (!args.table) fail('要給 --table <跑團記錄的編號>')
  if (args.script && !['hant', 'hans'].includes(args.script)) fail('--script 只能是 hant（繁體）或 hans（简体）')
  const c = args.character || process.env.AI_CHARACTER || 'claude'
  const read = f => { try { return JSON.parse(fs.readFileSync(f, 'utf8')) } catch { return null } }
  const host = read(path.join(ROOT, 'characters', c, 'character.json')) ?? fail(`沒有人物 ${c}`)
  // AI 自動跑團 and AI 三人跑團 keep their records apart.
  const game = ['auto', 'trio'].map(d => read(path.join(ROOT, 'characters', c, 'stories/_trpg', d, 'records', `${args.table}.json`))).find(Boolean)
    ?? fail(`找不到跑團記錄 ${args.table}`)
  const nameOf = id => read(path.join(ROOT, 'characters', id, 'character.json'))?.name ?? id
  const guestName = nameOf(game.guest), secondName = game.second ? nameOf(game.second) : undefined
  const script = args.script ?? 'hant'
  const toHans = script === 'hans' ? await (await import('./hans.mjs')).hansConverter().catch(e => fail(e.message)) : null
  const name = `跑團-${(args.title ?? game.title).replace(/[{}]/g, '').replace(/[\\/:*?"<>|]/g, '_').trim()}${script === 'hans' ? '-简体' : ''}`
  const dir = path.join(ROOT, 'characters', c, 'output', 'video')
  const input = path.resolve(args.in ?? path.join(dir, `${name}.mp4`))
  const output = path.resolve(args.out ?? path.join(dir, `${name}-片頭版.mp4`))
  if (!fs.existsSync(input)) fail(`找不到影片 ${input}`)
  const table = { title: game.title, sheet: game.sheet, second_sheet: game.user_sheet, credit: game.scenario?.credit }
  console.log('整支影片會連同片頭重新編碼，約需片長的三分之一…')
  await addIntro(input, output, tableIntro({ table, host, guestName, secondName, title: args.title, script, toHans })).catch(e => fail(e.message))
  console.log(`加上片頭：${output}`)
  process.exit(0)
}
