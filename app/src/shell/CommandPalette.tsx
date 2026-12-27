import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import { FlaskConical, FolderOpen, Moon, PanelRight, Play, Power, Redo2, RotateCw, Search, Square, Undo2, type LucideIcon } from 'lucide-react'
import { api } from '../api/client'
import type { Character } from '../api/types'
import { SETTING_SECTIONS, SETTING_COMMANDS } from '../settings/sections'
import { goToArea, goToSetting, openInspector, changeTheme, useUi } from '../state/ui'
import { attempt } from '../state/notification'
import { stopRunning, resumeQueue, useJobs } from '../state/jobs'
import { openCharacter, isFaulty } from '../state/characterScreen'
import { activeVariant, repairFiles, undo, findCharacter, useCharacters, redo } from '../state/characters'
import { startComfy, useEngine } from '../state/engine'
import { generateWithCharacter, generate } from '../state/studio'
import { openTraining } from '../lab/state'
import { cx, matches } from '../shared/format'
import { restoreFocus } from '../shared/focus'
import { searchCharacter } from '../shared/characterSearch'
import { FIELDS } from './areas'
import { t } from '../i18n'

interface Command { id: string; group: Group; name: string; extra?: string; shortcut?: string; icon?: LucideIcon; run: () => void; second?: () => void }

type Group = 'actions' | 'trainings' | 'settings' | 'recent' | 'characters'
const GROUPS: Record<Group, string> = { actions: t('Actions'), trainings: t('Trainings'), settings: t('Settings'), recent: t('Recent'), characters: t('Characters') }

const MAX_CHARACTERS = 8

function operations(): Command[] {
  const { status, comfy, trainings } = useEngine.getState()
  const { queue } = useJobs.getState()
  const { field } = useUi.getState()
  const operation = (id: string, name: string, icon: LucideIcon, run: () => void, shortcut?: string, extra?: string): Command => ({ id, group: 'actions', name, icon, run, shortcut, extra })
  return [
    operation('generate', t('Generate'), Play, () => { goToArea('studio'); void generate() }, 'Ctrl Enter'),
    ...(queue.running ? [operation('stop', t('Stop generating'), Square, () => void stopRunning(), 'Ctrl .')] : []),
    ...(queue.paused ? [operation('resume', t('Resume paused jobs'), Play, () => void resumeQueue())] : []),
    ...(comfy.status === 'closed' ? [operation('comfy', t('Start ComfyUI'), Power, () => void startComfy())] : []),
    ...(status?.undo ? [operation('undo', t('Undo'), Undo2, () => void undo(), 'Ctrl Z', status.undo)] : []),
    ...(status?.redo ? [operation('redo', t('Redo'), Redo2, () => void redo(), 'Ctrl Shift Z', status.redo)] : []),
    ...FIELDS.map((a, i) => operation(`field-${a.field}`, t('Go to {area}', { area: a.name }), a.icon, () => goToArea(a.field), `Ctrl ${i + 1}`)),
    ...(FIELDS.find((a) => a.field === field)?.inspector ? [operation('inspector', t('Open or close the inspector'), PanelRight, () => openInspector(field), 'Ctrl I')] : []),
    ...(useCharacters.getState().list?.some(isFaulty) ? [operation('repair', t('Repair moved LoRA files'), RotateCw, () => void repairFiles())] : []),
    operation('output', t('Open output folder'), FolderOpen, () => void attempt(() => api('POST /show-in-folder', { body: { place: 'output' } }))),
    operation('lora', t('Open LoRA folder'), FolderOpen, () => void attempt(() => api('POST /show-in-folder', { body: { place: 'lora' } }))),
    operation('theme', t('Switch between light and dark'), Moon, changeTheme),
    ...trainings.map((e): Command => ({ id: `training-${e.id}`, group: 'trainings', name: e.name, extra: t('Epoch test'), icon: FlaskConical, run: () => openTraining(e.id) })),
    ...SETTING_SECTIONS.map((b): Command => ({ id: `setting-${b.section}`, group: 'settings', name: b.name, icon: b.icon, run: () => goToSetting(b.section) })),
    ...SETTING_COMMANDS.map(([name, section]): Command => ({ id: `setting-${name}`, group: 'settings', name, icon: SETTING_SECTIONS.find((b) => b.section === section)!.icon, run: () => goToSetting(section) })),
  ]
}

