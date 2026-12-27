// Warning and recovery screens: two themes, three sizes; made-up data only.
import { writeFile } from 'node:fs/promises'
import path from 'node:path'
import type { Page } from '@playwright/test'
import { goTo, scenePrompt, test } from '../e2e/environment'
import { resize, pull } from './screens'

test.use({ sample: true })
const SIZES: [number, number][] = [[1024, 680], [1440, 900], [2560, 1440]]
const step = (s: Page, name: string) => s.getByRole('navigation', { name: 'Steps of the test' }).getByRole('button', { name: name }).click()
const request = (s: Page, method: string, path: string, body: unknown) => s.evaluate(([y, a, g]) => fetch(a, { method: y, headers: { 'content-type': 'application/json' }, body: g }).then((r) => r.json()), [method, path, JSON.stringify(body)] as const)
const LONG = 'The Third Season of a Series with a Very Long Name: The City Behind the North Wind'

for (const theme of ['dark', 'light'] as const) {
  test(`warnings ${theme}`, async ({ environment }) => {
    let s = environment.page
    await environment.comfy.command('steps', 2, 0.01)
    if (theme === 'light') {
      await goTo(s, 'Settings')
      await s.getByRole('button', { name: 'Appearance' }).click()
      await s.getByRole('radio', { name: 'Light' }).click()
    }
    const characters = await request(s, 'GET', '/m/characters', undefined).catch(() => s.evaluate(async () => (await fetch('/m/characters')).json())) as { id: string; name: string; variants: { id: string; base_prompt: string }[] }[]
    const find = (name: string) => characters.find((k) => k.name === name)!
    await request(s, 'PATCH', `/m/characters/${find('Asia').id}`, { series: LONG })
    await request(s, 'PATCH', `/m/characters/${find('Fay').id}`, { series: LONG })
    await s.evaluate(([a, d]) => { localStorage.setItem(a, d); window.shell.save() }, [`draft:base:${find('Asia').variants[0].id}`, JSON.stringify({ text: 'a base prompt I typed that was not saved', base: 'earlier text' })])
    await environment.app.close()
    await writeFile(path.join(environment.root, 'data', 'characters', `${find('Dana').id}.json`), '{"id": "bro')
    await environment.reopen()
    s = environment.page
    await goTo(s, 'Characters')
    await s.getByRole('textbox', { name: 'Search characters' }).fill('Asia')
    await s.getByRole('option', { name: /Asia/ }).click()
    const all = async (name: string) => { for (const [w, h] of SIZES) { await resize(s, w, h); await pull(s, `plain-${name}-${theme}-${w}x${h}`) } }
    await all('character')
    await s.getByRole('textbox', { name: 'Search characters' }).fill('')
    await s.getByRole('button', { name: 'All series' }).click()
    await pull(s, `plain-series-menu-${theme}`)
    await s.getByRole('menuitem', { name: LONG }).click()
    await all('long-series')
    await goTo(s, 'Studio')
    await scenePrompt(s).fill('')
    await scenePrompt(s).pressSequentially('standing, looking at v')
    await s.locator('.suggestions').waitFor()
    await all('studio')
    await s.keyboard.press('Escape')
    await s.keyboard.press('Control+p')
    await s.getByPlaceholder('Character or series').fill('long')
    await pull(s, `plain-picker-${theme}`)
    await s.keyboard.press('Escape')
    // Setting sweep: two characters
    await goTo(s, 'Lab')
    await s.getByRole('radio', { name: 'Setting sweep' }).click()
    await s.getByRole('button', { name: 'Choose a character' }).click()
    await s.getByPlaceholder('Character or series').fill('Bonnie')
    await s.keyboard.press('Enter')
    await s.getByRole('button', { name: 'Add character' }).click()
    await s.getByRole('dialog', { name: 'Choose a character' }).getByRole('button', { name: 'Coral', exact: true }).first().click()
    await s.getByRole('button', { name: 'Done' }).click()
    await s.locator('.column-head').nth(7).waitFor()
    await all('sweep')
    // Epoch test: warnings
    await s.getByRole('radio', { name: 'Epoch test' }).click()
    await s.locator('.sidebar-list').getByRole('button', { name: 'lantern girl A' }).click()
    await all('frame-none')
    await s.getByRole('button', { name: 'Start test' }).click()
    await s.getByRole('button', { name: 'Review images', exact: true }).waitFor({ timeout: 60_000 })
    await request(s, 'PATCH', '/m/epoch/lantern-girl-a', { base: 'score_7, lantern_xy, quite another base' })
    await step(s, 'Decide')
    await s.getByRole('button', { name: 'Epoch 10: choose as winner' }).click()
    await s.locator('.release .warning-text').waitFor()
    await all('decision-warning')
    await s.getByRole('combobox', { name: 'LoRA folder' }).selectOption({ label: 'New folder…' })
    await s.getByRole('textbox', { name: 'New folder name' }).fill('Harbor')
    await s.getByRole('button', { name: 'Prepare release' }).click()
    await pull(s, `plain-decision-question-${theme}`)
    await s.getByRole('button', { name: 'Cancel' }).click()
    await request(s, 'PATCH', '/m/epoch/lantern-girl-a', { strengths: [0.8] })
    await s.getByText('was chosen at strength').waitFor()
    await all('decision-strength')
    await s.evaluate(() => { document.querySelector('.app')!.insertAdjacentHTML('afterend', '<div class="closing"><span>Closing</span></div>') })
    await s.waitForTimeout(700)
    await pull(s, `plain-closing-${theme}`)
  })
}
