import { readdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import type { Locator, Page } from '@playwright/test'
import { expect, goTo, test, type Environment } from './environment'

test.use({ training: true })

const step = (s: Page, name: string) => s.getByRole('navigation', { name: 'Steps of the test' }).getByRole('button', { name: name })
const fullCell = (s: Page) => s.locator('.cell:not(.none, .running)')
const focus = (s: Page) => s.getByRole('dialog', { name: 'Viewer' })
const blind = (s: Page) => s.getByRole('dialog', { name: 'Blind comparison' })
const drawn = (d: Locator, count: number) => expect(d.locator('.pane > canvas[data-ready=true]')).toHaveCount(count)

/** Blind comparison addresses the window asked for. Requests of a custom scheme do not appear in performance entries. */
const watch = (s: Page) => s.evaluate(() => {
  const w = window as unknown as { __request: string[] }
  const original = window.fetch
  w.__request = []
  window.fetch = (a, ...extra) => { w.__request.push(String(a instanceof Request ? a.url : a)); return original(a, ...extra) }
})
const blindRequests = (s: Page) => s.evaluate(() => (window as unknown as { __request: string[] }).__request.filter((a) => a.includes('/m/blind/')))

/** 4 epochs × (1 frame + Portrait + Overfit) */
async function setup({ page: s }: Environment): Promise<void> {
  await goTo(s, 'Lab')
  await s.locator('.sidebar-list').getByRole('button', { name: 'lantern girl A' }).click()
  await s.getByRole('button', { name: 'frame 01.png' }).click()
  await s.getByRole('button', { name: 'Full body' }).click()
  await s.getByRole('button', { name: 'Scene', exact: true }).click()
  await expect(s.locator('.setup-summary strong')).toHaveText('12 images')
}
async function finish(s: Page, left = 0): Promise<void> {
  await expect(s.getByRole('button', { name: 'Review images', exact: true })).toBeVisible({ timeout: 30_000 })
  await expect(s.locator('.cell.none')).toHaveCount(left)
}

test('end to end: generation, focus, blind comparison, final round, winner, release, character', async ({ environment, consoleLog }) => {
  const { page: s, root, comfy } = environment
  await setup(environment)
  await s.getByRole('button', { name: 'Start test' }).click()
  await expect(s.getByText(/images? left/)).toBeVisible()
  await expect(s.locator('.cell.running')).toHaveCount(1)
  await finish(s)
  await s.getByRole('button', { name: 'Review images', exact: true }).click()
  await expect(s.locator('.cleanup')).toHaveText('Same seed, same settings, LoRA loaded')
  await expect(s.locator('.column-head b')).toHaveText(['Original', 'Epoch 8', 'Epoch 10', 'Epoch 12', 'Epoch 14'])

  // Review with the keyboard only
  await s.keyboard.press('F11')
  await expect(focus(s).locator('.cell.selected')).toHaveCount(1)
  await s.keyboard.press('Enter')
  await drawn(focus(s), 1)
  await s.keyboard.press('x')
  await expect(focus(s).locator('.focus-mark')).toHaveText('Eliminated')
  await s.keyboard.press('ArrowRight')
  await s.keyboard.press('n')
  await s.getByRole('textbox', { name: 'Note', exact: true }).fill('eyes are clean')
  await s.keyboard.press('Enter')
  await s.keyboard.press('f')
  await s.keyboard.press('ArrowLeft')
  await expect(focus(s).locator('.g-left > b')).toHaveText('Epoch 10')          // the eliminated one is skipped
  await s.keyboard.press('o')
  await expect(focus(s).locator('.pane-label')).toHaveText(['Original', 'Epoch 10'])
  await s.keyboard.press('ArrowDown')
  await drawn(focus(s), 1)
  await s.keyboard.press('o')
  await expect(focus(s).locator('.g-text')).toHaveText('This row has no original image')
  await s.keyboard.press('s')
  await s.keyboard.press('ArrowRight')
  await drawn(focus(s), 2)
  await s.keyboard.press('1')
  await s.keyboard.press('z')
  await expect(focus(s).getByText('Original file, 1:1')).toBeVisible()
  await s.keyboard.down(' ')
  await expect(focus(s).locator('.pane-label')).toHaveText('Epoch 10')
  await s.keyboard.up(' ')
  await expect(focus(s).locator('.pane-label')).toHaveCount(0)
  await s.keyboard.press('f')
  await s.keyboard.press('Escape')
  await expect(focus(s)).toHaveCount(0)

  // Blind comparison: leave halfway, continue
  await watch(s)
  await s.getByRole('button', { name: 'Blind comparison' }).click()
  await drawn(blind(s), 4)
  const html = await blind(s).evaluate((e) => e.outerHTML)
  expect(html).not.toMatch(/epoch|safetensors|lantern|_0000|Finalist|Eliminated/i)
  const requests = await blindRequests(s)
  expect(requests.length).toBeGreaterThanOrEqual(3)
  expect(requests.filter((i) => !/\/m\/blind\/[\w-]+(\/\d+\/\d+|\/select)?$/.test(i))).toEqual([])
  await s.keyboard.press('1')
  await expect(blind(s).locator('.blind-counter')).toHaveText('2/3')
  await s.keyboard.press('Escape')
  await s.getByRole('button', { name: 'Blind comparison (1/3)' }).click()
  await expect(blind(s).locator('.blind-counter')).toHaveText('2/3')
  await s.keyboard.press('2')
  await s.keyboard.press('Backspace')
  await expect(blind(s).locator('.blind-select.selected')).toHaveText('2')
  await s.keyboard.press('3')
  await s.keyboard.press('e')
  await expect(blind(s).getByText('Result')).toBeVisible()
  await expect(blind(s).locator('.scores > div:first-child')).toContainText('FidelityFlexibilityOverfit')
  await s.keyboard.press('Enter')

  await expect(s.locator('.decision-row')).toHaveCount(4)
  await expect(s.locator('.decision-row').last()).toContainText('Epoch 8')
  await expect(s.getByRole('textbox', { name: 'Note for Epoch 10' })).toHaveValue('eyes are clean')
  await s.getByRole('button', { name: 'Start final round' }).click()
  await finish(s)
  expect((await comfy.command('status')).sent).toBe(12 + 2 * 3 * 2)          // only the two new seeds of the finalists
  await step(s, 'Decide').click()
  await s.getByRole('button', { name: 'Leave the final round' }).click()
  await s.getByRole('button', { name: 'Epoch 10: choose as winner' }).click()
  await expect(s.getByRole('textbox', { name: 'File name' })).toHaveValue('lantern_girl_a_anima_v1')
  await s.getByRole('textbox', { name: 'Recommended strength' }).fill('0.9')
  await s.keyboard.press('Enter')
  await expect(s.getByRole('button', { name: 'Prepare release' })).toBeDisabled()          // needs a folder first
  await s.getByRole('combobox', { name: 'LoRA folder' }).selectOption({ label: 'New folder…' })
  await s.getByRole('textbox', { name: 'New folder name' }).fill('Harbor')
  await s.getByRole('button', { name: 'Prepare release' }).click()
  await expect(s.getByText('Ready: Harbor\\lantern_girl_a_anima_v1.safetensors in the LoRA folder')).toBeVisible()
  const folder = path.join(root, 'Releases', 'lantern_girl_a_anima_v1')
  expect((await readdir(folder)).sort()).toEqual(['info.json', 'lantern_girl_a_anima_v1.safetensors'])
  const original = await readFile(path.join(comfy.info.lora, 'LoRA Test', 'lantern_girl_A-000010.safetensors'))
  expect((await readFile(path.join(folder, 'lantern_girl_a_anima_v1.safetensors'))).equals(original)).toBe(true)
  expect(JSON.parse(await readFile(path.join(folder, 'info.json'), 'utf8'))).toMatchObject({ suggested_strength: 0.9, trigger: 'lantern_xy', winner: { epoch: 10, note: 'eyes are clean' } })
  expect((await readFile(path.join(comfy.info.lora, 'Harbor', 'lantern_girl_a_anima_v1.safetensors'))).equals(original)).toBe(true)
  await s.getByRole('textbox', { name: 'Name of the character to add' }).fill('Lamp Maker')
  await s.getByRole('button', { name: 'Add as a character' }).click()
  await s.getByRole('button', { name: /^Open Lamp Maker/ }).click()
  await expect(s.getByRole('textbox', { name: 'Character name' })).toHaveValue('Lamp Maker')
  await expect(s.getByText('lantern_girl_a_anima_v1').first()).toBeVisible()          // the named copy, not the training file
  expect(consoleLog).toEqual([])
})

test('a taken release name is not overwritten silently; a free one is suggested', async ({ environment }) => {
  const { page: s, root } = environment
  await setup(environment)
  await s.getByRole('button', { name: 'Start test' }).click()
  await finish(s)
  await step(s, 'Decide').click()
  await s.getByRole('button', { name: 'Epoch 8: choose as winner' }).click()
  await expect(s.getByRole('button', { name: 'Prepare release' })).toBeDisabled()          // needs a folder first
  await s.getByRole('combobox', { name: 'LoRA folder' }).selectOption({ label: 'New folder…' })
  await s.getByRole('textbox', { name: 'New folder name' }).fill('Harbor')
  await s.getByRole('button', { name: 'Prepare release' }).click()
  await expect(s.getByText(/^Ready: .+ in the LoRA folder/)).toBeVisible()
  await s.getByRole('button', { name: 'Epoch 14: choose as winner' }).click()
  await expect(s.locator('.release h3')).toContainText('Epoch 14')
  await s.getByRole('combobox', { name: 'LoRA folder' }).selectOption({ label: 'New folder…' })
  await s.getByRole('textbox', { name: 'New folder name' }).fill('Harbor')
  await s.getByRole('button', { name: 'Prepare release' }).click()
  await s.getByRole('alert').getByRole('button', { name: /Use the name/ }).click()
  await expect(s.getByRole('textbox', { name: 'File name' })).toHaveValue('lantern_girl_a_anima_v1 2')
  expect((await readdir(path.join(root, 'Releases'))).sort()).toEqual(['lantern_girl_a_anima_v1', 'lantern_girl_a_anima_v1 2'])
})

test('continues after closing halfway; a new epoch joins; the folder is renamed; a file changes', async ({ environment }) => {
  const { comfy, root } = environment
  let s = environment.page
  await setup(environment)
  await comfy.command('steps', 6, 0.12)
  await s.getByRole('button', { name: 'Start test' }).click()
  await expect(fullCell(s).nth(1)).toBeVisible({ timeout: 20_000 })
  await environment.reopen()
  await comfy.command('steps', 2, 0.01)
  s = environment.page
  await s.getByRole('button', { name: /^Continue/ }).first().click()
  await finish(s)

  // New epoch: one click, only its cells
  const before = (await comfy.command('status')).sent as number
  await comfy.command('epoch', 'lantern_girl_A', 16)
  await step(s, 'Setup').click()
  await s.evaluate(() => { Date.now = ((d) => () => d() + 60_000)(Date.now); dispatchEvent(new Event('focus')) })
  await s.getByRole('button', { name: 'Add and start' }).click()
  await finish(s)
  await expect.poll(async () => (await comfy.command('status')).sent, { timeout: 15_000 }).toBe(before + 3)
  await finish(s)

  // After the folder is renamed, images and marks are still there
  await s.getByRole('button', { name: 'Review images', exact: true }).click()
  await s.getByRole('button', { name: 'Epoch 16: finalist' }).click()
  await expect(s.locator('.column-head.finalist')).toHaveCount(1)
  await environment.app.close()
  await comfy.command('folder', 'LoRA Test', 'New Name')
  const setting = path.join(root, 'data', 'settings.json')
  await writeFile(setting, (await readFile(setting, 'utf8')).replace('"LoRA Test"', '"New Name"'))
  await environment.reopen()
  s = environment.page
  await expect(s.locator('.cleanup')).toHaveText('Same seed, same settings, LoRA loaded')
  await expect(s.locator('.column-head.finalist b')).toHaveText('Epoch 16')
  await expect(s.locator('.cell.none')).toHaveCount(0)

  // Another file with the same name: that column is out of date and only it is generated again
  await comfy.command('lora-change', 'New Name\\lantern_girl_A-000008.safetensors')
  await step(s, 'Generate').click()
  await step(s, 'Review').click()
  await expect(s.locator('.cleanup.warning')).toContainText('3 cells have different settings')
  await s.locator('.cleanup-open').click()
  await expect(s.getByRole('dialog', { name: 'Cells to check' })).toContainText('The LoRA file changed')
  await s.getByRole('button', { name: 'Generate all again' }).click()
  await expect(s.locator('.cleanup')).toHaveText('Same seed, same settings, LoRA loaded', { timeout: 20_000 })
})

test('a LoRA that did not load is stated plainly; the lock holds the agent job, which then starts by itself', async ({ environment }) => {
  const { page: s, comfy, llm } = environment
  await comfy.command('warning', 'LoRA Test\\lantern_girl_A-000010.safetensors', 4)
  await setup(environment)
  await s.getByRole('switch', { name: 'Hold other jobs until the test finishes' }).click()
  await comfy.command('hold')
  await s.getByRole('button', { name: 'Start test' }).click()
  await expect(s.locator('.cell.running')).toHaveCount(1)
  const job = await llm('POST', '/generate', { characters: ['Alice'], prompt: 'park' }) as { job: { id: string; held: boolean } }
  expect(job.job.held).toBe(true)
  await expect(s.getByText('1 job is waiting (Claude) and starts after the test')).toBeVisible()
  expect(JSON.stringify(await llm('GET', '/queue'))).not.toContain('lantern_xy')
  await comfy.command('drop')
  await expect(s.getByRole('button', { name: 'Queue is empty' })).toBeVisible({ timeout: 30_000 })
  expect((await llm('GET', `/jobs/${job.job.id}`) as { status: string }).status).toBe('finished')
  await step(s, 'Review').click()
  await expect(s.locator('.cleanup.warning')).toContainText('LoRA not loaded in 3 cells')
  await expect(s.locator('.cell-warning')).toHaveCount(3)
})

test('A/B training, reference, two strengths and the previous test', async ({ environment }) => {
  const { page: s } = environment
  await setup(environment)
  await s.getByRole('button', { name: 'Add training' }).click()
  await s.getByRole('menuitem', { name: /lantern girl B/ }).click()
  await s.getByRole('textbox', { name: 'Add a strength' }).fill('0.8')
  await s.keyboard.press('Enter')
  await s.getByRole('button', { name: 'Add reference' }).click()
  await s.getByRole('menuitem', { name: 'Choose a character' }).click()
  await s.getByRole('textbox', { name: 'Character or series' }).or(s.getByPlaceholder('Character or series')).fill('Dana')
  await s.keyboard.press('Enter')
  await expect(s.locator('.setup-summary strong')).toHaveText(`${(4 * 2 + 2 * 2 + 1) * 3} images`)
  await s.getByRole('button', { name: 'Start test' }).click()
  await finish(s)
  await s.getByRole('button', { name: 'Review images', exact: true }).click()
  await expect(s.locator('.column-head b').nth(1)).toHaveText('A Epoch 8')
  await expect(s.locator('.column-head').last()).toContainText('DanaReference')
  await expect(s.locator('.cleanup')).toHaveText('Same seed, same settings, LoRA loaded')
  await s.locator('.sidebar-list').getByRole('button', { name: 'lantern girl B' }).click()
  await expect(s.locator('.epoch-name')).toHaveText('lantern girl B')
  await s.locator('.sidebar-list').getByRole('button', { name: 'lantern girl A' }).click()
  await expect(step(s, 'Review')).toHaveAttribute('aria-current', 'step')
})

test('a blind session survives a restart: the order stays and no name leaks', async ({ environment }) => {
  let s = environment.page
  await setup(environment)
  await s.getByRole('button', { name: 'Start test' }).click()
  await finish(s)
  await s.getByRole('button', { name: 'Review images', exact: true }).click()
  await s.getByRole('button', { name: 'Epoch 14: eliminate' }).click()
  await watch(s)
  await s.getByRole('button', { name: 'Blind comparison' }).click()
  await drawn(blind(s), 4)          // the original + three epochs that are not eliminated
  // Everything visible, the hover hints and the replies the window gets
  const HIDDEN = /epoch|safetensors|lantern|_0000|0000\d\d/i
  const leakedKey = async () => s.evaluate(async (addresses) => {
    const d = document.querySelector('[aria-label="Blind comparison"]')!
    const session = addresses.map((a) => /blind\/([\w-]+)/.exec(a)![1])[0]
    const reply = await fetch(`/m/blind/${session}`)
    const data = await reply.json() as { rows: { no: number; prompt: string; dataset: string; frame: string }[]; project: string; result: unknown }
    const image = await fetch(`/m/blind/${session}/0/0`)
    const hashes: string[] = []
    for (let i = 0; i < 3; i++) {
      const digest = await crypto.subtle.digest('SHA-256', await (await fetch(`/m/blind/${session}/1/${i}`)).arrayBuffer())
      hashes.push([...new Uint8Array(digest)].slice(0, 6).join('.'))
    }
    return {
      visible: d.outerHTML, title: document.title, addresses, headers: JSON.stringify([...image.headers]), hashes, result: data.result,
      // The dataset and the prompt may hold the trigger; that does not reveal the epoch.
      data: JSON.stringify(data.rows.map(({ prompt: _p, dataset: _d, ...r }) => r)),
    }
  }, await blindRequests(s))
  const before = await leakedKey()
  for (const [name, text] of Object.entries({ visible: before.visible, title: before.title, addresses: before.addresses.join(' '), headers: before.headers, data: before.data })) expect(text, name).not.toMatch(HIDDEN)
  expect(before.result).toBeNull()
  expect(new Set(before.hashes).size).toBe(3)
  await s.keyboard.press('2')
  await expect(blind(s).locator('.blind-counter')).toHaveText('2/3')
  await expect(s.locator('.epoch-right')).toContainText('(1/3)')          // the choice is in the engine

  await environment.reopen()
  s = environment.page
  await watch(s)
  await s.getByRole('button', { name: 'Blind comparison (1/3)' }).click()
  await expect(blind(s).locator('.blind-counter')).toHaveText('2/3')
  await drawn(blind(s), 3)          // a row without a dataset frame
  expect((await leakedKey()).hashes).toEqual(before.hashes)
  await s.keyboard.press('Backspace')
  await expect(blind(s).locator('.blind-select.selected')).toHaveText('2')
  for (const t of ['2', '1', '1']) await s.keyboard.press(t)
  await expect(blind(s).getByText('Result')).toBeVisible()
  await expect(blind(s).locator('.scores b')).toHaveCount(3)
  await expect(blind(s).getByText('Epoch 14')).toHaveCount(0)
})

test('keyboard only: grid, focus, mark, note, exit', async ({ environment }) => {
  const { page: s } = environment
  await setup(environment)
  await s.getByRole('button', { name: 'Start test' }).click()
  await finish(s)
  await s.getByRole('button', { name: 'Review images', exact: true }).focus()
  await s.keyboard.press('Enter')
  await s.locator('.cell').first().focus()
  await s.keyboard.press('Tab')          // from the original to the first epoch
  await s.keyboard.press('Enter')
  await expect(focus(s)).toHaveAttribute('data-view', 'single')
  await drawn(focus(s), 1)
  await expect(focus(s).locator('.g-left > b')).toHaveText('Epoch 8')
  await s.keyboard.press('End')          // an unassigned key does nothing
  for (const t of ['ArrowRight', 'ArrowRight', 'ArrowRight', 'ArrowRight']) await s.keyboard.press(t)
  await expect(focus(s).locator('.g-left > b')).toHaveText('Epoch 14')          // stops at the end, does not wrap
  await s.keyboard.press('n')
  await s.keyboard.type('f x z')          // shortcuts are off while typing
  await s.keyboard.press('Escape')
  await expect(focus(s).locator('.focus-note-text')).toHaveText('f x z')
  await expect(focus(s).locator('.focus-mark')).toHaveCount(0)
  await s.keyboard.press('f')
  await s.keyboard.press('t')
  await expect(focus(s).locator('.cell.selected')).toHaveCount(1)
  // Once the mouse rests only the image is visible
  await s.keyboard.press('1')
  await expect(focus(s)).toHaveClass(/silent/)
  await expect.poll(() => focus(s).evaluate((d) => [...d.querySelectorAll<HTMLElement>(':scope > *:not(.g-panes), .pane-label')].filter((e) => getComputedStyle(e).opacity !== '0').map((e) => e.className))).toEqual([])
  await s.keyboard.press('Escape')
  await expect(s.locator('.column-head.finalist b')).toHaveText('Epoch 14')
})
