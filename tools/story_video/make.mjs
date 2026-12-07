// Records a book from the player as a 1920x1080 MP4 and makes its cover. See docs/story-video.md.
//
//   node tools/story_video/make.mjs --story <id> [--character claude] [--hooks "a|b|c"] [--title "{AI} 小說的辨別方法"]
//   node tools/story_video/make.mjs --story <id> --guest <人物>   (一起聽：客人從第一句就在房間裡)
//   node tools/story_video/make.mjs --table <跑團記錄的編號> [--character claude] [--hooks ...] [--title ...]
//        [--script hant|hans|both] [--episode N] [--cover-only] [--no-cover] [--no-intro] [--keep-opening] [--keep-raw] [--time day|night] [--out <dir>]
import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import readline from 'node:readline/promises'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { findBrowser, launch, sleep } from './cdp.mjs'
import { hansConverter } from './hans.mjs'
import { petBox, readUserSettings } from './player-tools.mjs'
import { cardFrames, ENCODE, INTRO_SILENT_S, introArgs, tableIntro } from './intro.mjs'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(HERE, '../..')
const W = 1920, H = 1080
const log = (...a) => console.log(new Date().toTimeString().slice(0, 8), ...a)
// Node's fs.rmSync mishandles non-ASCII paths on Windows (it can skip the file or kill the process);
// book titles are Chinese, so single files are removed with unlinkSync.
const removeFile = (f) => { try { fs.unlinkSync(f) } catch (e) { if (e.code !== 'ENOENT') throw e } }
const fail = (msg) => { console.error(`\n錯誤：${msg}`); process.exit(1) }

// ---- arguments ---------------------------------------------------------------------------
const args = { hooks: null }
const argv = process.argv.slice(2)
for (let i = 0; i < argv.length; i++) {
  const a = argv[i], val = () => argv[++i]
  if (a === '--character' || a === '-c') args.character = val()
  else if (a === '--story' || a === '-s') args.story = val()
  else if (a === '--table') args.table = val()
  else if (a === '--guest') args.guest = val()
  else if (a === '--hooks') args.hooks = val().split('|').map(s => s.trim()).filter(Boolean)
  else if (a === '--title') args.title = val()
  else if (a === '--time') args.time = val()
  else if (a === '--script') args.script = val()
  else if (a === '--episode') args.episode = Number(val())
  else if (a === '--out') args.out = val()
  else if (a === '--cover-only') args.coverOnly = true
  else if (a === '--no-cover') args.noCover = true
  else if (a === '--no-intro') args.noIntro = true
  else if (a === '--keep-opening') args.keepOpening = true
  else if (a === '--keep-raw') args.keepRaw = true
  else fail(`看不懂的參數 ${a}`)
}
if (args.time && !['day', 'night'].includes(args.time)) fail('--time 只能是 day 或 night')
if (args.episode !== undefined && !(Number.isInteger(args.episode) && args.episode >= 1)) fail('--episode 要給第幾集（從 1 開始的整數）')
if (args.table && (args.story || args.episode)) fail('--table 錄的是一整份跑團記錄，不能和 --story、--episode 一起用')
if (args.guest && args.table) fail('--guest 是一起聽故事的客人；跑團記錄的客人已經記在記錄裡')
if (args.script && !['hant', 'hans', 'both'].includes(args.script)) fail('--script 只能是 hant（繁體）、hans（简体）或 both（兩版都錄）')

const config = (() => { try { return JSON.parse(fs.readFileSync(path.join(ROOT, 'app/config.json'), 'utf8')) } catch { return {} } })()
const ORIGIN = `http://127.0.0.1:${config.port || 7871}`

