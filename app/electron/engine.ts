// The life of the engine process and the only connection to it. The key stays here and never reaches the window.
import { language, t } from '../src/i18n'
import { spawn, type ChildProcess } from 'node:child_process'
import { EventEmitter } from 'node:events'
import { readFileSync } from 'node:fs'
import type { EventMessage } from '../src/api/types'
import type { EngineStatus, PreviewFrame } from './shell-types'

const ALREADY_RUNNING = 3
/** The engine that holds the lock is silent: retrying does not help, tell the user */
const LOCK_FROZEN = 4
const WAIT_SECONDS = [0, 1, 3]
const CRASH_WINDOW_MS = 60_000
const HANDSHAKE_MS = 5000
const STARTUP_MS = 40_000
/** Until the backup of the previous engine ends; the engine itself gives up earlier. */
const PREVIOUS_SHUTDOWN_MS = 130_000
/** No reply to the close request means the engine is frozen. */
const CLOSE_REPLY_MS = 2000
/** Time for the backup of an engine that accepted the close request */
const SHUTDOWN_MS = 20_000
const CHECK_MS = 4000
/** The process is alive but cannot be reached: after this the user is told. */
const UNANSWERED_MS = 45_000

interface Address { port: number; key: string; pid: number }
/** stdout lines of the engine (engine/__main__.py) */
interface Row { ready: boolean; running?: boolean; closing?: boolean; window?: string; error?: string; hint?: string }
export interface EngineCommand { program: string; args: string[]; folder: string }

/** Asked again on every read, so that it follows a language change */
type Text = () => string

interface EngineEvents {
  status: [EngineStatus]
  event: [EventMessage]
  preview: [PreviewFrame]
}

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))
const readRow = (text: string): Row | undefined => { try { return JSON.parse(text) as Row } catch { return undefined } }

export class Engine extends EventEmitter<EngineEvents> {
  private current: () => EngineStatus = () => ({ status: 'starting' })
  get status(): EngineStatus { return this.current() }
  private process: ChildProcess | undefined
  /** Address of the open connection; no requests are sent without one */
  private address: Address | undefined
  /** Kept after a disconnect too, so that quitting still closes the engine properly */
  private lastAddress: Address | undefined
  private file = ''
  private socket: WebSocket | undefined
  private closing = false
  private checking = false
  private connection = 0
  /** A new process or a disconnect cancels the previous connection loop */
  private kind = 0
  private crashes: number[] = []
  private timer: NodeJS.Timeout | undefined
  private lastError = ''
  private pending: ((a: Address | undefined) => void)[] = []
  /** Cuts open requests on close: one left open can delay the end of the Electron process by tens of seconds */
  private readonly stopper = new AbortController()

  constructor(private readonly root: string, private readonly command: EngineCommand) { super() }

