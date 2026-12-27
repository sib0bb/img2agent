// app://img2agent: the UI files, and the engine API under /m/. Addresses stay the same when the engine port changes.
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import type { Engine } from './engine'
import { language, t } from '../src/i18n'

export const SOURCE = 'app://img2agent'
const KINDS: Record<string, string> = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml',
}
const CSP = [
  "default-src 'none'", "script-src 'self'", "style-src 'self'", "img-src 'self' blob:", "font-src 'self'", "connect-src 'self'",
  "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'",
].join('; ')
const PASSED_HEADERS = ['content-type', 'content-length', 'cache-control', 'etag']
const CACHE_LIMIT = 48 * 2 ** 20

/** Thumbnails: scrolling back and forth does not ask the engine again. The least recently used is dropped. */
export class ThumbCache {
  private records = new Map<string, { data: ArrayBuffer; kind: string }>()
  private total = 0

  constructor(private readonly limit = CACHE_LIMIT) {}

  take(key: string): { data: ArrayBuffer; kind: string } | undefined {
    const k = this.records.get(key)
    if (k) { this.records.delete(key); this.records.set(key, k) }
    return k
  }

  put(key: string, data: ArrayBuffer, kind: string): void {
    if (this.records.has(key) || data.byteLength > this.limit / 8) return
    this.records.set(key, { data, kind })
    this.total += data.byteLength
    for (const [old, k] of this.records) {
      if (this.total <= this.limit) break
      this.records.delete(old)
      this.total -= k.data.byteLength
    }
  }
}

/** Thumbnails take turns: hundreds at once during a fast scroll would fill the engine's threads and hold up other requests.
 * The latest one asked for (on screen) comes first. */
export class ThumbQueue {
  private empty: number
  private readonly pending: (() => void)[] = []
  constructor(place = 4) { this.empty = place }

  async sequential<T>(run: () => Promise<T>): Promise<T> {
    if (this.empty > 0) this.empty--
    else await new Promise<void>((r) => this.pending.push(r))
    try { return await run() } finally {
      const next = this.pending.pop()
      if (next) next()
      else this.empty++
    }
  }
}

const error = (status: number, error: string, hint: string, code: string) =>
  Response.json({ error, hint, code }, { status: status, headers: { 'cache-control': 'no-store' } })

const isThumb = (request: Request, route: string) => request.method === 'GET' && /[?&]size=[1-9]/.test(route) && /[?&]v=./.test(route)

function handler(engine: Engine, uiFolder: string): (request: Request) => Promise<Response> {
  const cache = new ThumbCache()
  const order = new ThumbQueue()

  async function file(route: string): Promise<Response> {
    const target = path.join(uiFolder, route === '/' ? 'index.html' : decodeURIComponent(route))
    const relative = path.relative(uiFolder, target)
    if (relative.startsWith('..') || path.isAbsolute(relative)) return new Response(null, { status: 404 })
    try {
      const data = await readFile(target)
      return new Response(data, {
        headers: {
          'content-type': KINDS[path.extname(target)] ?? 'application/octet-stream', 'content-security-policy': CSP,
          'x-content-type-options': 'nosniff', 'cache-control': route.startsWith('/assets/') ? 'max-age=31536000, immutable' : 'no-cache',
        },
      })
    } catch { return new Response(null, { status: 404 }) }
  }

  async function api(request: Request, route: string): Promise<Response> {
    const small = isThumb(request, route)
    const ready = small ? cache.take(route) : undefined
    if (ready) return new Response(ready.data, { headers: { 'content-type': ready.kind, 'cache-control': 'max-age=31536000, immutable' } })
    return small ? order.sequential(() => request.signal.aborted ? Promise.resolve(new Response(null, { status: 499 })) : fromEngine(request, route, true)) : fromEngine(request, route, false)
  }

  async function fromEngine(request: Request, route: string, small: boolean): Promise<Response> {
    const headers = new Headers({ 'x-language': language() })
    for (const name of ['content-type', 'if-none-match']) {
      const value = request.headers.get(name)
      if (value) headers.set(name, value)
    }
    let reply: Response | undefined
    try {
      reply = await engine.request(route, {
        method: request.method, headers, signal: request.signal,
        body: request.method === 'GET' ? undefined : await request.arrayBuffer(),
      })
    } catch {
      return error(503, t('The connection to the engine was lost.'), t('It reconnects by itself. Try again in a moment.'), 'no_engine')
    }
    if (!reply) return error(503, t('The engine is not running.'), t('Try again in a moment.'), 'no_engine')
    const replyHeaders = new Headers({ 'x-content-type-options': 'nosniff' })
    for (const name of PASSED_HEADERS) {
      const value = reply.headers.get(name)
      if (value) replyHeaders.set(name, value)
    }
    if (small && reply.ok) {
      const data = await reply.arrayBuffer()
      cache.put(route, data, replyHeaders.get('content-type') ?? 'image/webp')
      return new Response(data, { headers: replyHeaders })
    }
    return new Response(reply.body, { status: reply.status, headers: replyHeaders })
  }

  return async (request) => {
    const address = new URL(request.url)
    if (address.host !== 'img2agent') return new Response(null, { status: 404 })
    if (address.pathname.startsWith('/m/')) return api(request, address.pathname.slice(2) + address.search)
    return request.method === 'GET' ? file(address.pathname) : new Response(null, { status: 405 })
  }
}

/** The app:// scheme. On close it waits for running requests; the engine has already cut them. */
export class Scheme {
  private readonly running = new Set<Promise<unknown>>()
  private readonly answer: (request: Request) => Promise<Response>

  constructor(engine: Engine, uiFolder: string) { this.answer = handler(engine, uiFolder) }

  readonly process = (request: Request): Promise<Response> => {
    const reply = this.answer(request)
    const completed = reply.catch(() => undefined).finally(() => this.running.delete(completed))
    this.running.add(completed)
    return reply
  }

  flush = () => Promise.race([Promise.allSettled([...this.running]), new Promise((r) => setTimeout(r, 1000))])
}
