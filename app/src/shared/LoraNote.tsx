// The .txt note next to a LoRA. "LABEL: tags" lines can be added to the prompt; addresses open in the browser.
import { ExternalLink, Plus } from 'lucide-react'
import { shell } from '../api/shell'
import { fileName } from './format'
import { LinkButton, Button } from './Controls'
import { useLora } from './hooks'
import { t } from '../i18n'

export interface NoteRow { label: string; text: string; address?: string }

/** A short part before the first colon is the label. Addresses and tag weights (large:1.2) are not labels. */
export function noteRows(note: string): NoteRow[] {
  return note.split('\n').map((s) => s.trim()).filter(Boolean).map((s) => {
    if (/^https?:\/\/\S+$/i.test(s)) return { label: '', text: s, address: s }
    const e = /^([^:,()]{2,28}):\s+(.+)$/.exec(s)
    return e ? { label: e[1], text: e[2], ...(/^https?:\/\/\S+$/i.test(e[2]) ? { address: e[2] } : {}) } : { label: '', text: s }
  })
}

export function LoraNote({ name, onAdd }: { name: string; onAdd?: (tags: string) => void }) {
  const detail = useLora(name)
  const note = detail?.note.trim()
  return (
    <div className="lora-note">
      <header><b title={name}>{fileName(name).name}</b>{detail?.link && <LinkButton onClick={() => shell.openOutside(detail.link)}>{t('Page')} <ExternalLink size={12} /></LinkButton>}</header>
      {detail && !note && <small>{t('No note')}</small>}
      {note && noteRows(note).filter((s) => s.address !== detail!.link).map((s, i) => (
        <div key={i} className="note-row">
          <p>{s.label && <small>{s.label}</small>}{s.address ? <LinkButton onClick={() => shell.openOutside(s.address!)}>{s.address}</LinkButton> : s.text}</p>
          {onAdd && s.label && !s.address && <Button icon={Plus} hint={t('Add to prompt')} onClick={() => onAdd(s.text)} />}
        </div>
      ))}
    </div>
  )
}