function characterCommand(k: Character, group: Group): Command {
  const variant = activeVariant(k, useCharacters.getState().currentVariant)
  return { id: k.id, group, name: k.name, extra: [k.series, k.variants.length > 1 && variant.name].filter(Boolean).join(', '), run: () => generateWithCharacter(k.id), second: () => openCharacter(k.id) }
}

export function CommandPalette() {
  return useUi((s) => s.palette) ? <Palette /> : null
}

function Palette() {
  const [query, setQuery] = useState('')
  const [cursor, setCursor] = useState(0)
  const list = useCharacters((s) => s.list)
  const lasts = useCharacters((s) => s.lasts)
  const body = useRef<HTMLDivElement>(null)
  const field = useRef<HTMLInputElement>(null)
  const close = () => useUi.setState({ palette: false })
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    field.current?.focus()
    return () => restoreFocus(previous)
  }, [])
  const commands = useMemo(() => {
    const all = operations()
    if (!query.trim()) return [...lasts.slice(0, 5).flatMap((id) => findCharacter(list, id) ?? []).map((k) => characterCommand(k, 'recent')), ...all.filter((k) => k.group === 'actions')]
    return [...searchCharacter(list ?? [], query).slice(0, MAX_CHARACTERS).map((k) => characterCommand(k, 'characters')), ...all.filter((k) => matches(query, k.name, GROUPS[k.group]))]
  }, [query, list, lasts])
  useEffect(() => { body.current?.querySelector('.cursor')?.scrollIntoView({ block: 'nearest' }) }, [cursor])

  function run(k: Command | undefined, second = false) {
    if (!k) return
    close()
    ;(second && k.second || k.run)()
  }
  function onKey(e: KeyboardEvent) {
    const direction = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[e.key]
    if (direction) setCursor((i) => Math.max(0, Math.min(commands.length - 1, i + direction)))
    else if (e.key === 'Enter') run(commands[cursor], e.shiftKey)
    else if (e.key === 'Escape') close()
    else if (e.key !== 'Tab') return
    e.preventDefault()
    e.stopPropagation()
  }
  return createPortal(
    <div className="backdrop palette-backdrop" onPointerDown={(e) => e.target === e.currentTarget && close()}>
      <div className="layer palette" role="dialog" aria-label={t('Command palette')}>
        <label className="search large"><Search size={18} /><input ref={field} value={query} placeholder={t('Character, action or setting')} onKeyDown={onKey} onChange={(e) => { setQuery(e.target.value); setCursor(0) }} /></label>
        <div className="palette-list" ref={body}>
          {commands.map((k, i) => (
            <div key={k.id}>
              {commands[i - 1]?.group !== k.group && <h4>{GROUPS[k.group]}</h4>}
              <button type="button" tabIndex={-1} className={cx(i === cursor && 'cursor')} onMouseMove={() => i !== cursor && setCursor(i)} onClick={() => run(k)}>
                {k.icon && <k.icon size={16} strokeWidth={1.75} />}<span>{k.name}</span>{k.extra && <small>{k.extra}</small>}
                {k.shortcut && <kbd>{k.shortcut}</kbd>}{k.second && i === cursor && <small className="at-right">{t('Shift Enter: open character')}</small>}
              </button>
            </div>
          ))}
          {!commands.length && <p className="empty">{t('Nothing found for “{query}”', { query })}</p>}
        </div>
      </div>
    </div>, document.body)
}
