import type { Character } from './character'

interface TagCount { name: string, count: number }

interface Stats {
  name: string
  since: string
  time: {
    story: number
    talk: number
    discuss: number
    trpg: number
    total: number
    today: number
    week: number
    tracked_since: string
  }
  books: {
    heard: number
    complete: number
    following: number
    stalled: number
    listening: number
    dropped: number
    sampled: number
    removed: number
  }
  categories: { name: string, heard: number, complete: number, dropped: number, seconds: number, stars: number | null }[]
  genres: TagCount[]
  shelved: { id: string, title: string, category: string, state: 'stalled' | 'dropped', detail: string, last: string }[]
  longest: { id: string, title: string, seconds: number, times: number, stars: number | null }[]
  ratings: { count: number, average: number | null }
  discuss: { books: number, messages: number, top: { id: string, title: string, messages: number }[] }
  topics: TagCount[]
}

const bookStates = [
  ['complete', '全部聽完'],
  ['following', '追連載中'],
  ['listening', '正在聽'],
  ['stalled', '聽完沒追後續'],
  ['dropped', '聽到一半放著'],
  ['sampled', '只聽了開頭'],
] as const

export function formatDuration(seconds: number): string {
  const minutes = Math.floor(seconds / 60)
  if (minutes < 1) return '不到 1 分鐘'
  if (minutes < 60) return `${minutes} 分鐘`
  const hours = Math.floor(minutes / 60)
  const remainder = minutes % 60
  return remainder ? `${hours} 小時 ${remainder} 分鐘` : `${hours} 小時`
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, props: Partial<HTMLElementTagNameMap[K]> = {}, children: Node[] = []) {
  const node = Object.assign(document.createElement(tag), props)
  node.append(...children)
  return node
}

function note(textContent: string) {
  return el('p', { className: 'note', textContent })
}

function section(title: string) {
  return el('section', {}, [el('h3', { textContent: title })])
}

function tags(items: TagCount[]) {
  return el('ul', { className: 'tags' }, items.map(({ name, count }) =>
    el('li', { textContent: count > 1 ? `${name} ×${count}` : name })))
}

function overview({ time, books }: Stats) {
  const metrics = [
    ['聽書', formatDuration(time.story)],
    ['讀過', `${books.heard} 本`],
    ['全部聽完', `${books.complete} 本`],
  ]
  const cards = el('dl', { className: 'metrics' }, metrics.map(([label, value]) => el('div', {}, [
    el('dt', { textContent: label }), el('dd', { textContent: value }),
  ])))
  const daily = time.tracked_since
    ? `今天 ${formatDuration(time.today)}・近七天 ${formatDuration(time.week)}`
    : '每日紀錄從今天開始累計'
  const otherTimes = ([['閒聊', time.talk], ['聊書', time.discuss], ['跑團', time.trpg]] as const)
    .filter(([, seconds]) => seconds > 0)
    .map(([label, seconds]) => `${label} ${formatDuration(seconds)}`)
  const summary = el('div', { className: 'overview' }, [cards, note(daily)])
  if (otherTimes.length) summary.append(note(otherTimes.join('・')))
  return summary
}

function bookBreakdown(books: Stats['books']) {
  const block = section('書的去向')
  const active = bookStates.filter(([state]) => books[state] > 0)
  if (active.length) {
    const bar = el('div', { className: 'stack' })
    bar.setAttribute('aria-hidden', 'true')
    const legend = el('ul', { className: 'legend' })
    for (const [state, label] of active) {
      const segment = el('span')
      segment.dataset.state = state
      segment.style.flexGrow = String(books[state])
      const item = el('li', { textContent: `${label} ${books[state]} 本` })
      item.dataset.state = state
      bar.append(segment)
      legend.append(item)
    }
    block.append(bar, legend)
  } else if (!books.removed) {
    block.append(note('還沒有讀過的書。'))
  }
  if (books.removed > 0) block.append(note(`另外有 ${books.removed} 本沒聽完就從書架刪掉了`))
  return block
}

function favoriteCategories({ categories, genres }: Stats) {
  const block = section('喜歡的類型')
  if (categories.length) {
    block.append(el('ul', { className: 'rows' }, categories.map(({ name, complete, heard, stars, seconds }) => {
      const fill = el('span')
      fill.style.width = `${heard > 0 ? complete / heard * 100 : 0}%`
      const bar = el('span', { className: 'category-bar' }, [fill])
      bar.setAttribute('aria-hidden', 'true')
      const details = el('span', { className: 'details' }, [el('span', { textContent: `聽完 ${complete}／${heard} 本` })])
      if (stars !== null) details.append(el('span', { textContent: `★ ${stars.toFixed(1)}` }))
      if (seconds > 0) details.append(el('span', { textContent: formatDuration(seconds) }))
      return el('li', { className: 'category' }, [el('span', { textContent: name }), bar, details])
    })))
  } else {
    block.append(note('讀過幾本以後這裡才有東西。'))
  }
  if (genres.length) block.append(el('h4', { textContent: '聽完的書常見的標籤' }), tags(genres))
  return block
}

