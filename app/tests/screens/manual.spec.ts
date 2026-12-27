// Pictures of the manual that the other screenshots do not cover, and the tightest screens in each language.
import { goTo, test } from '../e2e/environment'
import { pull, resize, wait } from './screens'

test.use({ sample: true })

test('manual', async ({ environment }) => {
  const { page } = environment
  await page.getByRole('button', { name: 'Show larger' }).waitFor()
  await resize(page, 1440, 900)
  await goTo(page, 'Gallery')
  await page.locator('.tiles img').first().waitFor()
  await page.locator('.tiles .small').nth(8).click({ timeout: 5000 })
  await pull(page, 'manual-gallery')
  await goTo(page, 'Characters')
  await page.getByRole('button', { name: 'New character' }).click()
  await page.getByRole('button', { name: /From a LoRA/ }).click()
  await page.getByPlaceholder('Search LoRAs').fill('daisy')
  await page.keyboard.press('Enter')
  await page.getByRole('textbox', { name: 'Trigger and character description' }).waitFor()
  await wait(600)
  await pull(page, 'manual-new-character')
})

for (const language of ['zh-CN', 'ja'] as const) {
  test(`language ${language}`, async ({ environment }) => {
    const { page } = environment
    await page.getByRole('button', { name: 'Show larger' }).waitFor()
    await page.evaluate((l) => window.shell.chooseLanguage(l), language)
    await page.waitForFunction((l) => document.documentElement.lang === l, language)
    await page.locator('.g-actions').first().waitFor()
    await resize(page, 1280, 800)
    await page.keyboard.press('Control+i')
    await pull(page, `studio-${language}`)
    for (const [n, name] of [['2', 'characters'], ['3', 'lab'], ['4', 'gallery'], ['5', 'settings']]) {
      await page.keyboard.press(`Control+${n}`)
      await pull(page, `${name}-${language}`)
    }
  })
}
