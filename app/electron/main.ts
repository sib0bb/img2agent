import { app, BrowserWindow, dialog, ipcMain, Menu, nativeImage, nativeTheme, Notification, powerMonitor, protocol, session, shell, Tray, type IpcMainEvent } from 'electron'
import { existsSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import type { Settings, QueueStatus } from '../src/api/types'
import { JobWatcher, type Notice } from './notifications'
import { writeLog } from './log'
import type { ThemePreference } from './shell-types'
import { Engine, type EngineCommand } from './engine'
import { titleColor, isDark, openWindow, WindowStore } from './window'
import { findLocation, writeLocation, chosenRoot, hasData } from './location'
import { SOURCE, Scheme } from './scheme'
import { isLanguage, language, matchLanguage, setLanguage, t } from '../src/i18n'

const NAME = 'img2agent'
/** Automated tests: the window opens off screen and does not take focus. */
const TEST_MODE = process.env.IMG2AGENT_TEST === '1'
const APP = path.join(__dirname, '..', '..')
const source = (name: string) => path.join(app.isPackaged ? process.resourcesPath : APP, 'resources', name)

app.setName(NAME)
app.setPath('userData', process.env.IMG2AGENT_PROFILE || path.join(app.getPath('appData'), app.isPackaged ? NAME : `${NAME} Dev`))
app.setAppUserModelId(app.isPackaged ? 'com.img2agent.app' : process.execPath)
if (TEST_MODE) app.commandLine.appendSwitch('disable-features', 'CalculateNativeWinOcclusion')
protocol.registerSchemesAsPrivileged([{ scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true, codeCache: true } }])

/** An unpackaged app never touches real data. */
function dataRoot(): { root?: string; missing?: string } {
  if (process.env.IMG2AGENT_ROOT) return { root: path.resolve(process.env.IMG2AGENT_ROOT) }
  return app.isPackaged ? findLocation(app.getPath('userData'), app.getPath('documents')) : { root: path.join(APP, '..', 'dev-data') }
}

/** Asks for a folder and saves it; undefined when cancelled. */
async function chooseRoot(owner?: BrowserWindow): Promise<string | undefined> {
  const option = { title: t('img2agent data folder'), buttonLabel: t('Use this folder'), properties: ['openDirectory' as const, 'createDirectory' as const] }
  const selected = (await (owner ? dialog.showOpenDialog(owner, option) : dialog.showOpenDialog(option))).filePaths[0]
  if (!selected) return undefined
  const root = chosenRoot(selected)
  if (!hasData(root)) {
    const question = { type: 'question' as const, title: NAME, message: t('There is no img2agent data in this folder'), detail: `${root}\n\n${t('img2agent will start empty here. To use existing data, choose the folder that contains the "data" folder.')}`, buttons: [t('Start empty'), t('Cancel')], defaultId: 1, cancelId: 1 }
    if ((await (owner ? dialog.showMessageBox(owner, question) : dialog.showMessageBox(question))).response) return undefined
  }
  writeLocation(app.getPath('userData'), root)
  return root
}

/** First start, or the saved folder is missing. */
async function askRoot(missing?: string): Promise<string | undefined> {
  const documents = path.join(app.getPath('documents'), NAME)
  for (;;) {
    const { response } = await dialog.showMessageBox({
      type: missing ? 'warning' : 'question', title: NAME, noLink: true, defaultId: 0, cancelId: 2,
      message: missing ? t('The data folder is missing') : t('Where should img2agent keep its data?'),
      detail: missing ? `${missing}\n\n${t('If you moved or renamed it, choose where it is now.')}` : t('Characters, settings and tests are kept in this folder. If you have a backup in a Git repository, you can restore it later in Settings > Backup.'),
      buttons: [t('Choose folder'), missing ? t('Try again') : t('Create in Documents'), t('Quit')],
    })
    if (response === 2) return undefined
    if (response === 1 && !missing) { writeLocation(app.getPath('userData'), documents); return documents }
    const root = response === 1 ? existsSync(missing!) ? missing : undefined : await chooseRoot()
    if (root) return root
  }
}

