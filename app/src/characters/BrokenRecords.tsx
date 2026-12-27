// Characters whose file cannot be read stay visible, and their last good state is one click away.
import { useEffect, useState } from 'react'
import { AlertTriangle, RotateCcw } from 'lucide-react'
import { api } from '../api/client'
import type { BrokenRecord } from '../api/types'
import { notify, attempt } from '../state/notification'
import { openCharacter } from '../state/characterScreen'
import { readCharacters } from '../state/characters'
import { useEngine } from '../state/engine'
import { t } from '../i18n'
import { Button } from '../shared/Controls'

export function BrokenRecords() {
  const [list, setList] = useState<BrokenRecord[]>([])
  const connection = useEngine((s) => s.engine.status === 'ready' ? s.engine.connection : 0)
  const read = () => void attempt(() => api('GET /broken-records')).then((l) => setList(l ?? []))
  useEffect(() => { if (connection) read() }, [connection])
  async function rescue(b: BrokenRecord) {
    const k = await attempt(() => api('POST /broken-records/{character_id}/rescue', { path: { character_id: b.id } }))
    read()
    if (!k) return
    await readCharacters([k.id])
    openCharacter(k.id)
    notify(t('{name} is back in its last good state', { name: k.name }))
  }
  if (!list.length) return null
  return (
    <div className="broken-records" role="alert">
      {list.map((b) => (
        <div key={b.id}><AlertTriangle size={15} /><b className="shorten">{b.name}</b><span>{b.reason}{!b.recoverable && ` ${t('It has no history. Restore it from a backup in Settings › Backup.')}`}</span>
          {b.recoverable && <Button icon={RotateCcw} onClick={() => void rescue(b)}>{t('Restore')}</Button>}</div>
      ))}
    </div>
  )
}