// ---- server ------------------------------------------------------------------------------
async function serverUp() {
  try { return (await (await fetch(`${ORIGIN}/api/status`, { signal: AbortSignal.timeout(2000) })).json()).app === 'ai-storys' }
  catch { return false }
}
async function ensureServer() {
  if (await serverUp()) return
  log('伺服器沒在跑，用 tools/start_app.ps1 -NoBrowser 啟動')
  // No inherited pipes: the detached server would hold them open and keep a caller's pipeline waiting.
  const r = spawnSync('powershell.exe', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', path.join(ROOT, 'tools/start_app.ps1'), '-NoBrowser'], { stdio: 'ignore', timeout: 180000 })
  if (r.status !== 0 || !await serverUp()) fail('伺服器啟動失敗，請看 app/server/server-error.log，或雙擊 Start-AI.cmd')
}
const api = async (c, p, init) => {
  const r = await fetch(`${ORIGIN}/c/${c}/api${p}`, init)
  if (!r.ok) throw new Error(`${p}: ${r.status}`)
  return r.json()
}

// ---- recording ---------------------------------------------------------------------------
/** range: null for the whole book, or the items [start, end) of the one episode to record.
 *  table: the id of the AI 自動跑團 or AI 三人跑團 record on the table to record instead of a book. */
/** guest: 一起聽 — the visit is saved in the page as one already listening, so she is in the room
 *  from the first line without an entrance. */
async function record(c, storyId, settings, script, raw, range, table, guest) {
  const exe = findBrowser('chrome', 'edge')
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-story-rec-'))
  const page = await launch(exe, profile, [
    '--autoplay-policy=no-user-gesture-required', '--auto-accept-this-tab-capture',
    '--disable-background-timer-throttling', '--disable-renderer-backgrounding',
    '--disable-backgrounding-occluded-windows', '--disable-features=CalculateNativeWinOcclusion',
    '--force-device-scale-factor=1', '--hide-scrollbars',
    '--window-position=60,40', `--window-size=${W},${H + 80}`, `--app=${ORIGIN}/api/status`,
  ])
  const fd = fs.openSync(raw, 'w')
  try {
    await page.send('Runtime.enable')
    await page.send('Page.enable')
    const patterns = []
    // Replaying a finished book from the top opens with her line about telling it again; skip it.
    if (!args.keepOpening && !table) patterns.push({ urlPattern: '*/reread*' })
    // A record: the player is told nothing of it has been heard, so it takes the game up from its
    // first line the way it resumes one left half heard; where the listener really is stays as it was.
    if (table) patterns.push({ urlPattern: `*/api/${tableMode}`, requestStage: 'Response' }, { urlPattern: `*/api/${tableMode}/state`, requestStage: 'Response' },
      { urlPattern: `*/api/${tableMode}/heard` })
    // One episode: the player is handed the book cut off after that episode and told it stopped
    // at the episode's first line, so it plays just that stretch and shows its ending card. Its
    // progress reports are swallowed; otherwise the server would count the book as heard to the end.
    if (range) patterns.push({ urlPattern: `*/api/stories/${storyId}`, requestStage: 'Response' }, { urlPattern: `*/api/stories/${storyId}/progress` })
    if (patterns.length) {
      await page.send('Fetch.enable', { patterns })
      page.on((m) => {
        if (m.method !== 'Fetch.requestPaused') return
        const { requestId, request, responseStatusCode } = m.params
        const answer = obj => page.send('Fetch.fulfillRequest', { requestId, responseCode: 200,
          responseHeaders: [{ name: 'Content-Type', value: 'application/json' }], body: Buffer.from(JSON.stringify(obj)).toString('base64') })
        if (responseStatusCode === undefined) { void answer(request.url.includes('/reread') ? { lines: [] } : request.url.endsWith('/heard') ? { ok: true } : {}); return }
        void (async () => {
          const r = await page.send('Fetch.getResponseBody', { requestId })
          const got = JSON.parse(Buffer.from(r.body, r.base64Encoded ? 'base64' : 'utf8').toString('utf8'))
          if (table) await answer(got.state?.id === table ? { ...got, state: withoutRecaps({ ...got.state, heard: 0 }) } : got)
          else await answer({ ...got, items: got.items.slice(0, range.end), progress: { index: range.start, finished: false } })
        })().catch(() => page.send('Fetch.continueRequest', { requestId }))
      })
    }
    await sleep(1200)
    await page.evaluate(`localStorage.setItem('ai-character', ${JSON.stringify(c)});
      localStorage.setItem('ui-script', ${JSON.stringify(script)});
      localStorage.setItem(${JSON.stringify(`ai-settings-${c}`)}, ${JSON.stringify(JSON.stringify(settings))});
      ${guest ? `localStorage.setItem('together-chat', 'often');
      localStorage.setItem(${JSON.stringify(`together-visit:${c}`)}, ${JSON.stringify(JSON.stringify({ host: c, guest, story_id: storyId, heard_from: range?.start ?? 0, status: 'listening' }))});` : ''}
      true`)
    await page.send('Page.navigate', { url: `${ORIGIN}/?character=${encodeURIComponent(c)}${table ? '' : `&story=${encodeURIComponent(storyId)}`}` })
    let titleUp = false
    for (let i = 0; i < 60 && !(titleUp = await page.evaluate(`!!document.querySelector('#splash')`).catch(() => false)); i++) await sleep(500)
    if (!titleUp) throw new Error('播放器的標題畫面沒有出現')
    // The mouse resting over the window must not show in the video: the capture is asked to leave
    // the pointer out, and the page draws none in case the browser ignores that.
    // The original's pictures stay out of a video: showing them in the listener's own player and
    // putting them in a video that may be published are different decisions.
    await page.evaluate(`document.head.append(Object.assign(document.createElement('style'), { textContent: '*, *::before, *::after { cursor: none !important; } #figure { display: none !important; }' })); true`)
    await sleep(2000)

    // Viewport exactly W x H.
    const { windowId } = await page.send('Browser.getWindowForTarget')
    for (let i = 0; i < 4; i++) {
      const [iw, ih] = await page.evaluate('[innerWidth, innerHeight]')
      if (iw === W && ih === H) break
      const { bounds } = await page.send('Browser.getWindowBounds', { windowId })
      await page.send('Browser.setWindowBounds', { windowId, bounds: { width: bounds.width + W - iw, height: bounds.height + H - ih } })
      await sleep(600)
    }
    const vp = await page.evaluate('[innerWidth, innerHeight]')
    if (vp[0] !== W || vp[1] !== H) log(`注意：視窗內容是 ${vp[0]}×${vp[1]}，輸出時會縮放成 ${W}×${H}`)

    let bytes = 0, finished = false
    await page.send('Runtime.addBinding', { name: 'recChunk' })
    page.on((m) => {
      if (m.method !== 'Runtime.bindingCalled' || m.params.name !== 'recChunk') return
      if (m.params.payload === 'END') { finished = true; return }
      const b = Buffer.from(m.params.payload, 'base64'); fs.writeSync(fd, b); bytes += b.length
    })
    await page.evaluate(`(async () => {
      const stream = await navigator.mediaDevices.getDisplayMedia({
        video: { width: ${W}, height: ${H}, frameRate: { ideal: 30, max: 30 }, cursor: 'never' },
        audio: { suppressLocalAudioPlayback: true, echoCancellation: false, noiseSuppression: false, autoGainControl: false, sampleRate: 48000, channelCount: 2 },
        preferCurrentTab: true, selfBrowserSurface: 'include', surfaceSwitching: 'exclude',
      })
      if (!stream.getAudioTracks().length) throw new Error('沒有擷取到分頁聲音')
      stream.getVideoTracks()[0].contentHint = 'detail'
      const rec = new MediaRecorder(stream, { mimeType: 'video/webm;codecs=vp9,opus', videoBitsPerSecond: 10000000, audioBitsPerSecond: 256000 })
      let chain = Promise.resolve()
      rec.ondataavailable = (e) => { chain = chain.then(async () => {
        if (!e.data.size) return
        const b = new Uint8Array(await e.data.arrayBuffer()); let s = ''
        for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000))
        window.recChunk(btoa(s))
      }) }
      rec.onstop = () => { chain = chain.then(() => window.recChunk('END')) }
      window.__rec = rec; window.__recStart = performance.now(); rec.start(2000)
    })()`, { userGesture: true })
    await sleep(1500)

    // A real click on the title screen unlocks audio and opens the book.
    const [x, y] = await page.evaluate(`(() => { const r = document.querySelector('#splash').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2] })()`)
    for (const type of ['mousePressed', 'mouseReleased'])
      await page.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 })
    const clickAt = await page.evaluate('(performance.now() - window.__recStart) / 1000')
    log('開始錄影（錄影期間別把那個視窗最小化，遮住沒關係）')

    let lastText = '', lastChange = Date.now(), endedAt = 0, lastLog = 0, problem = ''
    while (true) {
      await sleep(3000)
      const st = await page.evaluate(`({ ended: !document.querySelector('#ending').hidden, zh: document.querySelector('#zh')?.textContent ?? '' })`).catch(() => null)
      if (!st) { problem = '播放器頁面沒有回應'; break }
      if (st.zh !== lastText) { lastText = st.zh; lastChange = Date.now() }
      if (st.zh.includes('出了點狀況') || st.zh.includes('出了点状况')) { problem = `播放器出錯：${st.zh}`; break }
      if (Date.now() - lastLog > 60000) { lastLog = Date.now(); log(`${(bytes / 1e6).toFixed(0)}MB  ${st.zh.slice(0, 32)}`) }
      if (st.ended && !endedAt) { endedAt = Date.now(); log(table ? '這一團播完了' : '故事播完了') }
      if (endedAt && Date.now() - endedAt > 6000) break
      if (!endedAt && Date.now() - lastChange > 240000) { problem = '字幕四分鐘沒有變化，播放可能卡住了'; break }
    }
    await page.evaluate('window.__rec.stop(); true').catch(() => {})
    for (let i = 0; i < 150 && !finished; i++) await sleep(200)
    if (problem) throw new Error(problem)
    return { clickAt }
  }
  finally {
    fs.closeSync(fd)
    await page.close()
    fs.rmSync(profile, { recursive: true, force: true })
  }
}

