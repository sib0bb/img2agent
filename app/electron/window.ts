import { BrowserWindow, nativeTheme, screen, type Rectangle } from 'electron'
import { readFileSync, renameSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import type { ThemePreference } from './shell-types'
import type { Language } from '../src/i18n'

const TITLE_HEIGHT = 47
const MIN = { width: 1024, height: 680 }

export interface WindowRecord { limit?: Rectangle; large?: boolean; theme?: ThemePreference; language?: Language }

/** Position and theme of the window: needed before the engine starts and before the first paint. */
export class WindowStore {
  data: WindowRecord = {}
  private readonly file: string

  constructor(folder: string) {
    this.file = path.join(folder, 'window.json')
    try { this.data = JSON.parse(readFileSync(this.file, 'utf8')) as WindowRecord } catch { /* first start */ }
  }

  write(changed: WindowRecord): void {
    this.data = { ...this.data, ...changed }
    try {
      writeFileSync(this.file + '.new', JSON.stringify(this.data))
      renameSync(this.file + '.new', this.file)
    } catch { /* without it the window only opens at its default place */ }
  }
}

export const isDark = (theme: ThemePreference | undefined) => theme === 'system' ? nativeTheme.shouldUseDarkColors : theme !== 'light'

/** Is the saved position still on a screen? A screen may be gone. Enough of the title bar must be visible to grab. */
export function isVisible(s: Rectangle, screens: Rectangle[]): boolean {
  return screens.some((e) => s.x < e.x + e.width - 80 && s.x + s.width > e.x + 80 && s.y >= e.y - 10 && s.y < e.y + e.height - 60)
}

export function openWindow(store: WindowStore, option: { preload: string; icon: string; offscreen: boolean }): BrowserWindow {
  const { limit, large, theme } = store.data
  const place = option.offscreen ? { width: 1440, height: 900, x: -20000, y: 0 }
    : limit && isVisible(limit, screen.getAllDisplays().map((d) => d.workArea)) ? limit : { width: 1440, height: 900 }
  const dark = isDark(theme)
  const window = new BrowserWindow({
    ...place, minWidth: MIN.width, minHeight: MIN.height, show: false, title: 'img2agent', icon: option.icon,
    skipTaskbar: option.offscreen, backgroundColor: dark ? '#1c1c1e' : '#ffffff', titleBarStyle: 'hidden',
    titleBarOverlay: { color: dark ? '#1c1c1e' : '#ffffff', symbolColor: dark ? '#f5f5f7' : '#1d1d1f', height: TITLE_HEIGHT },
    webPreferences: { preload: option.preload, contextIsolation: true, nodeIntegration: false, sandbox: true, webviewTag: false, spellcheck: false },
  })
  window.setMenu(null)
  window.on('page-title-updated', (e) => e.preventDefault())
  let pending: NodeJS.Timeout | undefined
  const save = () => {
    clearTimeout(pending)
    if (option.offscreen || window.isDestroyed() || window.isFullScreen() || window.isMinimized()) return
    store.write({ limit: window.getNormalBounds(), large: window.isMaximized() })
  }
  const after = () => { clearTimeout(pending); pending = setTimeout(save, 400) }
  window.on('resize', after)
  window.on('move', after)
  window.on('close', save)
  if (large && !option.offscreen) window.once('show', () => window.maximize())
  return window
}

export function titleColor(window: BrowserWindow, background: string, text: string): void {
  const color = /^#[0-9a-f]{6}$/i
  if (!color.test(background) || !color.test(text)) return
  window.setTitleBarOverlay({ color: background, symbolColor: text, height: TITLE_HEIGHT })
  window.setBackgroundColor(background)
}
