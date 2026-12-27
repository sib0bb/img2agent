// Dry run: final prompts, warnings and time. Uses the same plan as the real generation.
import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, Copy } from 'lucide-react'
import { ApiError } from '../api/client'
import type { PlanSummary } from '../api/types'
import { readPlan, generate, useStudio } from '../state/studio'
import { copy } from '../image/Actions'
import { durationText } from '../shared/format'
import { Button } from '../shared/Controls'
import { Popover, type Anchor } from '../shared/Layer'
import { t, tn } from '../i18n'

const MAX_ROWS = 60

export function PlanPopover({ anchor, onClose }: { anchor: Anchor; onClose: () => void }) {
  const [result, setResult] = useState<PlanSummary | ApiError>()
  // The preview follows the form: settings can change in the inspector while this is open.
  const { prompt, rows, count, custom, extras, characterId } = useStudio()
  const form = useMemo(() => ({ prompt, rows, count, custom, extras, characterId }), [prompt, rows, count, custom, extras, characterId])
  useEffect(() => {
    const stop = new AbortController()
    void readPlan(stop.signal).then((s) => { if (!stop.signal.aborted) setResult(s) })
    return () => stop.abort()
  }, [form])
  const error = result instanceof ApiError ? result : undefined
  const plan = result instanceof ApiError ? undefined : result
  const multi = new Set(plan?.rows.map((s) => s.character)).size > 1
  // Repeats of the same text (count) are shown as one row.
  const groups = Map.groupBy(plan?.rows ?? [], (s) => `${s.character}\n${s.final_prompt}`)
  return (
    <Popover anchor={anchor} onClose={onClose} width={460} className="plan" name={t('Generation preview')}>
      {error && <p className="warning-text" role="alert">{error.message} {error.hint}</p>}
      {plan && (
        <>
          <header><b>{tn(plan.total, '{n} image', '{n} images')}</b><span>{t('about {time}', { time: durationText(plan.estimated_seconds) })}</span></header>
          {plan.notes.map((n) => <p key={n} className="row-warning"><AlertTriangle size={14} /><span>{n}</span></p>)}
          <div className="plan-list">
            {[...groups.values()].slice(0, MAX_ROWS).map((g) => (
              <article key={g[0].no}>
                <header>{multi && <b>{g[0].character}</b>}<small>{[g.length > 1 && tn(g.length, '{n} image', '{n} images'), g[0].seed !== null ? t('Seed {seed}', { seed: g.map((s) => s.seed).join(', ') }) : t('Random seed')].filter(Boolean).join(', ')}</small>
                  <Button icon={Copy} hint={t('Copy')} onClick={() => void copy(g[0].final_prompt, t('Prompt'))} /></header>
                <p>{g[0].final_prompt}</p>
                {g[0].dropped.length > 0 && <small>{t('Repeated tags left out: {tags}', { tags: g[0].dropped.join(', ') })}</small>}
              </article>
            ))}
            {groups.size > MAX_ROWS && <small>{tn(groups.size - MAX_ROWS, 'and {n} more prompt', 'and {n} more prompts')}</small>}
            {plan.negatives.map((n) => <article key={n}><header><small>{t('Negative prompt')}</small></header><p>{n}</p></article>)}
          </div>
          <Button kind="main" className="full" onClick={() => { onClose(); void generate() }}>{t('Generate')}</Button>
        </>
      )}
      {!result && <p className="empty">{t('Getting ready')}</p>}
    </Popover>
  )
}
