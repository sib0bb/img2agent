import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { readdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import { expect, finishJob, windowLink, scenePrompt, test, generateButton } from './environment'

const enginePid = async (root: string) => (JSON.parse(await readFile(path.join(root, '.engine.json'), 'utf8')) as { pid: number }).pid
const alive = (pid: number) => { try { process.kill(pid, 0); return true } catch { return false } }

test('the window never sees the key, cannot load outside content and cannot reach Node', async ({ environment: { page, root } }) => {
  const { key } = await windowLink(root)
  expect((await readdir(root)).filter((d) => d.startsWith('.engine')).sort()).toEqual(['.engine.json', '.engine.lock'])
  const s = await page.evaluate(async (a) => {
    const csp: string[] = []
    document.addEventListener('securitypolicyviolation', (e) => csp.push(e.effectiveDirective))
    const outside = await fetch('https://example.com').then(() => 'open', () => 'blocked')
    const r = document.createElement('script')
    r.textContent = 'window.__leak = 1'
    document.head.append(r)
    const up = await fetch('app://img2agent/..%2f..%2fpackage.json').then((y) => y.status)
    return { csp, outside, up, leak: '__leak' in window, node: 'require' in window || 'process' in window, leakedKey: JSON.stringify([...Object.entries(localStorage), document.documentElement.outerHTML]).includes(a) }
  }, key)
  expect(s).toMatchObject({ outside: 'blocked', up: 404, leak: false, node: false, leakedKey: false })
  expect(s.csp).toEqual(expect.arrayContaining(['connect-src']))
})

test('keeps generating in the tray after closing and notifies when done', async ({ environment }) => {
  const { app, page, comfy, written } = environment
  await comfy.command('hold')
  await scenePrompt(page).fill('hill')
  await generateButton(page).click()
  await page.locator('.job-card.busy').waitFor()
  await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].close())
  expect(await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].isVisible())).toBe(false)
  await comfy.command('drop')
  await expect.poll(() => written.join('\n')).toContain('[notification] Alice: 1 image ready')
  await app.evaluate(({ app }) => { app.emit('second-instance') })
  await expect.poll(() => app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].isVisible())).toBe(true)
  await expect(page.locator('.small')).toHaveCount(1)
})

test('an engine crash is reported, the window reconnects and the unfinished job resumes', async ({ environment: { page, root, comfy } }) => {
  await comfy.command('steps', 4, 0.2)
  await scenePrompt(page).fill('bridge')
  for (let i = 0; i < 2; i++) await page.getByRole('button', { name: 'Increase' }).click()
  await generateButton(page).click()
  await page.locator('.small:not(.pending)').first().waitFor()
  const old = await enginePid(root)
  execFileSync('taskkill', ['/F', '/PID', String(old)])
  await expect(page.locator('.message')).toContainText('Connection lost, reconnecting')
  await expect(page.getByRole('status')).toContainText('Engine reconnected', { timeout: 20_000 })
  expect(await enginePid(root)).not.toBe(old)
  await expect(scenePrompt(page)).toHaveValue('bridge')
  await comfy.command('steps', 2, 0.01)
  await page.locator('.missing-card').getByRole('button', { name: 'Resume' }).click()
  await expect(page.locator('.small:not(.pending)')).toHaveCount(3)
})

test('a closed ComfyUI is shown; the generation pauses and says why', async ({ environment: { page, comfy } }) => {
  await comfy.command('close')
  const status = page.locator('.comfy')
  await expect(status).toHaveAttribute('data-comfy', 'closed', { timeout: 15_000 })
  await expect(status).toContainText('Start')
  await scenePrompt(page).fill('sea')
  await generateButton(page).click()
  await expect(page.locator('.job-card')).toContainText('1 job paused')
  await expect(page.locator('.missing-card')).toContainText('paused')
  await status.click()
  await expect(page.locator('.message')).toContainText('executable was not found')
})

test('Ctrl+K finds characters, actions and settings; shortcuts switch areas', async ({ environment: { page } }) => {
  await page.keyboard.press('Control+k')
  await page.keyboard.type('dana')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: /^Character: Dana/ })).toBeVisible()
  await page.keyboard.press('Control+k')
  await page.keyboard.type('approval lim')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'AI agents' })).toBeVisible()
  for (const [shortcut, name] of [['1', 'Studio'], ['2', 'Characters'], ['3', 'Lab'], ['4', 'Gallery'], ['5', 'Settings']]) {
    await page.keyboard.press(`Control+${shortcut}`)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(name)
  }
  await page.keyboard.press('Control+b')
  await expect(page.locator('.app')).toHaveClass(/narrow/)
  await page.keyboard.press('Control+p')
  await expect(page.getByRole('dialog', { name: 'Choose a character' })).toBeVisible()
})

test('the engine closes on quit and leaves nothing behind', async ({ environment: { app, root, page } }) => {
  await finishJob(page)
  const pid = await enginePid(root)
  await app.close()
  await expect.poll(() => alive(pid)).toBe(false)
  expect(existsSync(path.join(root, '.engine.json'))).toBe(false)
})

test('the output and LoRA folders open from the sidebar with one click', async ({ environment: { page: s } }) => {
  // The request does not reach the engine, so no Explorer window opens. Playwright's route cannot catch a custom scheme.
  await s.evaluate(() => {
    const w = window as unknown as { __request: unknown[] }
    const original = window.fetch
    w.__request = []
    window.fetch = async (a, i) => {
      if (!String(a instanceof Request ? a.url : a).includes('show-in-folder')) return original(a, i)
      w.__request.push(JSON.parse(String(i?.body)))
      return Response.json({ ok: true })
    }
  })
  await s.getByRole('button', { name: 'Open output folder' }).click()
  await s.keyboard.press('Control+b')
  await s.getByRole('button', { name: 'Open LoRA folder' }).click()
  await expect.poll(() => s.evaluate(() => (window as unknown as { __request: unknown[] }).__request)).toEqual([{ place: 'output' }, { place: 'lora' }])
})
