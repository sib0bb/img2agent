import { readdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import { dropFile, expect, goTo, scenePrompt, test, generateButton } from './environment'

test('tag completion works with the keyboard, Ctrl+Z undoes the text', async ({ environment: { page } }) => {
  const box = scenePrompt(page)
  await box.click()
  await box.pressSequentially('smile, looking at v')
  const suggestions = page.getByRole('listbox', { name: 'Tag suggestions' })
  await expect(suggestions.getByRole('option').first()).toContainText('looking at viewer')
  await page.keyboard.press('Tab')
  await expect(box).toHaveValue('smile, looking at viewer, ')
  await page.keyboard.press('Control+z')
  await expect(box).toHaveValue('smile, looking at v')
  await box.pressSequentially('iewer, thig')
  await expect(suggestions).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(suggestions).toHaveCount(0)
  await box.fill(' standing, night')
  await page.keyboard.press('Home')
  await box.pressSequentially('looking at v')
  await expect(suggestions).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(box).toHaveValue('looking at viewer, standing, night')
})

test('dropping a PNG or .txt fills in the scene without the base prompt', async ({ environment: { page, comfy } }) => {
  const box = scenePrompt(page)
  await box.fill('train window, tea')
  await generateButton(page).click()
  await expect(page.locator('.small:not(.pending)')).toHaveCount(1)
  const [name] = await readdir(comfy.info.output)
  const png = await readFile(path.join(comfy.info.output, name))
  await box.fill('')
  await dropFile(page, '[data-prompt]', [{ name: 'image.png', data: png }])
  await expect(box).toHaveValue('train window, tea')
  await expect(page.getByRole('status')).toContainText('Prompt taken')
  await dropFile(page, '[data-prompt]', [{ name: 'list.txt', data: Buffer.from('forest ||| 5\n# note\nriver') }])
  await expect(box).toHaveValue('train window, tea\nforest ||| 5\n# note\nriver')
  await expect(generateButton(page)).toHaveText('Generate3')
})

test('typed text is still there after a restart', async ({ environment }) => {
  const { page } = environment
  await scenePrompt(page).fill('a long unfinished scene')
  await page.getByRole('button', { name: 'Increase' }).click()
  await goTo(page, 'Characters')
  await page.getByRole('option', { name: /Dana/ }).click()
  // Closed at once, without leaving the field or waiting.
  await page.getByRole('textbox', { name: 'Base prompt' }).fill('masterpiece, dana_xy, new description')
  await environment.reopen()
  const fresh = environment.page
  await expect(fresh.getByRole('textbox', { name: 'Base prompt' })).toHaveValue('masterpiece, dana_xy, new description')
  await goTo(fresh, 'Studio')
  await expect(scenePrompt(fresh)).toHaveValue('a long unfinished scene')
  await expect(generateButton(fresh)).toHaveText('Generate2')
})
