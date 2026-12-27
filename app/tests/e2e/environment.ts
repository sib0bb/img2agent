// Every test runs with its own temporary data root, fake ComfyUI, engine and window, so tests run in parallel and never touch real data.
import { spawn, type ChildProcess } from 'node:child_process'
import { mkdir, mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { createInterface, type Interface } from 'node:readline'
import { _electron, test as base, type ElectronApplication, type Page } from '@playwright/test'

const APP = path.resolve(import.meta.dirname, '..', '..')
const ENGINE = path.join(APP, '..', 'engine')

export class FakeComfy {
  info!: { url: string; output: string; lora: string }
  private rows!: Interface
  private process!: ChildProcess
  private pending: ((s: string) => void)[] = []

  static async open(root: string, ...flags: string[]): Promise<FakeComfy> {
    const s = new FakeComfy()
    s.process = spawn(path.join(ENGINE, '.venv', 'Scripts', 'python.exe'), [path.join(ENGINE, 'tests', 'fake_server.py'), '--root', root, ...flags],
      { stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true, env: { ...process.env, PYTHONUTF8: '1', IMG2AGENT_GALLERY: galleryRoot(root) } })
    s.rows = createInterface({ input: s.process.stdout! })
    s.rows.on('line', (l) => s.pending.shift()?.(l))
    s.info = JSON.parse(await s.row()) as FakeComfy['info']
    return s
  }

  private row(): Promise<string> { return new Promise((r) => this.pending.push(r)) }

  async command(...parts: (string | number)[]): Promise<Record<string, unknown>> {
    const reply = this.row()
    this.process.stdin!.write(parts.join('\t') + '\n')
    return JSON.parse(await reply) as Record<string, unknown>
  }

  async close(): Promise<void> {
    const finished = new Promise((r) => this.process.once('exit', r))
    this.process.stdin!.end()
    await finished
  }
}

export interface Environment {
  folder: string
  root: string
  comfy: FakeComfy
  app: ElectronApplication
  page: Page
  /** What the main process printed (notifications) */
  written: string[]
  reopen: () => Promise<void>
  /** Request to the engine as an agent */
  llm: (method: string, route: string, body?: unknown) => Promise<unknown>
}

const appdata = (root: string) => path.join(path.dirname(root), 'appdata')
/** Keeps the gallery index out of the user's folder. */
export const galleryRoot = (root: string) => path.join(path.dirname(root), 'custom')
/** The window's connection to the engine (not kept in the data folder) */
export async function windowLink(root: string): Promise<{ port: number; key: string; pid: number }> {
  const folder = path.join(appdata(root), 'img2agent', 'engine')
  const [name] = (await readdir(folder)).filter((d) => d.endsWith('.json'))
  return JSON.parse(await readFile(path.join(folder, name), 'utf8')) as { port: number; key: string; pid: number }
}

export async function openWindow(root: string, profile: string, extra: Record<string, string> = {}, program?: string): Promise<{ app: ElectronApplication; page: Page; written: string[] }> {
  // A new profile starts in English whatever the language of Windows is; an existing one keeps its own choice.
  await mkdir(profile, { recursive: true })
  await writeFile(path.join(profile, 'window.json'), JSON.stringify({ language: 'en' }), { flag: 'wx' }).catch(() => undefined)
  const { ELECTRON_RUN_AS_NODE: _, ...environment } = process.env
  const app = await _electron.launch({ ...(program ? { executablePath: program, args: [] } : { args: [APP] }), env: {
    ...environment as Record<string, string>, IMG2AGENT_ROOT: root, IMG2AGENT_PROFILE: profile, IMG2AGENT_TEST: '1',
    // The engine must not find and start a real ComfyUI; the window key also stays in the temporary folder.
    LOCALAPPDATA: path.join(profile, 'local'), APPDATA: appdata(root), IMG2AGENT_GALLERY: galleryRoot(root), ...extra,
  } })
  const written: string[] = []
  app.on('console', (m) => written.push(m.text()))
  const page = await app.firstWindow()
  return { app, page, written }
}

export const test = base.extend<{ sample: boolean; training: boolean; environment: Environment; consoleLog: string[] }>({
  sample: [false, { option: true }],
  training: [false, { option: true }],
  consoleLog: async ({}, use) => { await use([]) },
  environment: async ({ sample, training, consoleLog }, use) => {
    const folder = await mkdtemp(path.join(tmpdir(), 'img2agent-'))
    const root = path.join(folder, 'root')
    const comfy = await FakeComfy.open(root, ...(sample ? ['--sample'] : []), ...(training ? ['--training'] : []))
    const o = { folder, root, comfy } as Environment
    const listen = () => {
      o.page.on('console', (m) => { if (m.type() === 'error') consoleLog.push(m.text()) })
      o.page.on('pageerror', (e) => consoleLog.push(String(e)))
    }
    o.reopen = async () => {
      await o.app?.close()
      Object.assign(o, await openWindow(root, path.join(folder, 'profile')))
      listen()
    }
    o.llm = async (method, route, body) => {
      const { port, key } = JSON.parse(await readFile(path.join(root, '.engine.json'), 'utf8')) as { port: number; key: string }
      const y = await fetch(`http://127.0.0.1:${port}${route}`, { method: method, headers: { 'x-key': key, 'x-client': 'Claude', 'content-type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
      return y.json()
    }
    await o.reopen()
    await o.page.locator('[data-comfy=open]').waitFor({ timeout: 25_000 }).catch(async (error: unknown) => {
      const status = await o.app.evaluate(() => {
        const m = (globalThis as unknown as { engine: Record<string, unknown> }).engine
        const process = m.process as { pid?: number; exitCode: number | null; stdout?: { bytesRead?: number; readableFlowing?: boolean } } | undefined
        return JSON.stringify({ status: m.status, file: m.file, kind: m.kind, socket: (m.socket as { readyState?: number } | undefined)?.readyState, pid: process?.pid, exit: process?.exitCode, loading: process?.stdout?.bytesRead, flowing: process?.stdout?.readableFlowing, lastError: m.lastError })
      }).catch(String)
      const engineReply = await readFile(path.join(root, '.engine.json'), 'utf8').then(async (j) => {
        const { port } = JSON.parse(j) as { port: number }
        return fetch(`http://127.0.0.1:${port}/status`, { signal: AbortSignal.timeout(3000) }).then((y) => `HTTP ${y.status}`, String)
      }).catch(String)
      const log = await readFile(path.join(root, 'cache', 'engine.log'), 'utf8').catch(String)
      throw new Error(`Did not connect. Engine: ${status}\nEngine reply: ${engineReply}\nScreen: ${(await o.page.locator('body').innerText().catch(String)).replace(/\s+/g, ' ')}\nRoot: ${(await readdir(root, { recursive: true }).catch(() => [])).filter((d) => !d.includes('characters')).join(' ')}\nLog: ${log.slice(-3000)}\n${String(error)}`)
    })
    // The characters arrive after the connection; typing into a list before that finds nothing.
    await scenePrompt(o.page).waitFor({ timeout: 15_000 })
    await use(o)
    await o.app.close().catch(() => undefined)
    await comfy.close()
    await rm(folder, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
  },
})

export { expect } from '@playwright/test'

export const goTo = (page: Page, area: string) => page.getByRole('navigation', { name: 'Areas' }).getByRole('button', { name: area }).click()
export const scenePrompt = (page: Page) => page.getByRole('textbox', { name: 'Scene prompt' })
export const generateButton = (page: Page) => page.getByRole('button', { name: /^(Generate( \d+)?|Add to queue.*)$/ }).first()
export const finishJob = (page: Page) => page.getByRole('button', { name: 'Queue is empty' }).waitFor({ timeout: 20_000 })

/** A drop from File Explorer: the page gets real File objects. */
export async function dropFile(page: Page, target: string, files: { name: string; data: Buffer }[]): Promise<void> {
  const transfer = await page.evaluateHandle((l) => {
    const dt = new DataTransfer()
    for (const d of l) dt.items.add(new File([Uint8Array.from(atob(d.data), (c) => c.charCodeAt(0))], d.name))
    return dt
  }, files.map((d) => ({ name: d.name, data: d.data.toString('base64') })))
  for (const event of ['dragover', 'drop']) await page.locator(target).dispatchEvent(event, { dataTransfer: transfer, bubbles: true, cancelable: true })
}
