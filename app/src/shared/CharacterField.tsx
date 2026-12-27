// Character text fields that save as you type.
import { cx } from './format'
import { LinkButton } from './Controls'
import { useInstantText } from './hooks'
import { PromptField } from './PromptField'
import { t } from '../i18n'

type Field = ReturnType<typeof useInstantText>

/** When the field differs from the saved text: why, and what to do. Otherwise nothing. */
export function RecordStatus({ a }: { a: Field }) {
  if (a.conflict) return <small className="record-status" role="status">{t('This text from the last session was not saved, and the field has changed since.')} <LinkButton onClick={() => void a.process(true)}>{t('Save my text')}</LinkButton> <LinkButton onClick={a.cancel}>{t('Show the saved text')}</LinkButton></small>
  if (a.error) return <small className="error-text">{a.error} {t('Your text is still here but not saved yet.')}</small>
  return a.delayed ? <small className="record-status" role="status">{t('Not saved yet')}</small> : null
}

interface Props { storeKey: string; saved: string; save: (text: string) => Promise<unknown>; label: string }

/** Once typing starts, Ctrl+Z undoes the typing first (shortcuts.ts). */
const markTyping = {
  onInput: (e: { target: EventTarget }) => { (e.target as HTMLElement).dataset.written = '' },
  onFocus: (e: { target: EventTarget }) => { delete (e.target as HTMLElement).dataset.written },
}

export function CharacterText({ storeKey, saved, save, label, row = 4 }: Props & { row?: number }) {
  const a = useInstantText(storeKey, saved, save)
  return (
    <label className={cx('labeled', a.error && 'failed')} {...markTyping}>{label}
      <PromptField className="field" row={row} aria-label={label} data-history="" value={a.text} onChange={a.write} onBlur={() => void a.process()} />
      <RecordStatus a={a} />
    </label>
  )
}

/** Single line, such as a name: saved with Enter or on leaving the field, Esc cancels. */
export function CharacterName({ storeKey, saved, save, label, className }: Props & { className?: string }) {
  const a = useInstantText(storeKey, saved, save, { onLeave: true, singleRow: label })
  return (
    <input className={cx(className ?? 'field', a.error && 'failed')} aria-label={label} title={a.error || (a.text.length > 24 ? a.text : undefined)} spellCheck={false} data-history="" value={a.text} {...markTyping}
      onChange={(e) => a.write(e.target.value)} onBlur={() => void a.process()}
      onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') { e.stopPropagation(); a.cancel(); } }} />
  )
}