// ---- ffmpeg ------------------------------------------------------------------------------
function run(cmd, cmdArgs) {
  return new Promise((res, rej) => {
    const p = spawn(cmd, cmdArgs, { stdio: ['ignore', 'ignore', 'pipe'] })
    let err = ''
    p.stderr.on('data', d => { err += d; if (err.length > 2e6) err = err.slice(-1e6) })
    p.on('error', rej)
    p.on('close', code => code === 0 ? res(err) : rej(new Error(`${cmd} 失敗：${err.slice(-800)}`)))
  })
}
function duration(file) {
  const r = spawnSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', file], { encoding: 'utf8' })
  return Number(r.stdout.trim()) || 0
}

// ---- 简体 ---------------------------------------------------------------------------------
const SCRIPT_NAME = { hant: '繁體', hans: '简体' }
/** The suggested video title and description sit beside the video as <書名>-上架文字.txt, written
 *  in 繁體 (the story-video skill does it). The 简体 video gets a converted copy; the Japanese
 *  title, author and site names in it stay as written. */
const LISTING = '-上架文字.txt'
function convertListing(plain, meta, toHans) {
  const from = `${plain}${LISTING}`
  if (!fs.existsSync(from)) return
  const keep = [meta.title_ja, meta.source?.title, meta.source?.author, '小説家になろう', 'カクヨム']
    .filter(Boolean).sort((a, b) => b.length - a.length).map(s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  const text = fs.readFileSync(from, 'utf8')
  // split() with a capture group returns the kept names at the odd positions.
  const out = text.split(new RegExp(`(${keep.join('|')})`)).map((s, i) => i % 2 ? s : toHans(s)).join('')
  const to = `${baseFor(plain, 'hans')}${LISTING}`
  fs.writeFileSync(to, out)
  log(`上架文字：${to}（简体，由繁體版轉換）`)
}

// ---- cover -------------------------------------------------------------------------------
/** plain: the 繁體 output path without extension; the 简体 files add a suffix to it. */
const baseFor = (plain, script) => script === 'hans' ? `${plain}-简体` : plain
async function makeCover(c, ch, meta, settings, minutes, plain, script, lockTime, toHans) {
  const base = baseFor(plain, script)
  const notes = `${base}-封面.json`
  const read = f => { try { return JSON.parse(fs.readFileSync(f, 'utf8')) } catch { return null } }
  // Titles and hooks are kept as written (繁體) and converted when drawn, so a 简体 cover without
  // notes of its own starts from the 繁體 one's.
  const saved = read(notes) ?? (script === 'hans' ? read(`${plain}-封面.json`) : null) ?? {}
  const t = script === 'hans' ? toHans : s => s
  const hooks = args.hooks ?? saved.hooks ?? []
  const title = args.title ?? saved.title ?? (meta.kind === 'table' ? meta.title_ja : meta.title)
  // A re-made cover keeps the room the video was recorded in; a recording is in the night room
  // unless --time says otherwise.
  const time = lockTime ?? saved.time ?? 'night'
  const charDir = path.join(ROOT, 'characters', c)
  const url = p => pathToFileURL(path.join(charDir, p)).href
  const SITES = { syosetu: '小説家になろう', kakuyomu: 'カクヨム', cowrite: '一起寫故事' }
  const src = meta.source ?? {}
  // The work's own title is already on the cover as the Japanese title; only name it when it differs.
  const shortWork = t => [...t].length > 28 ? `${[...t].slice(0, 27).join('').trim()}…` : t
  const work = src.title && src.title !== meta.title_ja ? `〈${shortWork(src.title)}〉` : ''
  // The Japanese author, work and site names stay as written in either script.
  const players = meta.secondName ? `*${meta.guestName}*、*${meta.secondName}*` : `*${meta.guestName}*`
  const credit = meta.kind === 'table'
    ? (src.author ? `${t('劇本')}｜*${src.author}*・pixiv` : t(`原創劇本・*${ch.name}*`))
    : SITES[meta.kind]
    ? `${t('原作')}｜*${src.author ?? ''}*${work}・${SITES[meta.kind]}`
    : t(`原創故事・*${ch.name}*`)
  const data = {
    script,
    accent: ch.accent || '#d99058',
    label: t(meta.kind === 'table' ? (meta.second ? 'AI 三人跑團' : 'AI 自動跑團')
      : `${ch.name} 說書・${ch.room ?? ''}${args.episode ? `・第 ${args.episode} 集` : ''}`),
    background: url(ch[time === 'day' ? 'background_day' : 'background_night']),
    art: url('spine_rig/setup_reference.png'),
    ...(meta.guest ? { art2: pathToFileURL(path.join(ROOT, 'characters', meta.guest, 'spine_rig/setup_reference.png')).href, art2Scale: (meta.guestHeight || 1) / (ch.height || 1), petBox2: petBox(meta.guest) } : {}),
    ...(meta.second ? { art3: pathToFileURL(path.join(ROOT, 'characters', meta.second, 'spine_rig/setup_reference.png')).href, art3Scale: (meta.secondHeight || 1) / (ch.height || 1), petBox3: petBox(meta.second) } : {}),
    petBox: petBox(c),
    title: t(title), titleJa: meta.title_ja ?? '', hooks: hooks.map(t), chips: (meta.genres ?? []).map(t),
    // Who plays whom is a footer line: the label stays short enough for the narrow text column.
    lines: [...(meta.kind === 'table' ? [t(`*${ch.name}* 主持・${players} 扮演探索者`)]
      : meta.guest ? [t(`*${ch.name}* 說書・*${meta.guestName}* 一起聽`)] : []), t(`${meta.kind === 'table' ? '日文語音' : '日文朗讀'}・${settings?.showJa ? '中日字幕' : '中文字幕'}・約 ${minutes} 分鐘`), credit],
  }
  const exe = findBrowser('chrome', 'edge')
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-story-cover-'))
  const page = await launch(exe, profile, ['--headless=new', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1',
    '--allow-file-access-from-files', `--window-size=${W},${H}`])
  try {
    await page.send('Page.enable')
    await page.send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false })
    await page.send('Page.navigate', { url: pathToFileURL(path.join(HERE, 'cover.html')).href })
    for (let i = 0; i < 60 && !await page.evaluate(`typeof render === 'function' && document.readyState === 'complete'`).catch(() => false); i++) await sleep(250)
    const fit = await page.evaluate(`render(${JSON.stringify(data)})`)
    if (fit.textBottom > fit.limit) log('注意：封面文字太多，下緣碰到了頁尾')
    await sleep(300)
    const shot = await page.send('Page.captureScreenshot', { format: 'png', clip: { x: 0, y: 0, width: W, height: H, scale: 1 } })
    fs.writeFileSync(`${base}-封面.png`, Buffer.from(shot.data, 'base64'))
  }
  finally {
    await page.close()
    fs.rmSync(profile, { recursive: true, force: true })
  }
  // YouTube thumbnails must stay under 2MB.
  for (const q of [2, 3, 5, 8]) {
    await run('ffmpeg', ['-v', 'error', '-y', '-i', `${base}-封面.png`, '-q:v', String(q), `${base}-封面.jpg`])
    if (fs.statSync(`${base}-封面.jpg`).size < 2e6) break
  }
  fs.writeFileSync(notes, JSON.stringify({ title, hooks, time }, null, 2))
  log(`封面：${base}-封面.png / .jpg（${SCRIPT_NAME[script]}，${time === 'day' ? '白天' : '夜晚'}房間）`)
}

