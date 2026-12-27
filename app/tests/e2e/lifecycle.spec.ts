// Start and quit: the first quit always works, and the window either connects or says why not.
// Stress run: ROUNDS=20 npx playwright test lifecycle --workers=5
import { execFileSync, spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import type { ElectronApplication, Page } from '@playwright/test'
import { expect, openWindow, scenePrompt, FakeComfy, test as base, generateButton } from './environment'

const ROUNDS = Number(process.env.ROUNDS ?? 1)
/** PACKAGE=1: the same tests with the packaged app */
const PROGRAM = process.env.PACKAGE ? path.resolve(import.meta.dirname, '../../dist/package/win-unpacked/img2agent.exe') : undefined
const PYTHON = path.resolve(import.meta.dirname, '../../../engine/.venv/Scripts/python.exe')
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
const alive = (pid: number) => { try { process.kill(pid, 0); return true } catch { return false } }
/** Freezes or resumes the process */
const freeze = (pid: number, stop: boolean) => execFileSync(PYTHON, ['-c', `import ctypes;h=ctypes.windll.kernel32.OpenProcess(0x0800,False,${pid});f=ctypes.windll.ntdll.${stop ? 'NtSuspendProcess' : 'NtResumeProcess'};f.argtypes=[ctypes.c_void_p];f(h)`])

interface Stage { folder: string; root: string; profile: string; comfy: FakeComfy; durations: number[] }
interface Window { app: ElectronApplication; page: Page; written: string[] }
type GlobalEngine = { engine: { status: { status: string }; socket?: WebSocket; address?: { port: number }; check(): Promise<void> } }

const test = base.extend<{ stage: Stage }>({
  stage: async ({}, use, info) => {
    info.setTimeout(60_000 + ROUNDS * 25_000)
    const folder = await mkdtemp(path.join(tmpdir(), 'img2agent-lifecycle-'))
    const root = path.join(folder, 'root')
    const comfy = await FakeComfy.open(root)
    const a: Stage = { folder, root, profile: path.join(folder, 'profile'), comfy, durations: [] }
    await use(a)
    await comfy.close()
    if (a.durations.length) console.log(`${info.title}: ${a.durations.length} exits, median ${[...a.durations].sort((x, y) => x - y)[a.durations.length >> 1]} ms, longest ${Math.max(...a.durations)} ms`)
    // The main process must have no uncaught error.
    const log = path.join(root, 'cache', 'window.log')
    expect(existsSync(log) ? await readFile(log, 'utf8') : '').toBe('')
    await rm(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 })
  },
})

const open = (a: Stage): Promise<Window> => openWindow(a.root, a.profile, {}, PROGRAM)
const ready = (p: Window) => p.page.locator('[data-comfy=open]').waitFor({ timeout: 40_000 })
const engineStatus = (p: Window) => p.app.evaluate(() => (globalThis as unknown as GlobalEngine).engine.status.status)
/** The engine itself: in development the started process is only the venv launcher. */
const enginePid = async (a: Stage) => (JSON.parse(await readFile(path.join(a.root, '.engine.json'), 'utf8')) as { pid: number }).pid

/** One quit request; the test fails if the process does not end within the limit. */
async function exit(a: Stage, p: Window, limit = 8000): Promise<void> {
  const process = p.app.process()
  const pid = process.pid!
  const press = Date.now()
  const finished = new Promise<boolean>((r) => { if (process.exitCode !== null) r(true); else process.once('exit', () => r(true)) })
  await p.app.evaluate(({ app }) => { setImmediate(() => app.quit()) }).catch(() => undefined)
  const done = await Promise.race([finished, sleep(limit).then(() => false)])
  if (!done) {
    console.log((await readFile(path.join(a.root, 'cache', 'engine.log'), 'utf8')).slice(-1200))
    try { execFileSync('taskkill', ['/F', '/T', '/PID', String(pid)], { stdio: 'ignore' }) } catch { /* ended meanwhile */ }
  }
  expect(done, `the first quit did not finish within ${limit} ms`).toBe(true)
  a.durations.push(Date.now() - press)
}

test('quits in the first seconds after the start', async ({ stage: a }) => {
  for (let n = 0; n < Math.max(ROUNDS, 3); n++) {
    const p = await open(a)
    await sleep(ROUNDS > 1 ? n * 3900 / ROUNDS : n * 700)
    await exit(a, p, 5000)
  }
})

test('an app opened again while closing starts by itself and connects', async ({ stage: a }) => {
  for (let n = 0; n < ROUNDS; n++) {
    const p = await open(a)
    await ready(p)
    const old = p.app.process().pid!
    const finished = new Promise((r) => p.app.process().once('exit', r))
    // Playwright's own launch options must not reach the new process.
    await p.app.evaluate(({ app }, entry) => { const original = app.relaunch.bind(app); app.relaunch = () => original({ args: entry ? [entry] : [] }) }, PROGRAM ? '' : path.resolve(import.meta.dirname, '../..'))
    await p.app.evaluate(({ app }, delay) => { setImmediate(() => app.quit()); setTimeout(() => { app.emit('second-instance'); app.emit('second-instance') }, delay) }, n * 15 % 120).catch(() => undefined)
    await finished
    const read = async () => { try { return JSON.parse(await readFile(path.join(a.root, '.engine.json'), 'utf8')) as { pid: number; port?: number; key: string } } catch { return undefined } }
    await expect.poll(async () => {
      const b = await read()
      if (!b?.port) return false
      return fetch(`http://127.0.0.1:${b.port}/status`, { headers: { 'x-key': b.key } }).then(async (y) => ((await y.json()) as { windowed: boolean }).windowed, () => false)
    }, { timeout: 30_000 }).toBe(true)
    // Playwright does not own the new process: it is the parent of its engine, and only that one is ended.
    const { pid } = (await read())!
    const parentsById = execFileSync('powershell.exe', ['-NoProfile', '-Command', `$p=${pid}; while ($p) { $x = Get-CimInstance Win32_Process -Filter "ProcessId=$p"; if (!$x) { break }; if ($x.Name -match 'electron|img2agent') { $x.ProcessId }; $p = if ($x.Name -match 'electron|img2agent') { 0 } else { $x.ParentProcessId } }`]).toString().trim()
    expect(Number(parentsById)).not.toBe(old)
    execFileSync('taskkill', ['/F', '/T', '/PID', parentsById])
    await expect.poll(() => alive(pid)).toBe(false)
  }
})

