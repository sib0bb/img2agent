// Uncaught errors of the main process go next to the engine log, in cache/window.log.
import { appendFileSync, mkdirSync, renameSync, statSync } from 'node:fs'
import path from 'node:path'

const LIMIT = 500_000

export function writeLog(root: string, error: unknown): void {
  const text = error instanceof Error ? error.stack ?? error.message : String(error)
  console.error('[main]', text)
  try {
    const file = path.join(root, 'cache', 'window.log')
    mkdirSync(path.dirname(file), { recursive: true })
    if ((statSync(file, { throwIfNoEntry: false })?.size ?? 0) > LIMIT) renameSync(file, file + '.1')
    appendFileSync(file, `${new Date().toISOString()} ${text}\n`)
  } catch { /* the app goes on without the log */ }
}