function engineCommand(): EngineCommand {
  if (app.isPackaged) {
    const folder = path.join(process.resourcesPath, 'engine')
    return { program: path.join(folder, 'engine.exe'), args: [], folder }
  }
  const folder = path.join(APP, '..', 'engine')
  return { program: path.join(folder, '.venv', 'Scripts', 'python.exe'), args: ['-m', 'img2agent'], folder }
}

// Electron's own error dialog blocks the main process and prevents quitting: log the error and go on.
for (const event of ['uncaughtException', 'unhandledRejection'] as const) process.on(event, (error: unknown) => writeLog(dataRoot().root ?? app.getPath('userData'), error))

/** Time given to save the fields being edited */
const FLUSH_MS = 2500
/** Quit no matter what */
const EXIT_LIMIT_MS = 27_000

/** Position, theme and language of the window */
const store = new WindowStore(app.getPath('userData'))
const loadLanguage = () => setLanguage(isLanguage(store.data.language) ? store.data.language : matchLanguage(app.getPreferredSystemLanguages()[0] ?? 'en'))

if (!app.requestSingleInstanceLock()) app.quit()
else {
  const { root, missing } = dataRoot()
  if (root) start(root)
  else void app.whenReady().then(() => { loadLanguage(); return askRoot(missing) }).then((selected) => { if (selected) start(selected); else app.exit() })
}

