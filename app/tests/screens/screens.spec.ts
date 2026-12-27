import { generateButton, goTo, test, type Environment } from '../e2e/environment'
import { wait, resize, pull } from './screens'

test.use({ sample: true })

async function screens({ page }: Environment, theme: 'dark' | 'light'): Promise<void> {
  await page.getByRole('button', { name: 'Show larger' }).waitFor()
  await page.getByRole('textbox', { name: 'Scene prompt' }).fill('upper body, city street at night, neon lights, rain, looking back, soft smile')
  await page.keyboard.press('Escape')
  if (theme === 'light') {
    await goTo(page, 'Settings')
    await page.getByRole('button', { name: 'Appearance' }).click()
    await page.getByRole('radio', { name: 'Light' }).click()
    await goTo(page, 'Studio')
  }
  const sizes: [number, number, number?][] = [[1440, 900], [1024, 680], [1920, 1080], [2560, 1440], [1280, 800, 1.5]]
  for (const [w, h, scale] of sizes) {
    await resize(page, w, h, scale)
    const extra = `${theme}-${w}x${h}${scale ? `@${scale}` : ''}`
    await goTo(page, 'Studio')
    await pull(page, `studio-${extra}`)
    await goTo(page, 'Characters')
    await page.getByRole('option', { name: /Alice/ }).first().click()
    await pull(page, `characters-${extra}`)
    if (w === 2560) continue
    await goTo(page, 'Settings')
    await page.getByRole('button', { name: 'ComfyUI', exact: true }).click()
    await pull(page, `settings-${extra}`)
  }
  await resize(page, 1440, 900)
  for (const section of ['Folders', 'Templates', 'Backup', 'AI agents']) {
    await page.getByRole('navigation', { name: 'Setting groups' }).getByRole('button', { name: section }).click()
    await wait(400)
    // The temporary path holds the user name; the picture shows a made-up path.
    if (section === 'Folders') await page.evaluate(() => document.querySelectorAll('.folder-row small').forEach((e) => { e.textContent = e.textContent!.replace(/^C:.*?(ComfyUI|Desktop|dataset|root$)/, (_, name: string) => `D:\\${name === 'root' ? 'img2agent' : name}`) }))
    if (section === 'AI agents') await page.locator('.row', { hasText: 'Agent folder' }).locator('.value').evaluate((e) => { e.textContent = 'D:\\img2agent' })
    await pull(page, `settings-${section.split(' ')[0].toLowerCase()}-${theme}`)
  }
}

for (const theme of ['dark', 'light'] as const) {
  test(`screens ${theme}`, async ({ environment }) => { await screens(environment, theme) })
}

test('flows', async ({ environment }) => {
  const { page, comfy } = environment
  await resize(page, 1440, 900)
  await page.getByRole('button', { name: 'Show larger' }).waitFor()
  const prompt = page.getByRole('textbox', { name: 'Scene prompt' })
  await prompt.fill('')
  await prompt.pressSequentially('upper body, city street, thig')
  await page.getByRole('listbox', { name: 'Tag suggestions' }).waitFor()
  await pull(page, 'flow-tag')
  await page.keyboard.press('Enter')
  await page.keyboard.press('Control+i')
  await pull(page, 'flow-inspector')
  await page.getByRole('button', { name: 'Preview before generating' }).click()
  await page.getByRole('dialog', { name: 'Generation preview' }).getByRole('article').first().waitFor()
  await pull(page, 'flow-preview')
  await page.keyboard.press('Escape')
  await page.keyboard.press('Control+i')
  await page.getByRole('button', { name: /^Character:/ }).click()
  await pull(page, 'flow-picker')
  await page.keyboard.press('Escape')
  await page.keyboard.press('Control+k')
  await pull(page, 'flow-palette')
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Upscale', exact: true }).click()
  await wait(500)
  await pull(page, 'flow-upscale')
  await page.keyboard.press('Escape')
  await comfy.command('steps', 12, 0.4)
  await page.getByRole('button', { name: 'Increase' }).click()
  await page.getByRole('button', { name: 'Increase' }).click()
  await generateButton(page).click()
  await page.locator('[data-live=frame]').waitFor()
  await page.getByRole('button', { name: /^Add to queue/ }).click()
  await page.keyboard.press('Control+j')
  await wait(900)
  await pull(page, 'flow-queue')
  await page.keyboard.press('Escape')
  await comfy.command('steps', 2, 0.02)
  await page.getByRole('button', { name: 'Queue is empty' }).waitFor({ timeout: 40_000 })
  await page.getByRole('button', { name: 'Show larger' }).click()
  await wait(500)
  await page.mouse.move(500, 400)
  await pull(page, 'flow-viewer')
  await page.keyboard.press('s')
  await page.keyboard.press('ArrowLeft')
  await page.mouse.move(520, 420)
  await pull(page, 'flow-side-side')
  await page.keyboard.press('Escape')
  await goTo(page, 'Characters')
  await page.getByRole('option', { name: /Alice/ }).first().click()
  await page.getByRole('option', { name: /Dana/ }).click({ modifiers: ['Shift'] })
  await page.getByRole('textbox', { name: 'CFG' }).fill('1.2')
  await page.keyboard.press('Enter')
  await page.getByRole('button', { name: /^Apply to \d+ variants/ }).waitFor()
  await page.locator('.inspector-body').evaluate((e) => { e.scrollTop = 9999 })
  await pull(page, 'flow-bulk')
  await page.getByRole('option', { name: /Alice/ }).first().click()
  await page.getByRole('slider', { name: 'CFG' }).focus()
  await page.keyboard.press('ArrowRight')
  await wait(800)
  await page.locator('.inspector-body').evaluate((e) => { e.scrollTop = 9999 })
  await pull(page, 'flow-history')
})
