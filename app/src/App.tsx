import { Component, useEffect, type ErrorInfo, type ReactNode } from 'react'
import { shell } from './api/shell'
import { Settings } from './settings/Settings'
import { useUi, type Field } from './state/ui'
import { useEngine } from './state/engine'
import { Gallery } from './gallery/Gallery'
import { TitleBar } from './shell/TitleBar'
import { Sidebar } from './shell/Sidebar'
import { CommandPalette } from './shell/CommandPalette'
import { QueueLayer } from './shell/Queue'
import { useShortcuts } from './shell/shortcuts'
import { Characters } from './characters/Characters'
import { NewCharacterButton } from './characters/NewCharacter'
import { ModeSelection, Lab, GridActions } from './lab/Lab'
import { cx } from './shared/format'
import { Button } from './shared/Controls'
import { HintLayer, MenuLayer, ApprovalLayer } from './shared/Layer'
import { Studio } from './studio/Studio'
import { t } from './i18n'

const SCREENS: Record<Field, () => ReactNode> = { studio: Studio, characters: Characters, lab: Lab, gallery: Gallery, settings: Settings }

/** An error in one screen must not take down the others. */
class ErrorBoundary extends Component<{ children: ReactNode }, { error?: Error }> {
  state: { error?: Error } = {}
  static getDerivedStateFromError(error: Error) { return { error } }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error(error, info.componentStack) }
  render() {
    if (!this.state.error) return this.props.children
    return <div className="empty full-size"><p>{t('Something went wrong on this screen')}</p><small>{this.state.error.message}</small><Button onClick={() => this.setState({ error: undefined })}>{t('Try again')}</Button></div>
  }
}

export function App() {
  const field = useUi((s) => s.field)
  const wide = useUi((s) => s.sidebarWide)
  const viewer = useUi((s) => s.viewer)
  const closing = useEngine((s) => s.closing)
  useShortcuts()
  useEffect(() => { requestAnimationFrame(() => requestAnimationFrame(() => shell.ready())) }, [])
  const Screen = SCREENS[field]
  return (
    <>
      <div className={cx('app', !wide && 'narrow')} inert={viewer}>
        <Sidebar />
        <div className="page" tabIndex={-1}><TitleBar left={field === 'lab' && <ModeSelection />}>{field === 'characters' && <NewCharacterButton />}{field === 'lab' && <GridActions />}</TitleBar><ErrorBoundary key={field}><Screen /></ErrorBoundary></div>
      </div>
      <QueueLayer /><CommandPalette /><MenuLayer /><ApprovalLayer /><HintLayer />{closing && <div className="closing" role="status"><span>{t('Closing')}</span></div>}
    </>
  )
}
