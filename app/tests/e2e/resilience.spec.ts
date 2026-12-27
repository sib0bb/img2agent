// Typed text is not lost, undo takes back the right action, a broken record is restored and focus returns to its place.
import { readdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { expect, goTo, scenePrompt, test, generateButton, type Environment } from './environment'

const base = (s: Page) => s.getByRole('textbox', { name: 'Base prompt' })
const message = (s: Page) => s.locator('.message')
const openCharacter = async (s: Page, name: string) => { await goTo(s, 'Characters'); await s.getByRole('option', { name: new RegExp(name) }).first().click() }
const deep = async (s: Page) => s.evaluate(async () => { const k = await (await fetch('/m/characters/Dana')).json(); return { id: k.id as string, variant: k.variants[0].id as string, base: k.variants[0].base_prompt as string } })
const putDraft = (s: Page, key: string, t: { text: string; base: string }) => s.evaluate(([a, d]) => { localStorage.setItem(`draft:${a}`, d); window.shell.save() }, [key, JSON.stringify(t)])

test('text in a field is saved to the engine on quit', async ({ environment }) => {
  const { page: s } = environment
  await openCharacter(s, 'Dana')
  await base(s).fill('dana_xy, typed right before quitting')
  await s.getByRole('button', { name: 'Names and note' }).click()
  await s.getByRole('textbox', { name: 'Series' }).fill('New Series')          // a field that is saved only when it loses focus
  await environment.reopen()
  await environment.page.locator('[data-comfy=open]').waitFor()
  expect((await deep(environment.page)).base).toBe('dana_xy, typed right before quitting')
  expect(await environment.page.evaluate(async () => (await (await fetch('/m/characters/Dana')).json()).series)).toBe('New Series')
  expect(await environment.page.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith('draft:')))).toEqual([])
})

test('a draft from the last session is sent by itself; if the record changed, the app asks', async ({ environment }) => {
  let s = environment.page
  const k = await deep(s)
  await putDraft(s, `base:${k.variant}`, { text: 'typed before the crash', base: k.base })
  await environment.reopen()
  s = environment.page
  await expect.poll(async () => (await deep(s)).base, { timeout: 15_000 }).toBe('typed before the crash')       // without opening the character
  await expect.poll(() => s.evaluate((a) => localStorage.getItem(a), `draft:base:${k.variant}`)).toBeNull()
  await putDraft(s, `base:${k.variant}`, { text: 'old text', base: 'another state' })
  await environment.reopen()
  s = environment.page
  await expect(message(s)).toContainText('you have unsaved text', { timeout: 15_000 })
  expect((await deep(s)).base).toBe('typed before the crash')
  await message(s).getByRole('button', { name: 'Show' }).click()
  await expect(base(s)).toHaveValue('old text')
  await expect(s.locator('.record-status')).toContainText('was not saved')
  await s.getByRole('button', { name: 'Save my text' }).click()
  await expect(s.locator('.record-status')).toHaveCount(0)
  await expect.poll(async () => (await deep(s)).base).toBe('old text')
})

test('"Undo" in a message takes back its own action, not the last one', async ({ environment: { page: s } }) => {
  await openCharacter(s, 'Captain')
  await s.keyboard.press('Delete')
  await expect(message(s)).toContainText('Captain Reed deleted')
  await s.evaluate(async () => {
    const k = await (await fetch('/m/characters/Dana')).json()
    await fetch(`/m/variants/${k.variants[0].id}`, { method: 'PATCH', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ base_prompt: 'typed after the delete' }) })
  })
  await message(s).getByRole('button', { name: 'Undo' }).click()
  await expect(s.getByRole('option', { name: /Captain/ })).toBeVisible()
  expect((await deep(s)).base).toBe('typed after the delete')
})

test('typing works right after choosing a character; focus does not go to the sidebar when a layer closes', async ({ environment: { page: s } }) => {
  const focus = () => s.evaluate(() => ({ prompt: document.activeElement?.hasAttribute('data-prompt'), sidebar: !!document.activeElement?.closest('.sidebar') }))
  await goTo(s, 'Characters')
  await s.keyboard.press('Control+p')
  await s.getByPlaceholder('Character or series').fill('dana')
  await s.keyboard.press('Enter')
  await expect.poll(focus).toEqual({ prompt: true, sidebar: false })
  await s.keyboard.type('sea, ')
  await expect(scenePrompt(s)).toHaveValue('sea, ')
  await goTo(s, 'Lab')
  await s.keyboard.press('Control+k')
  await s.keyboard.type('captain')
  await s.keyboard.press('Enter')
  await expect.poll(focus).toEqual({ prompt: true, sidebar: false })
  await goTo(s, 'Settings')
  await s.keyboard.press('Control+k')
  await s.keyboard.press('Escape')
  await expect(s.getByRole('dialog', { name: 'Command palette' })).toHaveCount(0)
  expect((await focus()).sidebar).toBe(false)
})

