import { useEffect, useState } from 'react'
import { RotateCcw } from 'lucide-react'
import { api } from '../api/client'
import type { HistoryRecord } from '../api/types'
import { notify, attempt } from '../state/notification'
import { undoAction, readCharacters } from '../state/characters'
import { useEngine } from '../state/engine'
import { llmName } from '../state/jobs'
import { t } from '../i18n'
import { cx, dateTime } from '../shared/format'
import { LinkButton, Button, Label } from '../shared/Controls'
import { DiffRows } from '../shared/diffs'

const PAGE = 20

/** Changes to one character, or to all when empty. Each can be reverted on its own, and that can be undone too. */
export function History({ characterId = '' }: { characterId?: string }) {
  const [list, setList] = useState<HistoryRecord[]>()
  const [end, setEnd] = useState(false)
  // /status is read again after every change, so the undo and redo texts change with it.
  const variant = useEngine((s) => s.status)
  useEffect(() => {
    let valid = true
    void attempt(() => api('GET /history', { query: { character: characterId, count: PAGE } })).then((l) => { if (valid && l) { setList(l); setEnd(l.length < PAGE) } })
    return () => { valid = false }
  }, [characterId, variant])
  async function resume() {
    const l = await attempt(() => api('GET /history', { query: { character: characterId, count: PAGE, before: list?.at(-1)?.time } }))
    if (l) { setList([...list ?? [], ...l]); setEnd(l.length < PAGE) }
  }
  async function back(k: HistoryRecord) {
    const s = await attempt(() => api('POST /history/{record}/back', { path: { record: k.id }, body: { side: 'before', characters: characterId ? [characterId] : [] } }))
    if (!s) return
    await readCharacters(k.characters.map((x) => x.id))
    notify(t('Restored to the earlier state'), undoAction(Number(s.id)))
  }
  if (!list) return null
  if (!list.length) return <p className="dim">{t('No changes yet')}</p>
  return (
    <div className="history">
      {list.map((k) => {
        const mine = characterId ? k.characters.filter((x) => x.id === characterId) : k.characters
        const diffs = mine.length === 1 ? mine[0].diffs : []
        return (
          <div key={k.id} className={cx(k.undone && 'undone')}>
            <span title={k.summary}>{diffs.length > 0 ? <>{!characterId && <b>{mine[0].name}</b>}<DiffRows diffs={diffs} max={characterId ? 4 : 2} /></> : <b>{k.summary}</b>}
              <small>{dateTime(k.time)} <Label>{llmName(k.source)}</Label>{k.undone && ` ${t('Undone')}`}</small></span>
            {mine.some((x) => x.before_exists) && <Button icon={RotateCcw} hint={t('Restore the state before this change')} onClick={() => void back(k)} />}
          </div>
        )
      })}
      {!end && <LinkButton onClick={() => void resume()}>{t('Show older')}</LinkButton>}
    </div>
  )
}
