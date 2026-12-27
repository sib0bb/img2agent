// Is the comparison fair? One quiet line; if not, it opens to show which cells differ and why, and generates them again.
import { useState } from 'react'
import { AlertTriangle, Check } from 'lucide-react'
import type { Grid } from '../api/types'
import { t, tn } from '../i18n'
import { LinkButton, Button } from '../shared/Controls'
import { Popover, takeAnchor, type Anchor } from '../shared/Layer'
import { cleanup } from './view'
import { refreshCell } from './menus'

const MAX_ROWS = 60

export function CleanupRow({ grid }: { grid: Grid }) {
  const [anchor, setAnchor] = useState<Anchor>()
  const c = cleanup(grid)
  if (!c) return null
  if (!c.warning) return <span className="cleanup"><Check size={14} strokeWidth={2.5} />{c.text}</span>
  const all = () => { setAnchor(undefined); void refreshCell(grid.id, c.problems) }
  return (
    <span className="cleanup warning"><AlertTriangle size={14} />
      <button type="button" className="cleanup-open" data-hint={t('Which cells, and why')} onClick={(e) => setAnchor(anchor ? undefined : takeAnchor(e))}>{c.text}</button><LinkButton onClick={all}>{t('Generate again')}</LinkButton>
      {anchor && (
        <Popover anchor={anchor} onClose={() => setAnchor(undefined)} width={420} className="problems" name={t('Cells to check')}>
          <div>
            {c.problems.slice(0, MAX_ROWS).map((s) => (
              <div key={s.column + s.row}><span><b>{s.name}</b><small>{s.reason}</small></span><LinkButton name={t('{name}: generate again', { name: s.name })} onClick={() => { setAnchor(undefined); void refreshCell(grid.id, [s]) }}>{t('Generate again')}</LinkButton></div>
            ))}
          </div>
          <footer className="popover-footer"><span>{tn(c.problems.length, '{n} cell', '{n} cells')}</span><Button kind="main" onClick={all}>{t('Generate all again')}</Button></footer>
        </Popover>
      )}
    </span>
  )
}