  start(): void {
    if (this.closing) return
    const kind = ++this.kind
    if (this.status.status !== 'connection_lost') this.change(() => ({ status: 'starting' }))
    this.lastError = ''
    this.lastAddress = undefined
    const child = spawn(this.command.program, [...this.command.args, '--root', this.root], {
      cwd: this.command.folder, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, PYTHONUTF8: '1', IMG2AGENT_LANGUAGE: language() },
    })
    this.process = child
    let left = ''
    let reason: Text = () => ''
    let hint = ''
    const expired = () => { if (this.process === child) { reason = () => t('The engine did not start in time.'); child.kill() } }
    let duration = setTimeout(expired, STARTUP_MS)
    const row = (text: string) => {
      const s = readRow(text)
      if (!s || this.kind !== kind) return
      clearTimeout(duration)
      if (s.closing) {
        this.change(() => ({ status: 'waiting' }))
        duration = setTimeout(expired, PREVIOUS_SHUTDOWN_MS)
      } else if (s.error) { const { error } = s; reason = () => error; hint = s.hint ?? '' }
      else if (s.window) { this.file = s.window; void this.connect(kind) }
    }
    child.stdout!.on('data', (part: Buffer) => {
      left += part.toString()
      const rows = left.split('\n')
      left = rows.pop()!
      rows.forEach(row)
    })
    child.stderr!.on('data', (part: Buffer) => { this.lastError = (this.lastError + part.toString()).slice(-2000) })
    child.on('error', (error) => { clearTimeout(duration); this.process = undefined; this.crashed(() => t('The engine could not be started: {error}', { error: error.message })) })
    child.on('exit', (code) => {
      clearTimeout(duration)
      if (this.process !== child) return
      this.process = undefined
      // Another engine is open: the connection line has been written or is about to be read.
      if (code === LOCK_FROZEN) this.cancel(reason, () => hint)
      else if (code !== ALREADY_RUNNING) {
        const last = code === 0 ? '' : this.lastError.trim().split('\n').at(-1) ?? ''
        this.crashed(() => reason() || last, hint)
      }
    })
  }

  /** The connection info is in a file, written just before the engine is ready, also by an engine someone else started. */
  private async connect(kind: number): Promise<void> {
    const start = Date.now()
    for (let trial = 0; ; trial++) {
      if (this.closing || this.kind !== kind) return
      try {
        const info = JSON.parse(readFileSync(this.file, 'utf8')) as Address
        if (await this.openSocket(info, kind)) return
      } catch { /* not written yet, or deleted by an engine that is closing */ }
      if (this.closing || this.kind !== kind) return
      if (!this.process && trial >= 8) { this.start(); return }       // the other engine is gone: start our own, or wait for it
      if (Date.now() - start > UNANSWERED_MS) { this.cancel(() => t('The engine is not responding.'), () => t('Try again. The engine will be restarted.')); return }
      await sleep(Math.min(2000, 150 + trial * 100))
    }
  }

  private openSocket(info: Address, kind: number): Promise<boolean> {
    return new Promise((finished) => {
      const socket = new WebSocket(`ws://127.0.0.1:${info.port}/events?key=${encodeURIComponent(info.key)}`)
      socket.binaryType = 'arraybuffer'
      let opened = false
      // A handshake that hangs is retried; otherwise the window would wait forever.
      const duration = setTimeout(() => { socket.close(); finished(false) }, HANDSHAKE_MS)
      socket.onopen = () => {
        clearTimeout(duration)
        if (this.closing || this.kind !== kind) { socket.close(); finished(false); return }
        opened = true
        this.socket = socket
        this.address = this.lastAddress = info
        this.checking = false
        this.watch(this.requested)
        const connection = ++this.connection
        this.change(() => ({ status: 'ready', connection }))
        for (const f of this.pending.splice(0)) f(info)
        finished(true)
      }
      socket.onmessage = (m: MessageEvent<string | ArrayBuffer>) => { if (this.socket === socket) this.message(m.data) }
      socket.onclose = () => {
        if (!opened) { clearTimeout(duration); finished(false); return }
        this.connection_lost(socket)
      }
    })
  }

  /** The event connection is gone. If the engine lives (sleep, freeze) reconnect; if it died the exit event starts a new one. */
  private connection_lost(socket: WebSocket): void {
    if (this.socket !== socket) return
    this.socket = this.address = undefined
    if (this.closing) return
    this.change(() => ({ status: 'connection_lost', message: '' }))
    void this.connect(++this.kind)
  }

  /** After sleep: does the engine really answer, even if the connection looks open? */
  async check(): Promise<void> {
    if (this.closing) return
    if (this.status.status === 'error') { this.retry(); return }
    const { socket, address } = this
    if (!socket || !address) return
    const good = await fetch(`http://127.0.0.1:${address.port}/queue`, { headers: { 'x-key': address.key }, signal: AbortSignal.timeout(CHECK_MS) }).then((y) => y.ok, () => false)
    if (good) return
    socket.close()
    this.connection_lost(socket)
  }

  private message(data: string | ArrayBuffer): void {
    if (typeof data === 'string') { this.emit('event', JSON.parse(data) as EventMessage); return }
    const length = new DataView(data).getUint32(0)
    const header = JSON.parse(new TextDecoder().decode(new Uint8Array(data, 4, length))) as Omit<PreviewFrame, 'data'>
    this.emit('preview', { ...header, data: new Uint8Array(data.slice(4 + length)) })
  }

  private crashed(reason: Text, hint = ''): void {
    if (this.closing) return
    this.kind++
    this.address = this.socket = undefined
    const now = Date.now()
    this.crashes = [...this.crashes.filter((z) => now - z < CRASH_WINDOW_MS), now]
    const order = this.crashes.length - 1
    if (order >= WAIT_SECONDS.length) { this.cancel(hint ? reason : () => t('The engine is not running.'), () => hint || reason() || t('The log file may have details.')); return }
    this.change(() => ({ status: 'connection_lost', message: reason() }))
    clearTimeout(this.timer)
    this.timer = setTimeout(() => this.start(), WAIT_SECONDS[order] * 1000)
  }

  private cancel(message: Text, hint: Text): void {
    this.change(() => ({ status: 'error', message: message(), hint: hint() }))
    for (const f of this.pending.splice(0)) f(undefined)
  }

  retry(): void {
    if (this.socket || this.status.status !== 'error') return
    const frozen = this.process
    this.process = undefined
    frozen?.kill()
    this.crashes = []
    this.current = () => ({ status: 'starting' })
    this.start()
  }

  private change(status: () => EngineStatus): void {
    this.current = status
    this.emit('status', this.status)
  }

  private requested = false

  watch(open: boolean): void {
    this.requested = open
    if (this.socket?.readyState !== WebSocket.OPEN || this.checking === open) return
    this.checking = open
    this.socket.send(JSON.stringify({ kind: 'watch', open }))
  }

  /** The address when the engine is ready; while it starts, waits up to wait_ms. */
  private readyAddress(wait_ms: number): Promise<Address | undefined> {
    if (this.address) return Promise.resolve(this.address)
    if (this.status.status === 'error' || this.closing) return Promise.resolve(undefined)
    return new Promise((finished) => {
      const ok = (a: Address | undefined) => { clearTimeout(duration); finished(a) }
      const duration = setTimeout(() => { this.pending = this.pending.filter((f) => f !== ok); finished(undefined) }, wait_ms)
      this.pending.push(ok)
    })
  }

  /** path: with the leading / and the query. undefined without an engine. */
  async request(path: string, option: RequestInit = {}, wait_ms = 20_000): Promise<Response | undefined> {
    const address = await this.readyAddress(wait_ms)
    if (!address) return undefined
    const headers = new Headers(option.headers)
    headers.set('x-key', address.key)
    const signal = option.signal ? AbortSignal.any([option.signal, this.stopper.signal]) : this.stopper.signal
    return fetch(`http://127.0.0.1:${address.port}${path}`, { ...option, signal, headers })
  }

  async json<T>(method: string, path: string, body?: unknown): Promise<T | undefined> {
    try {
      const reply = await this.request(path, {
        method: method, headers: { 'content-type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body),
      })
      return reply?.ok ? (await reply.json()) as T : undefined
    } catch { return undefined }
  }

  /** Waits for the engine to back up and close. A silent or starting engine is not waited for; only a process we started is
   * killed. Takes at most CLOSE_REPLY_MS + SHUTDOWN_MS. */
  async close(): Promise<void> {
    this.closing = true
    this.stopper.abort()
    this.kind++
    clearTimeout(this.timer)
    for (const f of this.pending.splice(0)) f(undefined)
    const { process: child } = this
    const address = this.address ?? this.lastAddress
    const output = child && (child.exitCode !== null || child.signalCode !== null ? Promise.resolve() : new Promise<void>((r) => { child.once('exit', () => r()) }))
    const accepted = !!address && await fetch(`http://127.0.0.1:${address.port}/close`, {
      method: 'POST', headers: { 'x-key': address.key }, signal: AbortSignal.timeout(CLOSE_REPLY_MS),
    }).then((y) => y.ok, () => false)
    this.socket?.close()
    if (!child || !output) return
    if (accepted) await Promise.race([output, sleep(SHUTDOWN_MS)])
    if (child.exitCode === null && child.signalCode === null) { child.kill(); await Promise.race([output, sleep(1000)]) }
  }
}