test('says that the previous engine is finishing its backup and connects once the lock is free', async ({ stage: a }) => {
  for (let n = 0; n < ROUNDS; n++) {
    const lock = spawn(PYTHON, ['-c', 'import msvcrt,sys;h=open(sys.argv[1],"a+b");h.seek(0);msvcrt.locking(h.fileno(),msvcrt.LK_NBLCK,1);print(1,flush=True);sys.stdin.read()', path.join(a.root, '.engine.lock')])
    await new Promise((r) => lock.stdout.once('data', r))
    await writeFile(path.join(a.root, '.engine.json'), JSON.stringify({ closing: true, pid: 1 }))
    const p = await open(a)
    await expect(p.page.locator('.message')).toContainText('Finishing the backup of the last session', { timeout: 15_000 })
    if (n % 2) { await exit(a, p, 4000); lock.stdin.end(); continue }          // quitting works from this state too
    lock.stdin.end()
    await ready(p)
    await exit(a, p)
  }
})

test('the first quit works with a dead, frozen or disconnected engine', async ({ stage: a }) => {
  for (let n = 0; n < ROUNDS; n++) {
    // Dead, waiting to be restarted
    let p = await open(a)
    await ready(p)
    for (let i = 0; i < 1 + n % 3; i++) { const pid = await enginePid(a).catch(() => 0); if (pid) { try { process.kill(pid) } catch { /* already gone */ } } await sleep(150 + n * 40 % 700) }
    await exit(a, p)
    // Frozen
    p = await open(a)
    await ready(p)
    const frozen = await enginePid(a)
    freeze(frozen, true)
    await exit(a, p, 6000)
    expect(alive(frozen)).toBe(false)
    // The event connection is lost but the engine is alive: quits with a backup
    p = await open(a)
    await ready(p)
    await rm(path.join(a.root, 'backups'), { recursive: true, force: true })
    await p.app.evaluate(({ app }) => { const { engine } = globalThis as unknown as GlobalEngine; engine.socket!.close(); setTimeout(() => app.quit(), 5) }).catch(() => undefined)
    await exit(a, p)
    expect((await readdir(path.join(a.root, 'backups'))).some((d) => d.endsWith('.zip'))).toBe(true)
  }
})

test('the first quit works during a job and during a backup', async ({ stage: a }) => {
  for (let n = 0; n < ROUNDS; n++) {
    let p = await open(a)
    await ready(p)
    await a.comfy.command('hold')
    await scenePrompt(p.page).fill(`hill ${n}`)
    await generateButton(p.page).click()
    await p.page.locator('.job-card.busy').waitFor()
    await exit(a, p)
    await a.comfy.command('drop')
    p = await open(a)
    await ready(p)
    void p.page.evaluate(() => fetch('/m/backup', { method: 'POST' })).catch(() => undefined)
    await sleep(n * 10 % 100)
    await exit(a, p)
  }
})

test('reconnects to a living engine after a lost connection, also after sleep', async ({ stage: a }) => {
  const p = await open(a)
  await ready(p)
  const pid = await enginePid(a)
  for (let n = 0; n < Math.max(2, ROUNDS); n++) {
    await p.app.evaluate(() => { (globalThis as unknown as GlobalEngine).engine.socket!.close() })
    await expect.poll(() => engineStatus(p), { timeout: 10_000 }).toBe('ready')
    await expect(p.page.getByRole('status').filter({ hasText: 'Engine reconnected' })).toBeVisible()
  }
  // Back from sleep: the connection looks open but the other side does not answer.
  await p.app.evaluate(async () => { const { engine } = globalThis as unknown as GlobalEngine; engine.address = { ...engine.address!, port: 9 }; await engine.check() })
  await expect.poll(() => engineStatus(p), { timeout: 10_000 }).toBe('ready')
  expect(await enginePid(a)).toBe(pid)
  await scenePrompt(p.page).fill('sea')
  await generateButton(p.page).click()
  await expect(p.page.locator('.small:not(.pending)')).toHaveCount(1)
  await exit(a, p)
})

test('an uncaught error in the main process opens no dialog and the app goes on', async ({ stage: a }) => {
  const p = await open(a)
  await ready(p)
  await p.app.evaluate(() => { setTimeout(() => { throw new Error('test error') }, 0) })
  await expect.poll(() => existsSync(path.join(a.root, 'cache', 'window.log'))).toBe(true)
  await scenePrompt(p.page).fill('sea')
  await exit(a, p)
  const log = path.join(a.root, 'cache', 'window.log')
  expect(await readFile(log, 'utf8')).toContain('test error')
  await rm(log)
  await mkdir(a.root, { recursive: true })
})
