// Builds app/server/hant.txt, the simplified -> traditional table the server uses to repair
// subtitles a model wrote in simplified Chinese (app/server/hant.py). The data comes from the
// OpenCC dictionaries shipped with the player's opencc-js; run again after updating it:
//   node tools/build_hant.mjs
import { writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const dict = async name =>
  (await import(pathToFileURL(join(root, 'app/web/node_modules/opencc-js/dist/esm-lib/dict', `${name}.js`)).href)).default
    .split('|').map(row => row.split(' ')).filter(([from, to]) => from && to)

const chars = new Map(await dict('STCharacters'))
const phrases = new Map((await dict('STPhrases')).filter(([from]) => [...from].length > 1))
const variants = await dict('TWVariants')

function convert(text) {
  const cps = [...text]
  let out = ''
  for (let i = 0; i < cps.length;) {
    let hit = 0
    for (let n = Math.min(cps.length - i, longest); n > 1 && !hit; n--) {
      const to = phrases.get(cps.slice(i, i + n).join(''))
      if (to !== undefined) { out += to; hit = n }
    }
    if (!hit) { out += chars.get(cps[i]) ?? cps[i]; hit = 1 }
    i += hit
  }
  return out
}

// Most phrases only repeat what the shorter entries already give; keep the ones that change the result.
let longest = Math.max(...[...phrases.keys()].map(p => [...p].length))
const total = phrases.size
for (const [from, to] of [...phrases].sort((a, b) => [...a[0]].length - [...b[0]].length)) {
  phrases.delete(from)
  if (convert(from) !== to) phrases.set(from, to)
}

const line = pairs => [...pairs].filter(([from, to]) => from !== to).map(pair => pair.join(' ')).join('|')
// Phrases that keep a character as it is ("皇后") stay in, so they are not filtered by from !== to.
const out = [line(chars), [...phrases].map(pair => pair.join(' ')).join('|'), line(variants)].join('\n') + '\n'
writeFileSync(join(root, 'app/server/hant.txt'), out, 'utf8')
console.log(`chars ${chars.size}, phrases ${phrases.size}/${total}, variants ${variants.length}, ${Buffer.byteLength(out)} bytes`)