function start(root: string): void {
  const engine = new Engine(root, engineCommand())
  if (TEST_MODE) Object.assign(globalThis, { engine })
  let window: BrowserWindow | undefined
  let tray: Tray | undefined
  let exiting = false
  /** The engine is closed; the window and app may go */
  let finished = false
  /** Opened again while closing */
  let reopen = false
  let startupTime: NodeJS.Timeout | undefined
  let notificationOpen = true
  let checking = false
  /** Hidden behind other windows (reported by the window) */
  let covered = false
  let jobInMenu: string | undefined
  const scheme = new Scheme(engine, path.join(__dirname, '..', 'ui'))

  const live = () => window && !window.isDestroyed() ? window : undefined
  const visible = () => { const p = live(); return !!p && p.isVisible() && !p.isMinimized() && !covered }
  const send = (channel: string, data?: unknown) => live()?.webContents.send(channel, data)

  function show(): void {
    const window = live()
    if (!window) return
    if (window.isMinimized()) window.restore()
    if (TEST_MODE) window.showInactive()
    else { window.show(); window.focus() }
  }

  function notify(b: Notice): void {
    if (!notificationOpen || visible() || !Notification.isSupported()) return
    if (TEST_MODE) { console.log(`[notification] ${b.title}: ${b.text}`); return }
    const n = new Notification({ title: b.title.slice(0, 80), body: b.text.slice(0, 200), icon: source('icon.png') })
    n.on('click', show)
    n.show()
  }

  const watcher = new JobWatcher(notify, (ratio) => {
    live()?.setProgressBar(ratio)
    if (watcher.runningId !== jobInMenu) trayMenu()
  })

  async function readSettings(): Promise<void> {
    notificationOpen = (await engine.json<Settings>('GET', '/settings'))?.notification ?? notificationOpen
  }

  engine.on('status', (d) => {
    send('engine', d)
    if (d.status !== 'ready') { watcher.reset(undefined); return }
    void readSettings()
    void engine.json<QueueStatus>('GET', '/queue').then((k) => watcher.reset(k?.running ?? undefined))
  })
  engine.on('event', (o) => {
    watcher.event(o)
    if (o.kind === 'settings') void readSettings()
    // A hidden window does not draw progress; results are still sent.
    if (o.kind !== 'progress' || visible()) send('event', o)
  })
  engine.on('preview', (k) => { if (visible()) send('preview', k) })
  const setWatching = () => engine.watch(checking && visible())

  // Requests of the window: only from its own main frame.
  const mine = (e: Pick<IpcMainEvent, 'sender' | 'senderFrame'>) =>
    !!live() && e.sender === window!.webContents && e.senderFrame === window!.webContents.mainFrame && e.senderFrame.url.startsWith(`${SOURCE}/`)
  const listen = (channel: string, f: (p: BrowserWindow, ...data: unknown[]) => void) =>
    ipcMain.on(channel, (e, ...data: unknown[]) => { if (mine(e)) f(window!, ...data) })

  let opened = false
  let changingLanguage = false
  const firstStartup = () => { clearTimeout(startupTime); if (!opened) { opened = true; show() } }
  ipcMain.on('first', (e) => { e.returnValue = { theme: store.data.theme ?? 'dark', language: language(), version: app.getVersion() } })
  listen('ready', firstStartup)
  listen('language', async (page, l) => {
    if (!isLanguage(l) || l === language() || changingLanguage || exiting) return
    changingLanguage = true
    await flushWindow()
    changingLanguage = false
    store.write({ language: l })
    setLanguage(l)
    trayMenu()
    if (!exiting && !page.isDestroyed()) page.webContents.reload()
  })
  listen('theme', (_p, t) => { if (t === 'dark' || t === 'light' || t === 'system') { store.write({ theme: t }); nativeTheme.themeSource = themeSource(t) } })
  listen('title', (p, background, text) => titleColor(p, String(background), String(text)))
  listen('fullscreen', (p, open) => { if (p.isFullScreen() !== !!open) p.setFullScreen(!!open) })
  listen('watch', (_p, open) => { checking = !!open; setWatching() })
  listen('covered', (_p, yes) => { covered = !!yes; setWatching() })
  listen('save', (p) => p.webContents.session.flushStorageData())
  listen('outside', (_p, address) => openOutside(String(address)))
  listen('engine-ask', () => send('engine', engine.status))
  listen('engine-attempt', () => engine.retry())
  listen('log', () => {
    const log = path.join(root, 'cache', 'engine.log')
    if (existsSync(log)) shell.showItemInFolder(log)
    else void shell.openPath(root)
  })
  ipcMain.handle('folder-select', async (e, title: string, current: string) => {
    if (!window || !mine(e)) return ''
    const s = await dialog.showOpenDialog(window, { title: String(title), defaultPath: String(current) || undefined, properties: ['openDirectory'] })
    return s.filePaths[0] ?? ''
  })
  ipcMain.handle('data-select', async (e) => {
    if (!window || !mine(e)) return
    const fresh = await chooseRoot(window)
    if (!fresh || path.resolve(fresh).toLowerCase() === path.resolve(root).toLowerCase()) return
    reopen = true
    void exit()
  })
  ipcMain.handle('program-select', async (e, current: string) => {
    if (!window || !mine(e)) return ''
    const s = await dialog.showOpenDialog(window, { title: t('ComfyUI program'), defaultPath: String(current) || undefined, filters: [{ name: t('Program'), extensions: ['exe', 'lnk', 'bat', 'cmd'] }], properties: ['openFile'] })
    return s.filePaths[0] ?? ''
  })

  function trayMenu(): void {
    jobInMenu = watcher.runningId
    tray?.setContextMenu(Menu.buildFromTemplate([
      { label: t('Open'), click: show },
      { label: t('Stop generating'), enabled: !!watcher.runningId, click: () => { if (watcher.runningId) void engine.json('POST', `/jobs/${watcher.runningId}/stop`, { now: false }) } },
      { type: 'separator' },
      { label: t('Quit'), click: () => app.quit() },
    ]))
  }

  function setupWindow(): void {
    window = openWindow(store, { preload: path.join(__dirname, 'preload.cjs'), icon: source('icon.ico'), offscreen: TEST_MODE })
    window.on('close', (e) => { if (!exiting) { e.preventDefault(); live()?.hide() } })
    // No quit event comes when Windows shuts down: at least save what was typed.
    window.on('query-session-end', () => send('flush'))
    window.on('enter-full-screen', () => send('fullscreen', true))
    window.on('leave-full-screen', () => send('fullscreen', false))
    for (const event of ['show', 'hide', 'minimize', 'restore'] as const) window.on(event as 'show', setWatching)
    const content = window.webContents
    content.setWindowOpenHandler(({ url }) => { openOutside(url); return { action: 'deny' } })
    content.on('will-navigate', (e) => e.preventDefault())
    content.on('render-process-gone', () => { if (!exiting && !content.isDestroyed()) content.reload() })
    // Show the window even if the UI cannot report that it is ready.
    startupTime = setTimeout(firstStartup, 4000)
    void window.loadURL(`${SOURCE}/`)
  }

  /** Goes on even if the window does not answer; without the engine the text stays in local drafts. */
  const flushWindow = () => new Promise<void>((ok) => {
    const p = live()
    if (!p || p.webContents.isCrashed() || p.webContents.isLoading()) { ok(); return }
    const duration = setTimeout(ok, FLUSH_MS)
    ipcMain.once('flushed', () => { clearTimeout(duration); ok() })
    p.webContents.send('flush')
  })

  /** The window is closed and everything is on disk, so Electron's own cleanup is not waited for. On a fully loaded CPU Windows
   * keeps the process (and the single instance lock) until low-priority threads get a turn; exit() raises the priority
   * for that reason. */
  const finish = () => process.kill(process.pid, 'SIGKILL')

  async function exit(): Promise<void> {
    if (exiting) return
    exiting = true
    clearTimeout(startupTime)
    try { os.setPriority(os.constants.priority.PRIORITY_HIGH) } catch { /* without permission it only closes slower on a busy CPU */ }
    const lastResort = setTimeout(finish, EXIT_LIMIT_MS)
    try {
      send('closing')
      await flushWindow()
      await Promise.all([engine.close(), scheme.flush()])
    } catch (error) { writeLog(root, error) }
    finished = true
    clearTimeout(lastResort)
    live()?.webContents.session.flushStorageData()
    if (reopen) app.relaunch()
    tray?.destroy()
    live()?.destroy()
    app.quit()
    setTimeout(finish, 2000)
  }

  app.on('second-instance', () => {
    if (!exiting) { show(); return }
    if (reopen) return
    reopen = true
    if (finished) app.relaunch()
  })
  // Quit in our own order here: work that finished at once inside will-quit swallowed the second app.quit().
  app.on('before-quit', (e) => { if (!finished) { e.preventDefault(); void exit() } })
  app.on('window-all-closed', () => app.quit())
  app.on('quit', finish)
  void app.whenReady().then(() => {
    if (exiting) return
    loadLanguage()
    nativeTheme.themeSource = themeSource(store.data.theme)
    protocol.handle('app', scheme.process)
    session.defaultSession.setPermissionRequestHandler((_w, permission, answer) => answer(permission === 'clipboard-sanitized-write'))
    engine.start()
    setupWindow()
    for (const event of ['resume', 'unlock-screen'] as const) powerMonitor.on(event as 'resume', () => void engine.check())
    tray = new Tray(nativeImage.createFromPath(source('tray.png')))
    tray.setToolTip(NAME)
    tray.on('click', show)
    trayMenu()
  }).catch((error: unknown) => { writeLog(root, error); if (!live()) app.exit(1) })
}

const themeSource = (t: ThemePreference | undefined) => t === 'system' ? 'system' as const : isDark(t) ? 'dark' as const : 'light' as const

function openOutside(address: string): void {
  let u: URL
  try { u = new URL(address) } catch { return }
  if (u.protocol === 'https:' || u.protocol === 'http:') void shell.openExternal(u.href)
}
