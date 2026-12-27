import type { Diff } from '../api/types'
import { tn } from '../i18n'

/** Keeps only the changed part of a long prompt: the common start and end are cut. */
export function shortDiff(old: string, fresh: string, margin = 24): [string, string] {
  if (old.length + fresh.length < 90) return [old, fresh]
  let press = 0
  while (press < Math.min(old.length, fresh.length) && old[press] === fresh[press]) press++
  let last = 0
  while (last < Math.min(old.length, fresh.length) - press && old.at(-1 - last) === fresh.at(-1 - last)) last++
  const first = Math.max(0, press - margin)
  const cut = (s: string) => `${first ? '…' : ''}${s.slice(first, s.length - Math.max(0, last - margin))}${last > margin ? '…' : ''}`
  return [cut(old), cut(fresh)]
}

export function DiffRows({ diffs, max = 4 }: { diffs: Diff[]; max?: number }) {
  return (
    <>
      {diffs.slice(0, max).map((f, i) => {
        const [old, fresh] = shortDiff(f.old, f.new)
        return <span key={i} className="diff"><b>{f.field}</b> {old && <del>{old}</del>}{old && fresh && ' → '}{fresh && <ins>{fresh}</ins>}</span>
      })}
      {diffs.length > max && <small>{tn(diffs.length - max, 'and {n} more change', 'and {n} more changes')}</small>}
    </>
  )
}
