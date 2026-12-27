// Gallery with really generated neutral images: its own data root and output folder, never the user's output folder.
//   GALLERY_TEST=<folder with root, output> npx playwright test -c playwright.real.config.ts gallery
import path from 'node:path'
import { expect, test } from '@playwright/test'
import { goTo, openWindow } from '../e2e/environment'
import { resize } from '../screens/screens'

const T = process.env.GALLERY_TEST ?? ''

test('gallery with real images', async () => {
  test.skip(!T, 'runs with GALLERY_TEST=<folder>')
  const { app, page: s } = await openWindow(path.join(T, 'root'), path.join(T, 'profile'), { IMG2AGENT_GALLERY: path.join(T, 'custom'), IMG2AGENT_NO_SAVE: '1' })
  const consoleLog: string[] = []
  s.on('console', (m) => { if (m.type() === 'error') consoleLog.push(m.text()) })
  const pull = async (name: string) => {
    await s.waitForFunction(() => [...document.images].every((i) => i.complete))
    await s.waitForTimeout(350)
    await s.screenshot({ path: path.join(T, 'screen', `${name}.png`) })
  }
  try {
    await resize(s, 1440, 900)
    await goTo(s, 'Gallery')
    const setting = await s.evaluate(async () => (await fetch('/m/settings')).json() as Promise<{ output_folder?: string }>)
    expect(path.resolve(String(setting.output_folder))).toBe(path.resolve(T, 'output'))
    await s.locator('.tiles .small').first().click()
    await s.locator('.inspector .info').waitFor()
    const appear = await s.evaluate(async () => {
      const moment = performance.now()
      await Promise.all([...document.querySelectorAll<HTMLImageElement>('.tiles img')].map((i) => i.decode()))
      return { ms: Math.round(performance.now() - moment), empty: [...document.querySelectorAll<HTMLImageElement>('.tiles img')].filter((i) => !i.naturalWidth).length, gone: document.querySelectorAll('.no-picture').length }
    })
    console.log('thumbnails:', JSON.stringify(appear))
    expect(appear).toMatchObject({ empty: 0, gone: 0 })
    await s.waitForTimeout(1500)
    await pull('1-dark')
    for (const selector of ['.inspector-body', '.list-tools']) expect(await s.locator(selector).evaluate((e) => e.scrollWidth - e.clientWidth), selector).toBeLessThanOrEqual(0)
    await s.getByRole('textbox', { name: 'Search prompts' }).fill('red dress')
    await expect(s.getByText('4 images', { exact: true })).toBeVisible()
    await pull('2-search')
    await s.getByRole('button', { name: 'Folder', exact: true }).click()
    await pull('3-menu')
    await s.keyboard.press('Escape')
    await s.evaluate(() => { document.documentElement.dataset.theme = 'light' })
    await s.getByRole('button', { name: 'Clear', exact: true }).click()
    await resize(s, 1024, 680)
    await pull('4-light-narrow')
    await resize(s, 1440, 900)
    await s.locator('.tiles .small').nth(1).dblclick()
    await s.locator('.pane canvas[data-ready=true]').waitFor()
    await pull('5-viewer')
    expect(consoleLog).toEqual([])
  } finally { await app.close() }
})

test('gallery stays smooth with thousands of images', async () => {
  test.skip(!process.env.GALLERY_LARGE, 'runs with GALLERY_LARGE=<folder>')
  const B = process.env.GALLERY_LARGE!
  const { app, page: s } = await openWindow(path.join(B, 'root'), path.join(B, 'profile'), { IMG2AGENT_NO_SAVE: '1', IMG2AGENT_GALLERY: path.join(B, 'custom') })
  try {
    await resize(s, 1920, 1080)
    await goTo(s, 'Gallery')
    await expect(s.getByText(/^4,000 images$/)).toBeVisible({ timeout: 40_000 })
    const measure = await s.evaluate(async () => {
      const g = document.querySelector('.tiles-list')!
      const frame = () => new Promise<number>((r) => requestAnimationFrame(r))
      const duration: number[] = []
      let last = await frame()
      const press = performance.now()
      let bottom = 0                 // frames in a row at the end: if no new page comes the list is done
      while (performance.now() - press < 25_000 && bottom < 60) { bottom = g.scrollTop + g.clientHeight >= g.scrollHeight - 2 ? bottom + 1 : 0; g.scrollTop += 260; const t = await frame(); duration.push(t - last); last = t }
      const scrolled = Math.round(g.scrollTop)
      const moment = performance.now()
      const loaded = () => [...document.querySelectorAll<HTMLImageElement>('.tiles img')].every((i) => i.complete && i.naturalWidth)
      while (!loaded() && performance.now() - moment < 20_000) await frame()
      duration.sort((a, b) => a - b)
      return { frame: duration.length, median: Math.round(duration[duration.length >> 1]), y99: Math.round(duration[Math.floor(duration.length * 0.99)]), longest: Math.round(duration.at(-1)!), scrolled, when_idle_ms: Math.round(performance.now() - moment), drawn: document.querySelectorAll('.tiles .small').length }
    })
    console.log('scroll:', JSON.stringify(measure))
    const moment = Date.now()
    await s.getByRole('textbox', { name: 'Search prompts' }).fill('red dress')
    await expect(s.getByText(/^1,\d{3} images$/)).toBeVisible()
    console.log('search (with the 250 ms typing delay):', Date.now() - moment, 'ms')
  } finally { await app.close() }
})
