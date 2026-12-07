/** Voice clips fetched once each and kept as object URLs. A failed fetch is forgotten, so the next ask tries again. */
export class ClipCache {
  private urls = new Map<string, Promise<string>>()

  get(key: string, url: string, signal?: AbortSignal): Promise<string> {
    let p = this.urls.get(key)
    if (!p) {
      p = fetch(url, { signal, cache: 'no-store' }).then(async (r) => {
        if (!r.ok)
          throw new Error((await r.json().catch(() => ({}))).detail ?? `voice ${r.status}`)
        return URL.createObjectURL(await r.blob())
      })
      p.catch(() => this.urls.delete(key))
      this.urls.set(key, p)
    }
    return p
  }

  /** Stops tracking a clip that has been handed to the player. */
  forget(key: string) {
    this.urls.delete(key)
  }

  /** Releases every clip still held. */
  clear() {
    for (const u of this.urls.values()) void u.then(URL.revokeObjectURL, () => {})
    this.urls.clear()
  }
}
