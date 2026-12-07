/** The options of a request that carries JSON. */
export function jsonBody(body: unknown, method = 'POST'): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

/** What the server said went wrong: the `detail` of its reply, or `fallback` when it gave none. */
export async function failure(r: Response, fallback: string): Promise<string> {
  const detail = await r.json().then(d => d?.detail, () => undefined)
  return typeof detail === 'string' && detail ? detail : fallback
}

/** A request answered in JSON. A refusal is thrown in the server's own words, or in `fallback`'s. */
export async function request<T>(url: string, init?: RequestInit, fallback: string | ((status: number) => string) = status => `出了點狀況（${status}）`): Promise<T> {
  const r = await fetch(url, init)
  if (!r.ok)
    throw new Error(await failure(r, typeof fallback === 'string' ? fallback : fallback(r.status)))
  return r.json()
}
