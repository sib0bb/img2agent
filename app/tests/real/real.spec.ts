// Run by hand with a real ComfyUI: at most 6 neutral images, nothing in the output folder, on a copy of the data.
//   REAL=1 npx playwright test -c playwright.real.config.ts
// No screenshots or logs are kept; only times are printed.
import { cp, mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { expect, test } from '@playwright/test'
import { goTo, openWindow, scenePrompt, generateButton } from '../e2e/environment'

const DATA = path.resolve(import.meta.dirname, '../../../dev-data')

test('real ComfyUI: preview, generation, stop, upscale', async () => {
  test.skip(!process.env.REAL, 'runs with REAL=1')
  const folder = await mkdtemp(path.join(tmpdir(), 'img2agent-real-'))
  const root = path.join(folder, 'root')
  await cp(DATA, root, { recursive: true })
  const press = Date.now()
  const { app, page } = await openWindow(root, path.join(folder, 'profile'), { IMG2AGENT_NO_SAVE: '1' })
  const consoleLog: string[] = []
  page.on('console', (m) => { if (m.type() === 'error') consoleLog.push(m.text()) })
  const duration = (name: string, moment = press) => console.log(`${name}: ${Date.now() - moment} ms`)
  try {
    await page.locator('.form').waitFor()
    duration('window shown')
    await scenePrompt(page).waitFor()
    duration('characters loaded')
    await goTo(page, 'Characters')
    await page.locator('.kl-row').first().waitFor()
    console.log('rows drawn:', await page.locator('.kl-row').count())
    // Long names and a large library must not make any screen overflow sideways.
    for (const [w, h] of [[1024, 680], [1440, 900]]) {
      await page.setViewportSize({ width: w, height: h })
      for (const field of ['Studio', 'Characters', 'Settings']) {
        await goTo(page, field)
        await page.waitForTimeout(400)
        const overflowing = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>('.sidebar,.title,.form,.scene-footer,.inspector-body,.list-tools,.settings main')].filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => `${e.className}: ${[...e.querySelectorAll('*')].filter((c) => c.getBoundingClientRect().right > e.getBoundingClientRect().left + e.clientWidth + 1).slice(0, 4).map((c) => c.getAttribute('class') ?? c.tagName).join(' > ')}`))
        expect(overflowing, `${field} ${w}`).toEqual([])
      }
    }
    if (await page.locator('[data-comfy=closed]').count()) {
      const moment = Date.now()
      await page.locator('.comfy').click()
      await page.locator('[data-comfy=open]').waitFor({ timeout: 170_000 })
      duration('ComfyUI started', moment)
    } else await page.locator('[data-comfy=open]').waitFor({ timeout: 30_000 })

    // Neutral scenery: no character, a temporary record from the template.
    await goTo(page, 'Characters')
    await page.getByRole('button', { name: 'New character' }).click()
    await page.getByRole('button', { name: /From a LoRA/ }).click()
    await page.getByRole('button', { name: 'Without a LoRA, from the template only' }).click()
    const shellWindow = page.getByRole('dialog', { name: 'New character' })
    await shellWindow.getByRole('textbox', { name: 'Name', exact: true }).fill('Scenery Trial')
    await shellWindow.getByRole('button', { name: 'Add', exact: true }).click()
    await expect(page.getByRole('textbox', { name: 'Character name' })).toHaveValue('Scenery Trial')
    const base = page.getByRole('textbox', { name: 'Base prompt' })
    await base.fill('masterpiece, best quality, score_7, scenery, no humans,')
    await base.blur()
    await page.locator('.character-actions').getByRole('button', { name: 'Generate' }).click()
    await scenePrompt(page).fill('mountain lake, pine forest, sunrise, mist')
    await page.getByRole('button', { name: 'Increase' }).click()
    await page.evaluate(() => {
      const events: [number, string][] = (window as unknown as { __z: [number, string][] }).__z = []
      window.shell.event((o) => { if (o.kind === 'item') events.push([Date.now(), `${o.data.no} ${o.data.status}`]); if (o.kind === 'progress') events.push([Date.now(), `step ${o.data.value}`]) })
      window.shell.preview((k) => events.push([Date.now(), `frame ${k.no}`]))
    })
    let moment = Date.now()
    await generateButton(page).click()
    await page.locator('[data-live=frame]').waitFor({ timeout: 120_000 })
    duration('first preview frame', moment)
    expect(await page.locator('[data-live=frame]').evaluate((e: HTMLImageElement) => e.naturalWidth)).toBeGreaterThan(32)
    await page.getByRole('button', { name: 'Queue is empty' }).waitFor({ timeout: 180_000 })
    duration('two images', moment)
    console.log('timeline:', (await page.evaluate(() => (window as unknown as { __z: [number, string][] }).__z)).map(([z, name]) => `${z - moment}:${name}`).join(' '))
    const width = await page.getByRole('button', { name: 'Show larger' }).locator('img').evaluate((e: HTMLImageElement) => e.naturalWidth)

    // Stop now: an image starts and is cut off halfway.
    await page.getByRole('button', { name: 'Decrease' }).click()
    await generateButton(page).click()
    await page.locator('.job-card', { hasText: 'step' }).waitFor({ timeout: 60_000 })
    moment = Date.now()
    await page.keyboard.press('Control+.')
    await page.getByRole('button', { name: 'Queue is empty' }).waitFor({ timeout: 30_000 })
    duration('stopped', moment)

    await page.locator('.small:not(.pending)').first().click()
    await page.getByRole('button', { name: 'Upscale', exact: true }).click()
    await page.getByRole('radio', { name: 'Enlarge' }).click()
    await expect(page.getByRole('button', { name: 'Start upscale' })).toBeEnabled()
    moment = Date.now()
    await page.getByRole('button', { name: 'Start upscale' }).click()
    await expect(page.locator('.small em').first()).toHaveText('2×', { timeout: 120_000 })
    duration('upscale', moment)
    await page.getByRole('button', { name: 'Show larger' }).click()
    await expect(page.locator('.pane > canvas')).toHaveAttribute('data-file', new RegExp(`^${width * 2}x`))
    await page.keyboard.press('Escape')
    const cache = await app.evaluate(({ app }) => app.getAppMetrics().map((m) => [m.type, Math.round(m.memory.workingSetSize / 1024)]))
    console.log('memory (MB):', JSON.stringify(cache))
    console.log('console errors:', consoleLog.length)
    expect(consoleLog).toEqual([])
  } finally {
    await app.close()
    await rm(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 })
  }
})
