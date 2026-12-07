// 繁體 → 简体 the way the player converts what it shows (app/web/src/hans.ts).
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

export async function hansConverter() {
  const lib = path.join(ROOT, 'app/web/node_modules/opencc-js/dist/esm/t2cn.js')
  if (!fs.existsSync(lib)) throw new Error('轉简体需要 app/web 的 opencc-js，請先在 app/web 執行 npm install')
  const words = JSON.parse(fs.readFileSync(path.join(ROOT, 'app/web/src/hans-words.json'), 'utf8'))
  const re = new RegExp(Object.keys(words).sort((a, b) => b.length - a.length).join('|'), 'g')
  const chars = (await import(pathToFileURL(lib).href)).Converter({ from: 'tw', to: 'cn' })
  return s => chars(s).replace(re, w => words[w])
}
