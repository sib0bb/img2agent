import { AlertTriangle, Check, Minus } from 'lucide-react'
import type { SetupItem } from '../api/types'
import { readSetup, setupFix, useSetup, useSetupReading } from '../state/setup'
import { useEngine } from '../state/engine'
import { cx } from '../shared/format'
import { Button } from '../shared/Controls'
import { t } from '../i18n'

const STATES: Record<SetupItem['state'], { name: string; icon: typeof Check }> = {
  ok: { name: t('Ready'), icon: Check }, missing: { name: t('Missing'), icon: AlertTriangle },
  optional: { name: t('Optional'), icon: Minus }, unknown: { name: t('Not checked'), icon: Minus },
}

/** What is ready and what is missing to generate; each open item has the button that fixes it. */
export function SetupCheck() {
  const setup = useSetup((s) => s.setup)
  const reading = useSetup((s) => s.reading)
  const starting = useEngine((s) => s.comfy.status === 'starting')
  useSetupReading()
  if (!setup) return null
  return (
    <>
      <div className="setup-title"><h3>{t('Check setup')}</h3><Button disabled={reading} onClick={() => void readSetup()}>{t('Check again')}</Button></div>
      <ul className="box" aria-label={t('Check setup')}>
        {setup.items.map((i) => {
          const { name, icon: Icon } = STATES[i.state]
          const fix = starting && i.id === 'comfy' ? undefined : setupFix(i)
          return (
            <li key={i.id} className={cx('setup-row', i.state)} data-setup={i.id}>
              <i role="img" aria-label={name} data-hint={name}><Icon size={15} strokeWidth={2} /></i>
              <div><span>{i.title}</span><small title={i.state === 'ok' ? i.detail : undefined}>{i.detail}</small></div>
              {fix && <Button kind={i.state === 'missing' && i.id === 'comfy' ? 'main' : undefined} onClick={fix.run}>{fix.name}</Button>}
            </li>
          )
        })}
      </ul>
    </>
  )
}
