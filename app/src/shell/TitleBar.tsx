import type { ReactNode } from 'react'
import { PanelRight, X } from 'lucide-react'
import { openInspector, useUi } from '../state/ui'
import { closeMessage, useNotification } from '../state/notification'
import { useEngine } from '../state/engine'
import { shell } from '../api/shell'
import { cx } from '../shared/format'
import { LinkButton, Button } from '../shared/Controls'
import { FIELDS } from './areas'
import { t } from '../i18n'

/** All messages appear here, covering nothing. A lost engine comes before any other message. */
function MessagePlace() {
  const message = useNotification((s) => s.message)
  const engine = useEngine((s) => s.engine)
  if (engine.status === 'waiting') return <div className="message" role="status"><div><span>{t('Finishing the backup of the last session')}</span></div></div>
  if (engine.status === 'connection_lost') return <div className="message" role="status"><div className="error"><span>{t('Connection lost, reconnecting')}</span>{engine.message && <small title={engine.message}>{engine.message}</small>}</div></div>
  if (engine.status === 'error') {
    return (
      <div className="message" role="alert">
        <div className="error"><span>{engine.message}</span><small title={engine.hint}>{engine.hint}</small></div>
        <LinkButton onClick={() => shell.tryEngine()}>{t('Try again')}</LinkButton><LinkButton onClick={() => shell.showLog()}>{t('Show log')}</LinkButton>
      </div>
    )
  }
  return (
    <div className="message" role={message?.error ? 'alert' : 'status'}>
      {message && (
        <>
          <div key={message.no} className={cx(message.error && 'error')} title={[message.text, message.hint].filter(Boolean).join('\n')}><span>{message.text}</span>{message.hint && <small>{message.hint}</small>}</div>
          {message.action && <LinkButton onClick={() => { closeMessage(); message.action!.run() }}>{message.action.name}</LinkButton>}
          {message.error && <Button icon={X} hint={t('Close')} onClick={() => closeMessage()} />}
        </>
      )}
    </div>
  )
}

export function TitleBar({ children, left }: { children?: ReactNode; left?: ReactNode }) {
  const field = useUi((s) => s.field)
  const inspector = useUi((s) => !!s.inspector[s.field])
  const info = FIELDS.find((a) => a.field === field)!
  return (
    <header className="title drag">
      <h1>{info.name}</h1>{left}<MessagePlace />{children}
      {info.inspector && <Button icon={PanelRight} hint={inspector ? t('Close inspector') : t('Open inspector')} shortcut="Ctrl I" active={inspector} onClick={() => openInspector(field)} />}
    </header>
  )
}
