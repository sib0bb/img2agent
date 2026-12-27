// Epoch test with a real ComfyUI and a real training: at most 12 draft images, nothing in the output folder, on a copy of the data.
//   REAL=1 npx playwright test -c playwright.real.config.ts real/epoch
// ComfyUI must be running. Only times and counts are printed; names, prompts and images are neither printed nor kept.
import { spawn } from 'node:child_process'
import { cp, mkdtemp, readdir, readFile, rm, stat } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { createInterface } from 'node:readline'
import { expect, test, type Page } from '@playwright/test'
import type { Settings, Trainings, EpochProject } from '../../src/api/types'
import { goTo, openWindow, windowLink } from '../e2e/environment'

const DATA = path.resolve(import.meta.dirname, '../../../dev-data')
const ENGINE = path.resolve(import.meta.dirname, '../../../engine')
const NEUTRAL = 'upper body, sitting at a cafe table, knit sweater, long skirt, holding a cup, soft window light, looking at viewer'

const send = <T>(s: Page, method: string, path: string, body?: unknown) => s.evaluate(async ([method, path, body]) => {
  const y = await fetch(`/m${path as string}`, { method: method as string, headers: { 'content-type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
  if (!y.ok) throw new Error(`${y.status} ${await y.text()}`)
  return y.json()
}, [method, path, body] as const) as Promise<T>

/** Hash of the decoded pixels. */
const pixels = (s: Page, images: string[]) => s.evaluate(async (l) => {
  const out: string[] = []
  for (const g of l) {
    const b = await createImageBitmap(await (await fetch(`/m/image/${g.split('/').map(encodeURIComponent).join('/')}`)).blob())
    const c = new OffscreenCanvas(b.width, b.height).getContext('2d')!
    c.drawImage(b, 0, 0)
    out.push(`${b.width}x${b.height} ${[...new Uint8Array(await crypto.subtle.digest('SHA-256', c.getImageData(0, 0, b.width, b.height).data))].join('')}`)
  }
  return out
}, images)

/** Duration of every job in ComfyUI's own history (ms), oldest first. */
async function durations(host: string): Promise<number[]> {
  const h = await (await fetch(`http://${host.replace(/^https?:\/\//, '')}/history`)).json() as Record<string, { status: { messages: [string, { timestamp: number }][] } }>
  return Object.values(h).map((x) => x.status.messages).map((m) => ({ press: m.find(([t]) => t === 'execution_start')?.[1].timestamp ?? 0, last: m.find(([t]) => t === 'execution_success')?.[1].timestamp ?? 0 }))
    .sort((a, b) => a.press - b.press).map((x) => x.last - x.press)
}

test('real epoch test', async () => {
  test.skip(!process.env.REAL, 'runs with REAL=1')
  const folder = await mkdtemp(path.join(tmpdir(), 'img2agent-real-'))
  const root = path.join(folder, 'root')
  await cp(DATA, root, { recursive: true })
  let { app, page: s } = await openWindow(root, path.join(folder, 'profile'), { IMG2AGENT_NO_SAVE: '1' })
  const consoleLog: string[] = []
  s.on('console', (m) => { if (m.type() === 'error') consoleLog.push(m.text()) })
  let open = true
  try {
    await s.locator('[data-comfy=open]').waitFor({ timeout: 60_000 })
    const settings = await send<Settings>(s, 'GET', '/settings')
    const previous = (await durations(settings.comfy_address)).length
    const { trainings } = await send<Trainings>(s, 'GET', '/epoch')
    expect(trainings.length).toBe(1)
    const { id } = trainings[0]
    let p = await send<EpochProject>(s, 'GET', `/epoch/${id}`)
    expect(p.epoch_list.length).toBe(2)
    console.log('dataset frames:', p.dataset_frames.length, 'trigger found:', !!p.trigger, 'epochs:', p.epoch_list.length)
    await goTo(s, 'Lab')
    p = await send<EpochProject>(s, 'PATCH', `/epoch/${id}`, {
      epochs: p.epoch_list.map((e) => e.key), base: p.base.split(',').filter((t) => !/nsfw|explicit|sensitive|questionable/i.test(t)).join(','),
      frames: p.dataset_frames.slice(0, 1).map((k) => k.name), fidelity: true, flexibility: true, overfit: true, test_prompts: [], prompts: [{ name: 'Cafe', prompt: NEUTRAL }], seed_count: 1, quality: 'draft',
    })
    expect(p.grid.counts.total).toBe(6)

    // 1. Six cells
    let moment = Date.now()
    await s.getByRole('button', { name: /^Start (test|with the same setup)$/ }).click()
    await s.getByRole('button', { name: 'Review images', exact: true }).waitFor({ timeout: 400_000 })
    console.log('6 images:', Date.now() - moment, 'ms')
    p = await send<EpochProject>(s, 'GET', `/epoch/${id}`)
    console.log('LoRA:', p.grid.cells.map((h) => `${h.status}/${h.lora}${h.lora_message ? ' ' + h.lora_message.replace(/^[^:]*:/, '…:') : ''}`).join(', '))
    expect(p.grid.cells.every((h) => h.status === 'clean' && h.lora === 'verified')).toBe(true)
    const first = p.grid.columns[0].key
    const cells = () => p.grid.cells.filter((h) => h.column === first)
    const before = await pixels(s, cells().map((h) => h.image))
    const other = await pixels(s, p.grid.cells.filter((h) => h.column !== first).map((h) => h.image))
    expect(before.filter((x) => other.includes(x))).toEqual([])          // the epochs really gave different images

    // 2. The same three cells while the window is visible
    await app.evaluate(({ BrowserWindow }) => { const w = BrowserWindow.getAllWindows()[0]; w.setBounds({ x: 40, y: 40, width: 1440, height: 900 }); w.showInactive() })
    await s.getByRole('navigation', { name: 'Steps of the test' }).getByRole('button', { name: 'Generate' }).click()
    const request = { refresh: true, cells: cells().map(({ column, row }) => ({ column, row })) }
    await send(s, 'POST', `/epoch/${id}/generate`, request)
    await s.locator('[data-live=frame]').waitFor({ timeout: 60_000 })
    await expect.poll(async () => (await send<EpochProject>(s, 'GET', `/epoch/${id}`)).grid.jobs.length, { timeout: 200_000, intervals: [1000] }).toBe(0)
    await app.evaluate(({ BrowserWindow }) => { const b = BrowserWindow.getAllWindows()[0]; b.setPosition(-20000, -20000) })
    p = await send<EpochProject>(s, 'GET', `/epoch/${id}`)
    const after = await pixels(s, cells().map((h) => h.image))
    console.log('regenerated cell is identical:', before.map((x, i) => x === after[i]).join(', '), before.map((x) => x.split(' ')[0]).join(' '))
    expect(after).toEqual(before)
    const windowed = await durations(settings.comfy_address)

    // 3. Time to change images in focus mode, with real images
    await s.getByRole('navigation', { name: 'Steps of the test' }).getByRole('button', { name: 'Review' }).click()
    await expect(s.locator('.cleanup')).toHaveText('Same seed, same settings, LoRA loaded')
    await s.locator('.grid-body').evaluate((e) => { e.scrollTop = 0 })
    await s.locator('.grid-row').first().locator('.cell').nth(1).click()
    await s.locator('.pane > canvas[data-ready=true]').waitFor()
    await s.waitForTimeout(600)
    console.log('change in focus mode (ms):', await s.evaluate(async () => {
      const l: number[] = []
      for (const shortcut of ['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowDown', 'ArrowRight', 'ArrowUp', 'ArrowUp', 'ArrowLeft']) {
        const before = document.querySelector('.g-left')!.textContent
        const moment = performance.now()
        document.querySelector('.viewer')!.dispatchEvent(new KeyboardEvent('keydown', { key: shortcut, bubbles: true, cancelable: true }))
        do { await new Promise(requestAnimationFrame) } while ((document.querySelector('.g-left')!.textContent === before || document.querySelector<HTMLElement>('.pane > canvas')!.dataset.ready !== 'true') && performance.now() - moment < 2000)
        l.push(performance.now() - moment)
        await new Promise((r) => setTimeout(r, 300))
      }
      return l.map((x) => x.toFixed(1)).join(' ')
    }))
    await s.keyboard.press('Escape')

    // 4. Blind scores and release (inside the copy)
    await s.getByRole('button', { name: 'Blind comparison' }).click()
    const blind = s.getByRole('dialog', { name: 'Blind comparison' })
    for (const [n, t] of ['1', '2', 'e'].entries()) { await expect(blind.locator('.blind-counter')).toHaveText(`${n + 1}/3`); await s.keyboard.press(t) }
    await expect(blind.getByText('Result')).toBeVisible()
    await s.keyboard.press('Enter')
    await s.getByRole('button', { name: /choose as winner$/ }).first().click()
    await s.getByRole('textbox', { name: 'File name' }).fill('trial_v1')
    moment = Date.now()
    await s.getByRole('button', { name: 'Prepare release' }).click()
    await expect(s.getByText(/^Ready: .+ in the LoRA folder/)).toBeVisible({ timeout: 60_000 })
    console.log('release:', Date.now() - moment, 'ms')
    const release = path.join(root, 'Releases', 'trial_v1')
    expect((await readdir(release)).sort()).toEqual(['info.json', 'trial_v1.safetensors'])
    const text = await readFile(path.join(release, 'info.json'), 'utf8')
    p = await send<EpochProject>(s, 'GET', `/epoch/${id}`)
    const hidden = [...p.grid.rows.map((r) => r.prompt).filter((t) => t.length > 12), ...p.grid.cells.map((h) => h.image), NEUTRAL, 'Cafe', p.base]
    expect(hidden.filter((t) => text.includes(t)).length).toBe(0)
    const info = JSON.parse(text) as Record<string, unknown> & { training: Record<string, unknown> }
    console.log('info.json:', Object.keys(info).join(' '), '| empty training fields:', Object.entries(info.training).filter(([, d]) => d === null || d === '').map(([k]) => k).join(' ') || 'none')
    console.log('copy size (MB):', Math.round((await stat(path.join(release, 'trial_v1.safetensors'))).size / 2 ** 20))
    expect(consoleLog).toEqual([])
    await app.close()
    open = false

    // 5. The same three cells, engine only
    const engine = spawn(path.join(ENGINE, '.venv', 'Scripts', 'python.exe'), ['-m', 'img2agent', '--root', root, '--stay-open'], { cwd: ENGINE, windowsHide: true, env: { ...process.env, IMG2AGENT_NO_SAVE: '1', PYTHONUTF8: '1' } })
    try {
      await new Promise((r) => createInterface({ input: engine.stdout }).once('line', r))
      const { port, key } = await windowLink(root)
      const toEngine = async (method: string, path: string, body?: unknown) => (await fetch(`http://127.0.0.1:${port}${path}`, { method: method, headers: { 'x-key': key, 'content-type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })).json()
      const y = await toEngine('POST', `/epoch/${id}/generate`, request) as { job?: { id: string } }
      expect(y.job).toBeTruthy()
      await expect.poll(async () => (await toEngine('GET', `/jobs/${y.job!.id}`) as { status: string }).status, { timeout: 200_000, intervals: [2000] }).toBe('finished')
      await toEngine('POST', '/close')
    } finally { if (engine.exitCode === null) await new Promise((r) => { engine.once('exit', r); setTimeout(() => { engine.kill(); r(0) }, 15_000) }) }
    const all = await durations(settings.comfy_address)
    expect(all.length - previous).toBeLessThanOrEqual(12)
    console.log('durations (ms) first 6:', windowed.slice(-9, -3).join(' '), '| window visible:', windowed.slice(-3).join(' '), '| engine only:', all.slice(-3).join(' '))
  } finally {
    if (open) await app.close()
    await rm(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 })
  }
})