// ---- main --------------------------------------------------------------------------------
async function pickStory(c) {
  const list = await api(c, '/stories')
  const items = (Array.isArray(list) ? list : list.stories ?? []).filter(s => !s.error)
  if (!items.length) fail(`${c} 的書架是空的`)
  items.forEach((s, i) => console.log(`${String(i + 1).padStart(3)}. ${s.title}  (${s.id})`))
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout })
  const n = Number(await rl.question('要錄哪一本？輸入編號：'))
  rl.close()
  if (!items[n - 1]) fail('沒有這個編號')
  return items[n - 1].id
}

const c = args.character || process.env.AI_CHARACTER || 'claude'
const charFile = path.join(ROOT, 'characters', c, 'character.json')
if (!fs.existsSync(charFile)) fail(`沒有人物 ${c}`)
const ch = JSON.parse(fs.readFileSync(charFile, 'utf8'))
if (spawnSync('ffmpeg', ['-version']).status !== 0) fail('找不到 ffmpeg（需要在 PATH 裡）')
if (!findBrowser('chrome', 'edge')) fail('找不到 Chrome 或 Edge')

// The cover alone needs no server once the video exists; everything else asks the player API.
// A 跑團記錄 is recorded off the table: it is brought back there first (the server refuses while
// an unfinished game is on it), and what the page may see of it stands in for a book's meta.
let table = null
// AI 自動跑團 and AI 三人跑團 keep their records apart and answer on their own API; the player
// remembers a 三人跑團 left on the table as `trio:<id>`.
const tableMode = args.table && fs.existsSync(path.join(ROOT, 'characters', c, 'stories/_trpg/trio/records', `${args.table}.json`)) ? 'trio' : 'autotrpg'
if (args.table) {
  await ensureServer()
  const open = await fetch(`${ORIGIN}/c/${c}/api/${tableMode}/open`,{ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: args.table }) })
  const view = await open.json().catch(() => ({}))
  if (!open.ok) fail(`這份跑團記錄叫不回桌上：${view.detail?.message || view.detail || open.status}`)
  table = view.state
  if (table.status !== 'done') fail('這一團還沒跑到結局，跑完再錄')
}
const storyId = table ? '' : args.story || (await ensureServer(), await pickStory(c))
const storyDir = path.join(ROOT, 'characters', c, 'stories', storyId)
const guestId = table?.guest ?? args.guest
if (args.guest && (args.guest === c || !fs.existsSync(path.join(ROOT, 'characters', args.guest, 'character.json')))) fail(`--guest 要給 ${c} 以外的另一位人物`)
const guestCh = guestId ? JSON.parse(fs.readFileSync(path.join(ROOT, 'characters', guestId, 'character.json'), 'utf8')) : {}
const guestName = guestCh.name ?? ''
const secondCh = table?.second ? JSON.parse(fs.readFileSync(path.join(ROOT, 'characters', table.second, 'character.json'), 'utf8')) : null
const secondName = secondCh?.name
const meta = table
  ? { kind: 'table', title: `跑團-${(args.title ?? table.title).replace(/[{}]/g, '')}`, title_ja: table.title, guest: table.guest, guestName, guestHeight: guestCh.height,
      ...(secondCh ? { second: table.second, secondName, secondHeight: secondCh.height } : {}),
      source: { author: table.credit?.author, url: table.credit?.url } }
  : { ...JSON.parse(fs.readFileSync(path.join(storyDir, 'meta.json'), 'utf8')),
      ...(args.guest ? { guest: args.guest, guestName, guestHeight: guestCh.height } : {}) }