test('an unreadable character shows as broken and returns from its history with one click', async ({ environment }) => {
  const k = await deep(environment.page)
  await environment.app.close()
  await writeFile(path.join(environment.root, 'data', 'characters', `${k.id}.json`), '{"id": "bro')
  await environment.reopen()
  const s = environment.page
  await goTo(s, 'Characters')
  await expect(s.locator('.broken-records')).toContainText('Dana')
  await expect(s.getByRole('option', { name: /Dana/ })).toHaveCount(0)
  await s.getByRole('button', { name: 'Restore', exact: true }).click()
  await expect(s.getByRole('option', { name: /Dana/ })).toBeVisible()
  await expect(s.locator('.broken-records')).toHaveCount(0)
  expect((await deep(s)).base).toBe(k.base)
})

test('Ctrl+V: takes the prompt of a pasted image or upscales it', async ({ environment: { page: s, comfy } }) => {
  await scenePrompt(s).fill('train window, tea')
  await generateButton(s).click()
  await expect(s.locator('.small:not(.pending)')).toHaveCount(1)
  const [name] = await readdir(comfy.info.output)
  const data = (await readFile(path.join(comfy.info.output, name))).toString('base64')
  await scenePrompt(s).fill('')
  const paste = () => s.evaluate((v) => {
    const dt = new DataTransfer()
    dt.items.add(new File([Uint8Array.from(atob(v), (c) => c.charCodeAt(0))], 'image.png', { type: 'image/png' }))
    document.activeElement!.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }))
  }, data)
  await paste()
  await s.getByRole('menuitem', { name: 'Use its prompt' }).click()
  await expect(scenePrompt(s)).toHaveValue('train window, tea')
  await paste()
  await s.getByRole('menuitem', { name: 'Upscale' }).click()
  await expect(s.getByRole('dialog', { name: 'Upscale' })).toBeVisible()
})

test('Anima/SDXL filter, shortcut to the LoRAs to try, setting sweep with several characters', async ({ environment: { page: s } }) => {
  await goTo(s, 'Characters')
  await s.getByRole('button', { name: 'Anima and SDXL' }).click()
  await s.getByRole('menuitem', { name: 'SDXL', exact: true }).click()
  await expect(s.locator('.kl-row')).toHaveCount(1)
  await expect(s.locator('.kl-row')).toContainText('Alice')
  await s.evaluate(() => fetch('/m/settings', { method: 'PATCH', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ trial_folder: 'New' }) }))
  await goTo(s, 'Lab')
  const mode = (name: string) => s.getByRole('radiogroup', { name: 'Type of comparison' }).getByRole('radio', { name: name }).click()
  await mode('Characters')
  await s.getByRole('button', { name: 'LoRA file' }).click()
  await expect(s.locator('.ls')).toHaveCount(1)
  await expect(s.locator('.ls')).toContainText('daisy')
  await s.getByRole('button', { name: 'To try' }).click()
  await s.getByRole('menuitem', { name: 'All folders' }).click()
  await expect.poll(() => s.locator('.ls').count()).toBeGreaterThan(1)
  await s.keyboard.press('Escape')
  await mode('Setting sweep')
  await s.getByRole('button', { name: 'Choose a character' }).click()
  await s.getByPlaceholder('Character or series').fill('Dana')
  await s.keyboard.press('Enter')
  await expect(s.locator('.column-head b')).toHaveCount(4)
  await s.getByRole('button', { name: 'Add character' }).click()
  await s.getByRole('dialog', { name: 'Choose a character' }).getByRole('button', { name: 'Captain Reed', exact: true }).first().click()
  await s.getByRole('button', { name: 'Done' }).click()
  await expect(s.locator('.column-head b')).toHaveCount(8)
  await expect(s.locator('.column-head small').nth(4)).toContainText('Captain')
  await s.getByRole('button', { name: /Remove Captain Reed/ }).click()
  await expect(s.locator('.column-head b')).toHaveCount(4)
})

