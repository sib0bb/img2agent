// The packaged app (after npm run package) with a fake ComfyUI and temporary data.
//   PACKAGE=1 npx playwright test -c playwright.real.config.ts package
import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { expect, test } from '@playwright/test'
import { openWindow, scenePrompt, FakeComfy, generateButton } from '../e2e/environment'

const PROGRAM = path.resolve(import.meta.dirname, '../../dist/package/win-unpacked/img2agent.exe')
const processes = () => execFileSync('powershell.exe', ['-NoProfile', '-Command', "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like '*win-unpacked*' } | ForEach-Object { $_.Name }"]).toString().trim()

test('the package opens, generates and leaves no process behind', async () => {
  test.skip(!process.env.PACKAGE, 'runs with PACKAGE=1')
  expect(existsSync(PROGRAM)).toBe(true)
  const folder = await mkdtemp(path.join(tmpdir(), 'img2agent-package-'))
  const root = path.join(folder, 'root')
  const comfy = await FakeComfy.open(root)
  const press = Date.now()
  const { app, page } = await openWindow(root, path.join(folder, 'profile'), undefined, PROGRAM)
  try {
    await page.locator('.sidebar').waitFor()
    console.log(`window shown: ${Date.now() - press} ms`)
    await scenePrompt(page).waitFor({ timeout: 30_000 })
    console.log(`engine ready, characters loaded: ${Date.now() - press} ms`)
    expect(await app.evaluate(({ app }) => [app.isPackaged, app.getName()])).toEqual([true, 'img2agent'])
    expect(processes()).toContain('engine.exe')
    await scenePrompt(page).fill('quiet harbor')
    await generateButton(page).click()
    await expect(page.locator('.small:not(.pending)')).toHaveCount(1)
    expect(await readdir(comfy.info.output)).toHaveLength(1)
    // Idle CPU: the first call starts the counter, the second gives the average in between.
    const measure = () => app.evaluate(({ app }) => app.getAppMetrics().map((m) => ({ kind: m.type, cpu: m.cpu.percentCPUUsage, mb: Math.round(m.memory.workingSetSize / 1024) })))
    await measure()
    await page.waitForTimeout(6000)
    const m = await measure()
    console.log(`idle CPU: ${m.reduce((t, x) => t + x.cpu, 0).toFixed(2)}%, memory: ${m.reduce((t, x) => t + x.mb, 0)} MB`)
  } finally {
    await app.close()
    await comfy.close()
  }
  await expect.poll(processes, { timeout: 15_000 }).toBe('')
  expect(existsSync(path.join(root, '.engine.json'))).toBe(false)
  expect((await readdir(path.join(root, 'backups'))).some((d) => d.endsWith('.zip'))).toBe(true)
  await rm(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 })
})

test('the package opens the data folder named in location.json', async () => {
  test.skip(!process.env.PACKAGE, 'runs with PACKAGE=1')
  const folder = await mkdtemp(path.join(tmpdir(), 'img2agent-location-'))
  const root = path.join(folder, 'Café Files')
  const profile = path.join(folder, 'profile')
  const comfy = await FakeComfy.open(root)
  await mkdir(profile, { recursive: true })
  await writeFile(path.join(profile, 'location.json'), JSON.stringify({ data: root }))
  const { app, page } = await openWindow(root, profile, { IMG2AGENT_ROOT: '' }, PROGRAM)
  try {
    await scenePrompt(page).waitFor({ timeout: 30_000 })          // the characters came from that folder
    expect(existsSync(path.join(root, '.engine.json'))).toBe(true)
  } finally {
    await app.close()
    await comfy.close()
  }
  await expect.poll(processes, { timeout: 15_000 }).toBe('')
  await rm(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 })
})
