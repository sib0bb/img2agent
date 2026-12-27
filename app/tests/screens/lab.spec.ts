// Lab screens: two themes, four sizes; made-up data only.
import type { Page } from '@playwright/test'
import { goTo, test } from '../e2e/environment'
import { resize, pull } from './screens'

test.use({ sample: true })

const step = (s: Page, name: string) => s.getByRole('navigation', { name: 'Steps of the test' }).getByRole('button', { name: name }).click()
const mode = (s: Page, name: string) => s.getByRole('radiogroup', { name: 'Type of comparison' }).getByRole('radio', { name: name }).click()
const draw = (s: Page) => s.waitForFunction(() => [...document.querySelectorAll('.pane > canvas')].every((c) => (c as HTMLElement).dataset.ready === 'true'))
const SIZES: [number, number][] = [[1440, 900], [1024, 680], [1920, 1080], [2560, 1440]]

for (const theme of ['dark', 'light'] as const) {
  test(`lab ${theme}`, async ({ environment: { page: s, comfy } }) => {
    await comfy.command('steps', 2, 0.01)
    if (theme === 'light') {
      await goTo(s, 'Settings')
      await s.getByRole('button', { name: 'Appearance' }).click()
      await s.getByRole('radio', { name: 'Light' }).click()
    }
    await goTo(s, 'Lab')
    await s.locator('.sidebar-list').getByRole('button', { name: 'lantern girl A' }).click()
    for (const k of ['frame 01.png', 'frame 04.png']) await s.getByRole('button', { name: k }).click()
    const setup = async (extra: string) => { await step(s, 'Setup'); await pull(s, `lab-setup-${extra}`) }
    // Generation, half done
    await comfy.command('warning', 'LoRA Test\\lantern_girl_A-000012.safetensors', 3)
    await s.getByRole('button', { name: 'Start test' }).click()
    await s.locator('.cell:not(.none, .running)').nth(7).waitFor({ timeout: 40_000 })
    await comfy.command('steps', 12, 1.5)
    await s.locator('.cell.running [data-live=frame]').waitFor({ timeout: 40_000 })
    for (const [w, h] of SIZES) { await resize(s, w, h); await pull(s, `lab-generation-${theme}-${w}x${h}`) }
    await comfy.command('steps', 2, 0.01)
    await s.getByRole('button', { name: 'Review images', exact: true }).click({ timeout: 90_000 })
    for (const [name, note] of [['Epoch 10', 'eyes are clean, hair a bit flat'], ['Epoch 8', 'not settled yet']]) {
      await s.locator('.column-head', { hasText: name }).click({ button: 'right' })
      await s.getByRole('menuitem', { name: 'Add note' }).click()
      await s.getByRole('textbox', { name: `Note for ${name}` }).fill(note)
      await s.keyboard.press('Enter')
    }
    await s.getByRole('button', { name: 'Epoch 10: finalist' }).click()
    await s.getByRole('button', { name: 'Epoch 14: finalist' }).click()
    await s.getByRole('button', { name: 'Epoch 8: eliminate' }).click()
    for (const [w, h] of SIZES) {
      await resize(s, w, h)
      const extra = `${theme}-${w}x${h}`
      await setup(extra)
      await step(s, 'Review')
      await s.locator('.cell-warning').first().waitFor()
      await pull(s, `lab-review-${extra}`)
      if (theme === 'dark' || w === 1440) {          // focus mode is dark in both themes
        await s.keyboard.press('F11')
        await s.waitForTimeout(400)
        await resize(s, w, h)          // full screen overrides the given size
        await pull(s, `lab-focus-grid-${extra}`)
        await s.keyboard.press('Enter')
        await draw(s)
        await s.mouse.move(w / 2, h / 2)
        await pull(s, `lab-focus-single-${extra}`)
        await s.keyboard.press('o')
        await draw(s)
        await s.keyboard.press('ArrowRight')
        await draw(s)
        await s.mouse.move(w / 2, h / 2 + 5)
        await pull(s, `lab-focus-side-by-side-${extra}`)
        await s.waitForTimeout(2300)
        await pull(s, `lab-focus-silent-${extra}`)
        await s.keyboard.press('?')
        await pull(s, `lab-focus-keys-${extra}`)
        await s.keyboard.press('?')
        await s.keyboard.press('Escape')
        await s.waitForTimeout(400)
        await resize(s, w, h)
        await s.getByRole('button', { name: /^Blind comparison/ }).click()
        await s.waitForTimeout(400)
        await resize(s, w, h)
        await draw(s)
        await s.mouse.move(w / 2, h / 2)
        await pull(s, `lab-blind-${extra}`)
        await s.keyboard.press('Escape')
        await s.waitForTimeout(400)
      }
    }
    await s.getByRole('button', { name: /^Blind comparison/ }).click()
    await draw(s)
    const total = Number((await s.locator('.blind-counter').textContent())!.split('/')[1])
    for (let i = 0; i < total; i++) { await s.keyboard.press(i === 4 ? 'e' : String(1 + i % 2)); await s.waitForTimeout(60) }
    await s.getByText('Result').waitFor()
    await pull(s, `lab-blind-result-${theme}`)
    await s.keyboard.press('Enter')
    await s.getByRole('button', { name: 'Epoch 10: choose as winner' }).click()
    await s.getByRole('textbox', { name: 'File name' }).waitFor()
    for (const [w, h] of SIZES) { await resize(s, w, h); await pull(s, `lab-decision-${theme}-${w}x${h}`) }
    await s.getByRole('combobox', { name: 'LoRA folder' }).selectOption({ label: 'New folder…' })
    await s.getByRole('textbox', { name: 'New folder name' }).fill('Harbor')
    await s.getByRole('button', { name: 'Prepare release' }).click()
    await s.getByText(/^Ready: .+ in the LoRA folder/).waitFor()
    await resize(s, 1440, 900)
    await pull(s, `lab-release-${theme}`)
    // The other grids
    await mode(s, 'Characters')
    await pull(s, `lab-empty-${theme}`)
    await s.getByRole('button', { name: 'Character', exact: true }).click()
    for (const name of ['Dana', 'Captain Reed', 'Conductor Nell']) { await s.getByPlaceholder('Character or series').fill(name); await s.getByRole('dialog', { name: 'Choose a character' }).getByRole('button', { name: name, exact: true }).first().click() }
    await s.getByRole('button', { name: 'Done' }).click()
    await s.locator('.lab-setup').getByRole('button', { name: 'Add', exact: true }).click()
    await s.getByPlaceholder('Search LoRAs').fill('lantern_artstyle')
    await s.locator('.ls').first().waitFor()
    await s.keyboard.press('Enter')
    await s.locator('.lab-column .selectable', { hasText: 'Captain' }).click()
    await s.getByRole('button', { name: /^Generate \d+ images?$/ }).click()
    await s.getByRole('button', { name: 'Grid complete' }).waitFor({ timeout: 60_000 })
    await s.getByRole('button', { name: '+ lantern_artstyle: finalist' }).first().click()
    for (const [w, h] of SIZES) { await resize(s, w, h); await pull(s, `lab-character-${theme}-${w}x${h}`) }
    await mode(s, 'Setting sweep')
    await s.getByRole('button', { name: 'Choose a character' }).click()
    await s.getByPlaceholder('Character or series').fill('Dana')
    await s.keyboard.press('Enter')
    await s.getByRole('combobox', { name: 'Setting' }).selectOption('cfg')
    await s.getByRole('button', { name: /^Generate \d+ images?$/ }).click()
    await s.getByRole('button', { name: 'Grid complete' }).waitFor({ timeout: 60_000 })
    for (const [w, h] of SIZES) { await resize(s, w, h); await pull(s, `lab-setting-${theme}-${w}x${h}`) }
  })
}
