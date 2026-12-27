// Measures time and memory; the result goes to the console. MEASURE=1 npx playwright test -c playwright.screens.config.ts measure
import type { Page } from '@playwright/test'
import { expect, goTo, test } from '../e2e/environment'
import { resize } from './screens'

test.use({ training: true })
test.skip(!process.env.MEASURE, 'runs with MEASURE=1')

const step = (s: Page, name: string) => s.getByRole('navigation', { name: 'Steps of the test' }).getByRole('button', { name: name }).click()

/** Moves with the arrow keys: time from the key press until the new image is drawn, and the number of empty frames. */
const browse = (s: Page, shortcuts: string[], pause: number) => s.evaluate(async ([list, wait]) => {
  const frame = () => new Promise<number>((r) => requestAnimationFrame(r))
  const canvas = () => document.querySelector<HTMLCanvasElement>('.pane > canvas')!
  const place = () => document.querySelector('.g-left')!.textContent
  const durations: number[] = []
  const stuck: string[] = []
  let empty = 0
  for (const shortcut of list as string[]) {
    const before = place()
    const moment = performance.now()
    document.querySelector('.viewer')!.dispatchEvent(new KeyboardEvent('keydown', { key: shortcut, bubbles: true, cancelable: true }))
    do { await frame(); if (canvas().dataset.ready !== 'true') empty++ } while ((place() === before || canvas().dataset.ready !== 'true') && performance.now() - moment < 3000)
    durations.push(performance.now() - moment)
    if (durations.at(-1)! > 1000) stuck.push(`${durations.length}:${shortcut}:${before}>${place()}:${canvas().dataset.ready}`)
    await new Promise((r) => setTimeout(r, wait as number))
  }
  const l = durations.sort((a, b) => a - b)
  return `median ${l[l.length >> 1].toFixed(1)} ms, %95 ${l[Math.floor(l.length * 0.95)].toFixed(1)} ms, max ${l.at(-1)!.toFixed(1)} ms, empty frames ${empty}${stuck.length ? `, stuck ${stuck.join(' | ')}` : ''}`
}, [shortcuts, pause] as const)

for (const [name, size, row] of [['1 MP', [832, 1216], 20], ['4 MP', [1664, 2432], 7]] as const) {
  test(`measure ${name}`, async ({ environment: { page: s, app, comfy } }) => {
    await comfy.command('steps', 1, 0.001)
    await comfy.command('noise')
    await app.evaluate(({ app }) => { app.on('render-process-gone', (_e, _w, d) => console.log('WINDOW CRASHED', JSON.stringify(d))) })
    app.on('console', (m) => { if (m.text().includes('CRASHED')) console.log(m.text()) })
    await goTo(s, 'Lab')
    await s.locator('.sidebar-list').getByRole('button', { name: 'lantern girl A' }).click()
    await s.getByRole('button', { name: 'frame 01.png' }).waitFor()
    await s.evaluate(async ([size, row]) => {
      const training = ((await (await fetch('/m/epoch')).json()) as { trainings: { id: string; name: string }[] }).trainings.find((e) => e.name === 'lantern girl A')!
      const y = await fetch(`/m/epoch/${training.id}`, { method: 'PATCH', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ size, fidelity: false, overfit: false, test_prompts: [], prompts: Array.from({ length: row }, (_, i) => ({ prompt: `scene ${i}` })) }) })
      if (!y.ok) throw new Error(await y.text())
    }, [size, row] as const)
    await expect(s.locator('.setup-summary strong')).toHaveText(`${row * 4} images`)
    await s.getByRole('button', { name: 'Start test' }).click()
    await s.getByRole('button', { name: 'Review images', exact: true }).waitFor({ timeout: 200_000 })
    await step(s, 'Decide')
    await resize(s, 1920, 1080)
    const open = await s.evaluate(async () => {
      const moment = performance.now()
      ;[...document.querySelectorAll<HTMLElement>('nav[aria-label="Steps of the test"] button')].find((b) => b.textContent === 'Review')!.click()
      while (!document.querySelector('.cell')) await new Promise(requestAnimationFrame)
      const grid = performance.now() - moment
      while (![...document.querySelectorAll<HTMLImageElement>('.cell img')].every((i) => i.complete && i.naturalWidth)) await new Promise(requestAnimationFrame)
      return `grid ${grid.toFixed(0)} ms, visible thumbnails ${(performance.now() - moment).toFixed(0)} ms, cells ${document.querySelectorAll('.cell').length}`
    })
    console.log(name, 'open:', open)
    for (const kind of ['first', 'second']) {
      const scrollTo = await s.evaluate(async () => {
        const g = document.querySelector('.grid-body')!
        g.scrollTop = 0
        const l: number[] = []
        let last = await new Promise<number>(requestAnimationFrame)
        while (g.scrollTop + g.clientHeight < g.scrollHeight - 2) { g.scrollTop += 60; const t = await new Promise<number>(requestAnimationFrame); l.push(t - last); last = t }
        l.sort((a, b) => a - b)
        return `${l.length} frames, median ${l[l.length >> 1].toFixed(1)} ms, longest ${l.at(-1)!.toFixed(1)} ms, over 34 ms ${l.filter((x) => x > 34).length}`
      })
      console.log(name, `scroll (${kind}):`, scrollTo)
    }
    await s.evaluate(() => { document.querySelector('.grid-body')!.scrollTop = 0 })
    await s.getByRole('button', { name: /^Epoch 8, Own 1,/ }).click()
    await s.locator('.pane > canvas[data-ready=true]').waitFor()
    await s.waitForTimeout(800)
    const side = ['ArrowRight', 'ArrowRight', 'ArrowRight', 'ArrowLeft', 'ArrowLeft', 'ArrowLeft']
    console.log(name, 'epoch change, first:', await browse(s, side, 350))
    console.log(name, 'epoch change, in memory:', await browse(s, [...side, ...side], 150))
    await s.keyboard.press('z')
    console.log(name, 'change at 1:1:', await browse(s, [...side, ...side], 40))
    await s.keyboard.press('0')
    const all = Array.from({ length: row }, (_, i) => [...(i % 2 ? side.slice(3) : side.slice(0, 3)), ...(i < row - 1 ? ['ArrowDown'] : [])]).flat()
    console.log(name, `whole grid (${all.length + 1} images):`, await browse(s, all, 250))
    const reversed = all.toReversed().map((t) => ({ ArrowDown: 'ArrowUp', ArrowLeft: 'ArrowRight', ArrowRight: 'ArrowLeft' })[t]!)
    const ROUNDS = Number(process.env.MEASURE)          // MEASURE=10: endurance run
    for (let i = 1; i < ROUNDS; i++) console.log(name, `round ${i}:`, await browse(s, i % 2 ? reversed : all, 30))
    const measure = () => app.evaluate(({ app }) => app.getAppMetrics().map((m) => `${m.type} ${Math.round(m.memory.workingSetSize / 1024)}/${Math.round(m.memory.privateBytes! / 1024)}`).join(', '))
    console.log(name, 'memory (working/private MB):', await measure())
    await s.keyboard.press('Escape')
    await s.waitForTimeout(4000)
    console.log(name, 'after leaving focus:', await measure())
  })
}