test.describe('epoch test', () => {
  test.use({ training: true })
  const step = (s: Page, name: string) => s.getByRole('navigation', { name: 'Steps of the test' }).getByRole('button', { name: name })
  const winner = (s: Page, epoch: number) => s.getByRole('button', { name: `Epoch ${epoch}: choose as winner` }).click()
  const newFolder = async (s: Page) => {
    await s.getByRole('combobox', { name: 'LoRA folder' }).selectOption({ label: 'New folder…' })
    await s.getByRole('textbox', { name: 'New folder name' }).fill('Harbor')
  }
  const project = (s: Page) => s.evaluate(async () => (await (await fetch('/m/epoch/lantern-girl-a')).json()) as { release: string; winner: string })

  async function generated({ page: s }: Environment): Promise<void> {
    await goTo(s, 'Lab')
    await s.locator('.sidebar-list').getByRole('button', { name: 'lantern girl A' }).click()
    await expect(s.getByText('No images selected, so fidelity will not be tested')).toBeVisible()
    await s.getByRole('button', { name: 'Full body' }).click()
    await s.getByRole('button', { name: 'Scene', exact: true }).click()
    await s.getByRole('button', { name: 'Start test' }).click()
    await expect(s.getByRole('button', { name: 'Review images', exact: true })).toBeVisible({ timeout: 30_000 })
  }

  test('frame suggestion, generating the missing cells, the real reason after a strength change, release without a question when the test is clean', async ({ environment }) => {
    const { page: s } = environment
    await generated(environment)
    await step(s, 'Decide').click()
    await expect(s.locator('.decision .cleanup')).toHaveText('Same seed, same settings, LoRA loaded')
    await winner(s, 10)
    await newFolder(s)
    await s.getByRole('button', { name: 'Prepare release' }).click()
    await expect(s.getByText(/^Ready: .+ in the LoRA folder/)).toBeVisible()          // one click
    await step(s, 'Setup').click()
    await s.getByRole('button', { name: 'Select random images for Fidelity' }).click()
    await expect(s.locator('.frames [aria-pressed=true]')).toHaveCount(6)
    await step(s, 'Review').click()
    await expect(s.getByText('24 images missing')).toBeVisible()
    await s.locator('.lab-bar .link-button', { hasText: 'Generate' }).click()
    await expect(s.getByText('24 images missing')).toHaveCount(0, { timeout: 40_000 })
    await step(s, 'Setup').click()
    await s.getByRole('textbox', { name: 'Add a strength' }).fill('0.8')
    await s.keyboard.press('Enter')
    await s.getByRole('button', { name: 'Remove 1', exact: true }).click()
    await step(s, 'Decide').click()
    await expect(s.getByText('was chosen at strength 1')).toBeVisible()
    await s.getByRole('button', { name: 'Add strength 1' }).click()
    await expect(s.getByRole('heading', { name: 'Prepare release' })).toBeVisible()
  })

  test('after a setup change the release asks and says why; it is blocked if the LoRA did not load', async ({ environment }) => {
    const { page: s, comfy } = environment
    await generated(environment)
    await step(s, 'Setup').click()
    await base(s).fill('score_7, lantern_xy, quite different')
    await expect(s.locator('.setup-summary p')).toContainText('8 to generate')
    await step(s, 'Decide').click()
    await expect(s.locator('.decision .cleanup')).toContainText('different settings')
    await winner(s, 10)
    await expect(s.locator('.release .warning-text')).toContainText('made with different settings')
    await newFolder(s)
    await s.getByRole('button', { name: 'Prepare release' }).click()
    const question = s.getByRole('dialog')
    await expect(question).toContainText('made with different settings')
    await question.getByRole('button', { name: 'Cancel' }).click()
    expect((await project(s)).release).toBe('')
    await s.getByRole('button', { name: 'Prepare release' }).click()
    await question.getByRole('button', { name: 'Prepare anyway' }).click()
    await expect(s.getByText(/^Ready: .+ in the LoRA folder/)).toBeVisible()
    await comfy.command('warning', 'LoRA Test\\lantern_girl_A-000010.safetensors', 3)
    await comfy.command('lora-change', 'LoRA Test\\lantern_girl_A-000010.safetensors')
    await s.locator('.decision .cleanup').getByRole('button', { name: 'Generate again' }).click()
    await expect(s.getByText('LoRA not loaded in 2 cells')).toBeVisible({ timeout: 40_000 })          // starting the generation switches to the Generate step
    await step(s, 'Decide').click()
    await expect(s.locator('.release [role=alert]')).toContainText('did not load in any image', { timeout: 40_000 })
    await expect(s.locator('.release').getByRole('button', { name: 'Prepare release' })).toHaveCount(0)
    await expect(s.locator('.release').getByRole('button', { name: 'Generate again' })).toBeVisible()
  })
})
