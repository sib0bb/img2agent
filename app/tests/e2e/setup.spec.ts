// First run on an unknown computer: an empty data folder, no typed address. ComfyUI is looked for only on the ports given here.
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import type { ElectronApplication, Page } from '@playwright/test'
import { expect, FakeComfy, finishJob, generateButton, goTo, openWindow, scenePrompt, test as base } from './environment'

interface FirstRun { folder: string; comfy: FakeComfy; app: ElectronApplication; page: Page; reopen: () => Promise<void> }

const test = base.extend<{ running: boolean; first: FirstRun }>({
  running: [true, { option: true }],
  first: async ({ running }, use) => {
    const folder = await mkdtemp(path.join(tmpdir(), 'img2agent-'))
    // The fake fills a data folder of its own; the app starts with an empty one.
    const comfy = await FakeComfy.open(path.join(folder, 'other'))
    const port = running ? new URL(`http://${comfy.info.url}`).port : '9'
    const o = { folder, comfy } as FirstRun
    o.reopen = async () => {
      await o.app?.close()
      Object.assign(o, await openWindow(path.join(folder, 'root'), path.join(folder, 'profile'), { IMG2AGENT_COMFY_PORTS: port }))
    }
    await o.reopen()
    await use(o)
    await o.app.close().catch(() => undefined)
    await comfy.close()
    await rm(folder, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
  },
})

const list = (page: Page) => page.getByRole('region', { name: 'Get started' })
const step = (page: Page, name: string) => list(page).getByRole('listitem').filter({ hasText: name })
const row = (page: Page, id: string) => page.locator(`[data-setup=${id}]`)

test('first run: ComfyUI is found, its files are used, a character without a LoRA generates an image', async ({ first: { page } }) => {
  await expect(step(page, 'Connect ComfyUI').getByRole('img', { name: 'Done' })).toBeVisible({ timeout: 25_000 })
  await expect(page.locator('[data-comfy=open]')).toBeVisible()
  await expect(step(page, 'Add a model')).toContainText('Found in ComfyUI: model_')
  await step(page, 'Add a model').getByRole('button', { name: 'Use these files' }).click()
  await expect(step(page, 'Add a model').getByRole('img', { name: 'Done' })).toBeVisible()
  await step(page, 'Add your first character').getByRole('button', { name: 'New character' }).click()
  await page.getByRole('button', { name: 'Without a LoRA, from the template only' }).click()
  await expect(page.getByRole('radio', { name: 'SDXL' })).toBeChecked()
  await page.getByRole('textbox', { name: 'Name', exact: true }).fill('Alice')
  await page.getByRole('textbox', { name: 'Trigger and character description' }).fill('1girl, brown hair, blue coat')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(page.getByRole('option', { name: /Alice/ })).toBeVisible()
  await goTo(page, 'Studio')
  await expect(page.getByText('Your first image will appear here')).toBeVisible()
  await expect(list(page)).toHaveCount(0)
  await scenePrompt(page).fill('smile, park')
  await generateButton(page).click()
  await finishJob(page)
  await expect(page.getByRole('button', { name: 'Show larger' })).toBeVisible()
})

test('settings: the check names missing files; a wrong address is explained and can be cleared', async ({ first: { page, comfy } }) => {
  await expect(page.locator('[data-comfy=open]')).toBeVisible({ timeout: 25_000 })
  await step(page, 'Connect an AI agent').getByRole('button', { name: 'Show how' }).click()
  await expect(page.getByRole('switch', { name: 'Agent access' })).toBeVisible()
  await page.getByRole('navigation', { name: 'Setting groups' }).getByRole('button', { name: 'ComfyUI' }).click()
  await expect(row(page, 'comfy')).toContainText(`Connected at ${comfy.info.url}`)
  await expect(row(page, 'output_folder')).toContainText(comfy.info.output)
  await expect(row(page, 'anima_vae').getByRole('img', { name: 'Missing' })).toBeVisible()
  await expect(row(page, 'anima_vae')).toContainText('Download qwen_image_vae.safetensors and put it in')
  await expect(row(page, 'anima_vae').getByRole('button', { name: 'Download page' })).toBeVisible()
  await row(page, 'anima_model').getByRole('button', { name: 'Use this file' }).click()
  await expect(row(page, 'anima_model').getByRole('img', { name: 'Ready' })).toBeVisible()
  await expect(row(page, 'sdxl_model').getByRole('button', { name: 'Use this file' })).toBeVisible()
  const address = page.getByRole('textbox', { name: 'Address' })
  await address.fill('127.0.0.1:9')
  await address.press('Enter')
  await expect(row(page, 'comfy')).toContainText('ComfyUI does not answer at 127.0.0.1:9')
  await expect(row(page, 'anima_vae').getByRole('img', { name: 'Not checked' })).toBeVisible()
  await row(page, 'comfy').getByRole('button', { name: 'Find automatically' }).click()
  await expect(row(page, 'comfy')).toContainText(`Connected at ${comfy.info.url}`)
  await expect(address).toHaveValue('')
  await address.fill('192.0.2.1:8188')
  await address.press('Enter')
  await expect(row(page, 'comfy')).toContainText('192.0.2.1:8188 is another computer')
})

test.describe('ComfyUI is not running', () => {
  test.use({ running: false })

  test('its start script is chosen; the list can be hidden and stays hidden', async ({ first }) => {
    const { page, app, folder } = first
    const connect = step(page, 'Connect ComfyUI')
    await expect(connect).toContainText('run_nvidia_gpu.bat', { timeout: 25_000 })
    await expect(step(page, 'Add a model')).toContainText('Checked once ComfyUI is running')
    await expect(page.getByRole('textbox', { name: 'Scene prompt' })).toHaveCount(0)
    const script = path.join(folder, 'run_nvidia_gpu.bat')
    await writeFile(script, '@exit\r\n')
    await app.evaluate(({ dialog }, file) => {
      dialog.showOpenDialog = (async (_w: unknown, o: Electron.OpenDialogOptions) => ({ canceled: false, filePaths: o.filters?.[0].extensions.includes('bat') ? [file] : [] })) as never
    }, script)
    await connect.getByRole('button', { name: 'Choose program' }).click()
    await expect(connect.getByRole('button', { name: 'Start ComfyUI' })).toBeVisible()
    await list(page).getByRole('button', { name: 'Hide this list' }).click()
    await expect(list(page)).toHaveCount(0)
    await expect(page.getByText('No characters yet')).toBeVisible()
    await first.reopen()
    await expect(first.page.getByText('No characters yet')).toBeVisible({ timeout: 25_000 })
    await expect(list(first.page)).toHaveCount(0)
  })
})
