// Setting rows: changes are saved at once; an invalid value stays in the field and the reason is shown.
import { useState } from 'react'
import type { Settings } from '../api/types'
import { writeSetting, useEngine } from '../state/engine'
import { notifyError, attempt } from '../state/notification'
import { Switch, Row, NumberField } from '../shared/Controls'
import { useInstantText } from '../shared/hooks'
import { t } from '../i18n'

type Fields<T> = { [K in keyof Settings]: Settings[K] extends T ? K : never }[keyof Settings]

export function SettingKey({ field, name, note }: { field: Fields<boolean>; name: string; note?: string }) {
  const value = useEngine((s) => s.settings?.[field])
  return <Row name={name} note={note}><Switch label={name} open={!!value} disabled={value === undefined} onChange={(v) => void attempt(() => writeSetting({ [field]: v }))} /></Row>
}

export function SettingCount({ field, name, note, min, max, step }: { field: Fields<number>; name: string; note?: string; min: number; max: number; step?: number }) {
  const value = useEngine((s) => s.settings?.[field])
  return <Row name={name} note={note}><NumberField label={name} min={min} max={max} step={step} value={value} onChange={(v) => v !== undefined && void writeSetting({ [field]: Math.round(v) }).catch(notifyError)} /></Row>
}

/** children: drawn to the right of the field, with its current text */
export function SettingText({ field, name, note, placeholder, children }: { field: Fields<string>; name: string; note?: string; placeholder?: string; children?: (text: string) => React.ReactNode }) {
  const value = useEngine((s) => s.settings?.[field]) ?? ''
  const a = useInstantText(`setting:${field}`, value, (v) => writeSetting({ [field]: v.trim() }), { onLeave: true, singleRow: name })
  return (
    <Row name={name} note={note}>
      <input className="field text" aria-label={name} value={a.text} placeholder={placeholder} spellCheck={false} onChange={(e) => a.write(e.target.value)} onBlur={() => void a.process()}
        onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') { e.stopPropagation(); a.cancel() } }} />{children?.(a.text)}
    </Row>
  )
}

/** Test button: the result is one row below it. */
export function useTest(test: () => Promise<{ ok: boolean; text: string }>) {
  const [result, setResult] = useState<{ ok: boolean; text: string } | 'running'>()
  return {
    result, delete: () => setResult(undefined),
    async start() { setResult('running'); setResult(await test().catch((h: unknown) => ({ ok: false, text: h instanceof Error ? h.message : String(h) }))) },
  }
}
export function TestResult({ result }: { result: ReturnType<typeof useTest>['result'] }) {
  if (!result) return null
  if (result === 'running') return <Row name={t('Result')}><span className="value">{t('Testing')}</span></Row>
  return <Row name={t('Result')}><span className={result.ok ? 'status-mark good' : 'status-mark bad'} title={result.text}><i />{result.text}</span></Row>
}
