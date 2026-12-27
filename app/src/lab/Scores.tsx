import type { Scores, SetScore, ColumnInfo } from '../api/types'
import { t } from '../i18n'
import { number } from '../shared/format'

export const GROUPS = [['fidelity', t('Fidelity')], ['flexibility', t('Flexibility')], ['overfit', t('Overfit')]] as const
export const scoreText = (p: SetScore) => p.shows ? `${number(p.score, 1)}/${p.shows}` : ''

export const ScoreBar = ({ score, max }: { score: SetScore; max: number }) => (
  <span className="score"><i><u style={{ transform: `scaleX(${score.score / Math.max(1, max)})` }} /></i><em>{scoreText(score) || '0'}</em></span>
)

/** Result of the blind comparison: total and group scores, most chosen first. */
export function ScoreTable({ scores, columns }: { scores: Scores; columns: ColumnInfo[] }) {
  const max = Math.max(...scores.columns.map((s) => s.total.score))
  const groups = GROUPS.filter(([k]) => scores.columns.some((s) => s[k].shows))
  return (
    <div className="scores" role="table">
      <div role="row"><span /><small>{t('Total')}</small>{groups.map(([k, name]) => <small key={k}>{name}</small>)}</div>
      {scores.columns.map((s) => {
        const c = columns.find((x) => x.key === s.key)
        return <div key={s.key} role="row"><b title={c?.detail}>{c?.label ?? t('Removed column')}</b><ScoreBar score={s.total} max={max} />{groups.map(([k]) => <em key={k}>{scoreText(s[k])}</em>)}</div>
      })}
    </div>
  )
}
