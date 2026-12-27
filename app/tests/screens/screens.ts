import path from 'node:path'
import type { Page } from '@playwright/test'

const TARGET = process.env.SCREEN_FOLDER ?? path.resolve(import.meta.dirname, '../../../docs/screens')
export const wait = (ms: number) => new Promise((r) => setTimeout(r, ms))

export async function resize(page: Page, w: number, h: number, scale = 1): Promise<void> {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: scale, mobile: false })
  await wait(250)
}
export async function pull(page: Page, name: string): Promise<void> {
  await page.waitForFunction(() => [...document.images].every((i) => i.complete))
  await wait(300)
  await page.screenshot({ path: path.join(TARGET, `${name}.png`) })
}
