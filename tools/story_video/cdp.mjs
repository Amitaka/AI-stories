// Minimal Chrome DevTools Protocol client: launch a Chromium browser and drive one page.
import { spawn } from 'node:child_process'
import fs from 'node:fs'

export const sleep = ms => new Promise(r => setTimeout(r, ms))

const CANDIDATES = {
  chrome: [
    `${process.env.ProgramFiles}/Google/Chrome/Application/chrome.exe`,
    `${process.env['ProgramFiles(x86)']}/Google/Chrome/Application/chrome.exe`,
    `${process.env.LOCALAPPDATA}/Google/Chrome/Application/chrome.exe`,
  ],
  edge: [
    `${process.env['ProgramFiles(x86)']}/Microsoft/Edge/Application/msedge.exe`,
    `${process.env.ProgramFiles}/Microsoft/Edge/Application/msedge.exe`,
  ],
}

/** Path of the first installed browser among `prefer` ('chrome' | 'edge'). */
export function findBrowser(...prefer) {
  for (const kind of prefer)
    for (const p of CANDIDATES[kind])
      if (p && fs.existsSync(p)) return p
  return null
}

let nextPort = 9330 + Math.floor(Math.random() * 400)

/** Launch a browser with its own profile; resolves to a connected page session. */
export async function launch(exe, profile, args, url = 'about:blank') {
  const port = nextPort++
  const proc = spawn(exe, [
    `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
    '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-sync',
    ...args, url,
  ], { stdio: 'ignore' })
  let target
  for (let i = 0; i < 80 && !target; i++) {
    await sleep(250)
    try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t => t.type === 'page') }
    catch {}
  }
  if (!target) { proc.kill(); throw new Error(`瀏覽器沒有回應：${exe}`) }
  const ws = new WebSocket(target.webSocketDebuggerUrl)
  await new Promise((res, rej) => { ws.addEventListener('open', res, { once: true }); ws.addEventListener('error', rej, { once: true }) })
  let id = 0
  const pending = new Map()
  const handlers = []
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data)
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id); pending.delete(m.id)
      m.error ? p.rej(new Error(`${p.method}: ${JSON.stringify(m.error)}`)) : p.res(m.result)
    }
    else handlers.forEach(h => h(m))
  })
  const send = (method, params = {}) => new Promise((res, rej) => {
    const i = ++id; pending.set(i, { res, rej, method }); ws.send(JSON.stringify({ id: i, method, params }))
  })
  const evaluate = async (expression, opts = {}) => {
    const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true, ...opts })
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? JSON.stringify(r.exceptionDetails).slice(0, 600))
    return r.result.value
  }
  const close = async () => {
    try { ws.close() } catch {}
    proc.kill()
    // Let the browser release its profile before the caller deletes it.
    for (let i = 0; i < 20 && proc.exitCode === null; i++) await sleep(150)
  }
  return { send, evaluate, on: h => handlers.push(h), close, proc }
}