function shelvedBooks(books: Stats['shelved']) {
  const block = section('放著的書')
  if (!books.length) {
    block.append(note('沒有放著的書。'))
    return block
  }
  block.append(el('ul', { className: 'rows' }, books.map(({ title, state, detail, last }) => {
    const book = el('div', {}, [
      el('div', { className: 'book-title' }, [
        el('b', { textContent: `《${title}》` }),
        el('small', { textContent: state === 'stalled' ? '沒追後續' : '聽到一半' }),
      ]),
      note(detail),
    ])
    return el('li', { className: 'shelved' }, [book, el('time', { dateTime: last, textContent: last })])
  })))
  return block
}

function longestBooks(books: Stats['longest']) {
  const block = section('聽最久的書')
  block.append(el('ul', { className: 'rows' }, books.map(({ title, seconds, stars }) => {
    const details = el('span', { className: 'details' }, [el('span', { textContent: formatDuration(seconds) })])
    if (stars !== null) details.append(el('span', { textContent: `★ ${stars}` }))
    return el('li', { className: 'book-row' }, [el('b', { textContent: `《${title}》` }), details])
  })))
  return block
}

function chatStats({ discuss, topics }: Stats) {
  const block = section('聊天')
  block.append(note(discuss.books ? `聊過 ${discuss.books} 本書，你說了 ${discuss.messages} 句` : '還沒聊過書。'))
  if (discuss.top.length) {
    block.append(el('h4', { textContent: '聊最多的書' }), el('ul', { className: 'rows' }, discuss.top.map(({ title, messages }) =>
      el('li', { className: 'book-row' }, [el('b', { textContent: `《${title}》` }), el('span', { className: 'details', textContent: `${messages} 句` })]))))
  }
  block.append(el('h4', { textContent: '閒聊常聊的話題' }), topics.length ? tags(topics) : note('再聊一陣子，這裡會開始出現話題。'))
  return block
}

function renderStats(stats: Stats) {
  const content = [overview(stats), bookBreakdown(stats.books), favoriteCategories(stats), shelvedBooks(stats.shelved)]
  if (stats.longest.length) content.push(longestBooks(stats.longest))
  content.push(chatStats(stats), el('p', { className: 'footnote', textContent: '時間只算語音實際播完的句子，同一句重聽不重複計算。' }))
  return content
}

function buildDialog() {
  const heading = el('h2', { id: 'stats-title' })
  const subtitle = el('p')
  const close = el('button', { type: 'button', className: 'x', textContent: '×' })
  close.setAttribute('aria-label', '關閉')
  const header = el('header', {}, [el('div', { className: 'titles' }, [heading, subtitle]), close])
  const body = el('div', { className: 'content', tabIndex: 0 })
  const dialog = el('dialog', { id: 'stats-dialog' }, [header, body])
  dialog.setAttribute('aria-labelledby', heading.id)
  close.onclick = () => dialog.close()
  dialog.addEventListener('click', e => { if (e.target === dialog) dialog.close() })
  dialog.addEventListener('keydown', e => e.stopPropagation())
  document.body.append(dialog)
  return { dialog, heading, subtitle, body }
}

let statsDialog: ReturnType<typeof buildDialog> | undefined

export async function openStats(current: Character) {
  const { dialog, heading, subtitle, body } = statsDialog ??= buildDialog()
  if (dialog.open) return
  const status = note('讀取中…')
  status.setAttribute('role', 'status')
  heading.textContent = `在${current.name}房間的紀錄`
  subtitle.textContent = ''
  body.replaceChildren(status)
  body.scrollTop = 0
  dialog.showModal()
  try {
    const response = await fetch('/api/stats', { cache: 'no-store' })
    if (!response.ok) throw new Error()
    const stats: Stats = await response.json()
    if (!dialog.open || !status.isConnected) return
    const content = renderStats(stats)
    heading.textContent = `在${stats.name}房間的紀錄`
    subtitle.textContent = stats.since ? `從 ${stats.since} 開始` : ''
    body.replaceChildren(...content)
  } catch {
    status.textContent = '現在讀不到紀錄，等一下再試。'
  }
}
