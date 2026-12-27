import { mkdir, readdir, rename } from 'node:fs/promises'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { expect, goTo, finishJob, scenePrompt, test, generateButton } from './environment'

async function generate(page: Page, prompt: string): Promise<void> {
  await goTo(page, 'Studio')
  await scenePrompt(page).fill(prompt)
  await generateButton(page).click()
  await finishJob(page)
}
const thumbs = (page: Page) => page.locator('.tiles .small')
const search = (page: Page) => page.getByRole('textbox', { name: 'Search prompts' })
const pngs = async (folder: string) => (await readdir(folder)).filter((d) => d.endsWith('.png'))

test('gallery: search, favorite, moved image, viewer', async ({ environment: { page, comfy }, consoleLog }) => {
  for (const p of ['red dress, park', 'layered dress, rain', 'red dress, rain']) await generate(page, p)
  await page.keyboard.press('Control+4')
  await expect(page.getByRole('heading', { name: 'Gallery' })).toBeVisible()
  await expect(thumbs(page)).toHaveCount(3)
  await expect(page.getByText('3 images', { exact: true })).toBeVisible()

  await page.keyboard.press('Control+f')
  await expect(search(page)).toBeFocused()
  await page.keyboard.type('red dress')
  await expect(thumbs(page)).toHaveCount(2)
  await search(page).fill('red dress, rain')
  await expect(thumbs(page)).toHaveCount(1)
  await search(page).fill('green coat')
  await expect(page.getByText('No images match')).toBeVisible()
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(search(page)).toHaveValue('')
  await expect(thumbs(page)).toHaveCount(3)

  // Select: details in the inspector; F: favorite, FAV in the file name.
  await thumbs(page).first().click()
  await expect(page.locator('.inspector .info')).toContainText('red dress, rain')
  await page.keyboard.press('f')
  await expect(page.locator('.tiles .favorite-mark')).toHaveCount(1)
  await expect.poll(async () => (await pngs(comfy.info.output)).filter((d) => d.endsWith('_FAV.png')).length).toBe(1)
  await expect(page.locator('.tiles .small.selected')).toHaveCount(1)

  // Moved to a subfolder outside the app: the favorite and the search still work.
  const old = path.join(comfy.info.output, 'old era 1')
  await mkdir(old)
  for (const d of await pngs(comfy.info.output)) if (d.includes('FAV')) await rename(path.join(comfy.info.output, d), path.join(old, d))
  await page.evaluate(() => dispatchEvent(new Event('focus')))
  await page.getByRole('radio', { name: 'Favorites' }).click()
  await expect(thumbs(page)).toHaveCount(1)
  await expect(page.locator('.inspector .info')).toContainText('old era 1/')
  await expect(page.locator('.tiles img')).toHaveJSProperty('complete', true)
  await expect.poll(() => page.locator('.tiles img').evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0)
  await page.getByRole('radio', { name: 'All' }).click()
  await page.getByRole('button', { name: 'Folder', exact: true }).click()
  await page.getByRole('menuitem', { name: /^old era 1/ }).click()
  await expect(thumbs(page)).toHaveCount(1)
  await page.getByRole('button', { name: 'Clear', exact: true }).click()
  await expect(thumbs(page)).toHaveCount(3)

  await thumbs(page).first().dblclick()
  const g = page.getByRole('dialog', { name: 'Viewer' })
  await expect(g).toContainText('1/3')
  await page.keyboard.press('ArrowRight')
  await expect(g).toContainText('2/3')
  await page.keyboard.press('f')
  await expect(g.getByRole('button', { name: 'Favorited', exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(g).toHaveCount(0)
  await expect(page.locator('.tiles .favorite-mark')).toHaveCount(2)
  expect(consoleLog).toEqual([])
})

test('the gallery is closed to the agent key; an image that arrives while it is open shows up', async ({ environment: { page, llm } }) => {
  await generate(page, 'lake')
  await goTo(page, 'Gallery')
  await expect(thumbs(page)).toHaveCount(1)
  expect(await llm('GET', '/gallery')).toMatchObject({ code: 'permission' })
  expect(await llm('GET', '/gallery/filters')).toMatchObject({ code: 'permission' })
  expect(await llm('POST', '/favorite', { image: 'x.png' })).toMatchObject({ code: 'permission' })
  const { characters } = await llm('GET', '/status').then(() => llm('GET', '/characters')) as { characters?: { id: string }[] }
  const all = characters ?? await llm('GET', '/characters') as { id: string }[]
  await llm('POST', '/generate', { characters: [all[0].id], prompt: 'mountains', wait: true })
  await expect(thumbs(page)).toHaveCount(2)
})