const outDir = path.resolve(args.out || path.join(ROOT, 'characters', c, 'output', 'video'))
fs.mkdirSync(outDir, { recursive: true })
const base = path.join(outDir, meta.title.replace(/[\\/:*?"<>|]/g, '_').trim() + (args.episode ? `-第${args.episode}集` : '')
  + (args.guest ? `-與${guestName}一起聽` : ''))

/** --episode N: the items [start, end) of the N-th writing session, which the player's 章節 panel lists as one 集. */
function episodeRange(story) {
  if (!args.episode) return null
  const batches = story.batches ?? [1]
  if (args.episode > batches.length) fail(`《${meta.title}》只有 ${batches.length} 集`)
  const at = (part) => { const i = story.items.findIndex(x => x.part >= part); return i < 0 ? story.items.length : i }
  return { start: at(batches[args.episode - 1]), end: args.episode < batches.length ? at(batches[args.episode]) : story.items.length }
}
// Same estimate as the server's est_minutes, over the episode alone.
const minutesOf = (story, range) => !range ? Math.round(story.est_minutes)
  : Math.round(story.items.slice(range.start, range.end).reduce((n, i) => n + [...i.ja].length / 5.5 + (i.pause ?? 0), 0) / 60)

const tableLines = () => table.turns.flatMap(t => t.lines).filter(l => !l.recap)
/** A record without the recap that opens each later episode: in the player it is read in silence
 *  and waits for the play button, and a video runs straight on from the episode before. The
 *  episodes' first lines move up by the lines taken out ahead of them. */
function withoutRecaps(state) {
  const cut = []
  let at = 0
  const turns = state.turns.map(t => ({ ...t, lines: t.lines.filter((l) => { if (l.recap) cut.push(at); at++; return !l.recap }) }))
  return { ...state, turns, episodes: state.episodes?.map(e => ({ ...e, line: e.line - cut.filter(i => i < e.line).length })) }
}
// Spoken lines by their length, a dice result by the time it stays up.
const tableMinutes = () => Math.round(tableLines().reduce((n, l) => n + (l.dice ? 3.5 : [...l.ja].length / 5.5 + 0.35), 0) / 60)

// The saved settings are read from a page on the player's origin, so a recording needs the server first.
if (!args.coverOnly) await ensureServer()
const { settings: saved, script: playerScript } = await readUserSettings(c, ORIGIN, log)
// Without --script the subtitles follow the player; `both` records the book twice, 繁體 first.
const scripts = args.script === 'both' ? ['hant', 'hans'] : [args.script ?? playerScript]
if (saved) log(`播放器設定：語音 ${saved.voice} 音樂 ${saved.music}（${saved.musicMode}） 環境音 ${saved.ambientSound || '人物預設'} ${saved.ambient}`)
else log('沒讀到 Edge 裡的播放器設定，用播放器預設值')
log(`字幕：${scripts.map(s => SCRIPT_NAME[s]).join('、')}${args.script ? '' : '（跟播放器一樣）'}`)
// Asked for before any recording starts, so a missing converter doesn't surface an hour in.
const toHans = scripts.includes('hans') && (!args.noCover || (table && !args.noIntro) || fs.existsSync(`${base}${LISTING}`)) ? await hansConverter().catch(e => fail(e.message)) : null
// Every video is recorded in the night room, whatever the player or the clock says; --time day asks for the other.
const lockTime = args.time ?? (args.coverOnly ? undefined : 'night')
const settings = { ...(saved ?? {}), lastStory: storyId, lastTable: table ? `${tableMode === 'trio' ? 'trio:' : ''}${table.id}` : '', chatMode: 'story', version: 2,
  // Locks the recorded room the same way the player's 「固定房間的日夜」 does.
  ...(lockTime ? { forceTime: true, forcedTime: lockTime } : {}) }
if (settings.forceTime) log(`房間固定為${settings.forcedTime === 'day' ? '白天' : '夜晚'}`)

if (args.coverOnly) {
  for (const script of scripts) {
    const mp4 = `${baseFor(base, script)}.mp4`
    let minutes
    if (fs.existsSync(mp4)) minutes = Math.round(duration(mp4) / 60)
    else {
      await ensureServer()
      minutes = table ? tableMinutes() : await api(c, `/stories/${storyId}`).then(story => minutesOf(story, episodeRange(story)))
    }
    await makeCover(c, ch, meta, saved, minutes, base, script, lockTime, toHans)
    if (script === 'hans') convertListing(base, meta, toHans)
  }
  process.exit(0)
}

await ensureServer()
const story = table ? null : await api(c, `/stories/${storyId}`)
const range = table ? null : episodeRange(story)
const lines = table ? tableLines() : range ? story.items.slice(range.start, range.end) : story.items
const missing = table ? 0 : lines.filter(i => !i.ready).length
const what = table ? `${ch.name}和${guestName}${secondName ? `、${secondName}` : ''}的跑團記錄《${table.title}》` : `《${meta.title}》${args.episode ? `第 ${args.episode} 集` : ''}`
if (missing) fail(`${what}還有 ${missing}／${lines.length} 句沒錄好語音，等預錄完再錄影`)
log(`${what} ${lines.length} 句，約 ${table ? tableMinutes() : minutesOf(story, range)} 分鐘${scripts.length > 1 ? `，錄 ${scripts.length} 版` : ''}`)

// ---- 一起聽 ------------------------------------------------------------------------------
const postJson = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
const recorded = s => s.status === 'ready' && s.lines?.length && s.lines.every(l => l.ready)
/** Seats the guest on the server as one already listening from the first recorded line, then
 *  lets the server write and voice every chat of the 集 (the ending discussion included) before
 *  the recording starts, so the video does not sit on the player waiting for them. */
async function seatGuest(index) {
  const tg = (p, init) => api(c, `/together${p}`, init)
  // The server keeps one guest per host: whoever is there leaves at once, without a goodbye.
  await tg('/visit', postJson('DELETE', { now: true }))
  await tg('/visit', postJson('POST', { guest: args.guest, story_id: storyId, index, heard_from: index, status: 'listening', chat: 'often', restore: true }))
  const deadline = Date.now() + 60 * 60e3
  let shown = ''
  while (true) {
    const st = await tg(`/${encodeURIComponent(storyId)}/position`, postJson('POST', { index, chat: 'often', settled: true }))
    const chats = (st.chapter_chats ?? []).map(id => st.segments[id]).filter(Boolean)
    const ready = chats.filter(recorded).length, failed = chats.filter(s => s.status === 'failed').length
    const line = `一起聽的聊天：${ready}／${chats.length} 段寫好並錄好音${failed ? `，${failed} 段失敗` : ''}`
    if (line !== shown) { shown = line; log(line) }
    // `preparing`: the two are still picking where to speak up, or a chat is still being written.
    if (!st.preparing && ready + failed >= chats.length) return
    if (Date.now() > deadline) { log('等了一小時還沒全部好，剩下的由播放器邊播邊等'); return }
    await sleep(10000)
  }
}
/** What the guest's listening changes that a recording must not leave behind: her reading record
 *  and the log of chats heard in this book. The chat scripts themselves stay (rewritten ones are kept). */
const guestFiles = () => [path.join(storyDir, 'together', '_heard.json'), path.join(ROOT, 'characters', args.guest, 'stories', '_talk', 'reading.json')]

async function makeVideo(script) {
  const out = baseFor(base, script)
  const mp4 = `${out}.mp4`
  // Playing the book moves its listening progress; put it back afterwards.
  const progressFile = path.join(storyDir, 'progress.json')
  const progressBefore = !table && fs.existsSync(progressFile) ? fs.readFileSync(progressFile) : null
  const raw = `${out}.raw.webm`
  let rec, error
  // The server stops itself once the last player window closes, so a second version finds it gone.
  await ensureServer()
  const guestBefore = args.guest ? guestFiles().map(f => [f, fs.existsSync(f) ? fs.readFileSync(f) : null]) : []
  try {
    if (args.guest) await seatGuest(range?.start ?? 0)
    rec = await record(c, storyId, settings, script, raw, range, table?.id, args.guest)
  }
  catch (e) { error = e }
  if (args.guest) {
    // The server may already have stopped with the player window; then the visit is gone with it.
    await api(c, '/together/visit', postJson('DELETE', { now: true })).catch(() => {})
    for (const [f, before] of guestBefore) before ? fs.writeFileSync(f, before) : removeFile(f)
  }
  if (progressBefore) fs.writeFileSync(progressFile, progressBefore)
  else if (!table) removeFile(progressFile)
  if (error) fail(`${error.message}（原始錄影留在 ${raw}）`)

  // A 跑團記錄 opens on the player introducing her investigator, so a title card goes in front of
  // it, in the same encode as the recording: the video is one stream from its first frame.
  const intro = table && !args.noIntro ? tableIntro({ table, host: ch, guestName, secondName, title: args.title, script, toHans }) : null
  const start = Math.max(0, rec.clickAt - 0.15)
  log(intro ? '轉成 MP4，前面接上片頭…' : '轉成 MP4…')
  if (intro) {
    const frames = await cardFrames(intro)
    try { await run('ffmpeg', ['-v', 'error', '-y', ...introArgs(frames, raw, start), ...ENCODE, mp4]) }
    finally { fs.rmSync(frames, { recursive: true, force: true }) }
  }
  else {
    await run('ffmpeg', ['-v', 'error', '-y', '-ss', start.toFixed(2), '-i', raw,
      '-vf', `fps=30,scale=${W}:${H}:flags=lanczos,format=yuv420p`, ...ENCODE, mp4])
  }

  log('檢查畫面凍結與無聲片段…')
  const report = await run('ffmpeg', ['-v', 'info', '-i', mp4, '-vf', 'scale=480:-1,freezedetect=n=0.0005:d=20',
    '-af', 'silencedetect=n=-50dB:d=5', '-f', 'null', '-'])
  const issues = report.split('\n').filter(l => /freeze_start|silence_start/.test(l)).map(l => l.replace(/^\[.*?\]\s*/, '').trim())
    // The title card has no sound of its own.
    .filter(l => !(intro && /silence_start: (-?[\d.]+)/.test(l) && Number(RegExp.$1) < INTRO_SILENT_S))
  if (issues.length) log(`注意：${issues.length} 處可能凍結或無聲\n  ${issues.slice(0, 10).join('\n  ')}`)
  else log('沒有凍結或無聲片段')
  if (!args.keepRaw && !issues.length) removeFile(raw)

  const secs = duration(mp4)
  log(`影片：${mp4}（${Math.floor(secs / 60)} 分 ${Math.round(secs % 60)} 秒）`)
  if (!args.noCover) await makeCover(c, ch, meta, saved, Math.round(secs / 60), base, script, lockTime, toHans)
  if (script === 'hans' && toHans) convertListing(base, meta, toHans)
}

for (const script of scripts) {
  if (scripts.length > 1) log(`── ${SCRIPT_NAME[script]}版 ──`)
  await makeVideo(script)
}
process.exit(0)
