// Typed requests to the engine. Addresses are fixed (app://img2agent/m/…); the main process adds the key.
import type { ErrorReply, Endpoints } from './types'
import { t } from '../i18n'

type Endpoint = keyof Endpoints
type PathField<S extends string> = S extends `${string}{${infer A}}${infer K}` ? A | PathField<K> : never
type Query = Record<string, string | number | boolean | null | undefined>
type Request<U extends Endpoint> =
  & (Endpoints[U] extends { request: infer I } ? { body: I } : { body?: BodyInit })
  & ([PathField<U>] extends [never] ? { path?: undefined } : { path: Record<PathField<U>, string | number> })
  & { query?: Query; signal?: AbortSignal }
type Required<U extends Endpoint> = Endpoints[U] extends { request: unknown } ? true : [PathField<U>] extends [never] ? false : true

/** The engine's error and hint texts are shown as they are. */
export class ApiError extends Error {
  constructor(readonly status: number, readonly body: ErrorReply) { super(body.error) }
  get hint() { return this.body.hint }
  get code() { return this.body.code }
}

export function queryText(query: Query = {}): string {
  const p = new URLSearchParams()
  for (const [name, value] of Object.entries(query)) if (value !== undefined && value !== null && value !== '') p.set(name, String(value))
  const text = p.toString()
  return text && '?' + text
}

/** Writes in progress. Long jobs (backup, copy, ComfyUI) do not count. */
const writes = new Set<Promise<unknown>>()
export const pendingWrites = () => Promise.allSettled([...writes])

export function api<U extends Endpoint>(endpoint: U, ...option: Required<U> extends true ? [Request<U>] : [Request<U>?]): Promise<Endpoints[U]['reply']> {
  const request = send(endpoint, ...option)
  if (!endpoint.startsWith('GET') && !/ \/(comfy|backup|release|upload|draft)/.test(endpoint)) {
    const completed = request.catch(() => undefined).finally(() => writes.delete(completed))
    writes.add(completed)
  }
  return request
}

async function send<U extends Endpoint>(endpoint: U, ...[option]: Required<U> extends true ? [Request<U>] : [Request<U>?]): Promise<Endpoints[U]['reply']> {
  const [method, pattern] = endpoint.split(' ') as [string, string]
  const { path, query, signal, body } = (option ?? {}) as { path?: Record<string, string | number>; query?: Query; signal?: AbortSignal; body?: unknown }
  const address = pattern.replace(/\{(\w+)\}/g, (_m, name: string) => encodeURIComponent(String(path![name])))
  const raw = body instanceof Blob || body instanceof ArrayBuffer
  const reply = await fetch('/m' + address + queryText(query), {
    method: method, signal: signal, headers: raw || body === undefined ? {} : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : raw ? body as BodyInit : JSON.stringify(body),
  })
  if (reply.ok) return await reply.json() as Endpoints[U]['reply']
  const empty: ErrorReply = { error: t('Unexpected reply ({status}).', { status: reply.status }), hint: '', code: 'inner' }
  throw new ApiError(reply.status, await reply.json().catch(() => empty) as ErrorReply)
}

const parts = (name: string) => name.split('/').map(encodeURIComponent).join('/')

/** The engine caches these thumbnail sizes. */
export type ThumbSize = 128 | 256 | 512 | 1024 | 1536

/** version: tied to the generation or the file time, so a file generated again under the same name does not show its old content. */
export const imageUrl = (image: string, version: string | number, size?: ThumbSize) =>
  `/m/image/${parts(image)}${queryText({ size, v: version })}`
export const inputUrl = (input: string, size?: ThumbSize) => `/m/input/${encodeURIComponent(input)}${queryText({ size })}`
