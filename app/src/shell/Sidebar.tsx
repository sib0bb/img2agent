import { Images, Layers2, PanelLeft, Search } from 'lucide-react'
import type { Character } from '../api/types'
import { api } from '../api/client'
import { goToArea, useUi } from '../state/ui'
import { activeVariant, findCharacter, useCharacters } from '../state/characters'
import { useCharacterScreen, openCharacter } from '../state/characterScreen'
import { attempt } from '../state/notification'
import { useEngine } from '../state/engine'
import { openTraining, useLab } from '../lab/state'
import { generateWithCharacter, useStudio } from '../state/studio'
import { characterMenu } from '../characters/operations'
import { cx } from '../shared/format'
import { Button } from '../shared/Controls'
import { openMenu } from '../shared/Layer'
import { FIELDS } from './areas'
import { ComfyStatusRow } from './ComfyStatus'
import { JobCard } from './Queue'
import { t, tn } from '../i18n'

const LAST_COUNT = 5

/** Opens the character on the Characters screen; elsewhere it goes to Studio with that character. */
function CharacterRow({ k }: { k: Character }) {
  const variant = useCharacters((s) => activeVariant(k, s.currentVariant))
  const field = useUi((s) => s.field)
  const inStudio = useStudio((s) => s.characterId === k.id)
  const inList = useCharacterScreen((s) => s.selected.length === 1 && s.selected[0] === k.id)
  const active = field === 'studio' ? inStudio : field === 'characters' && inList
  return (
    <button type="button" className={cx('nav thin', active && 'selected')} onClick={() => field === 'characters' ? openCharacter(k.id) : generateWithCharacter(k.id)} onContextMenu={(e) => openMenu(e, characterMenu(k))}>
      <span>{k.name}</span>{variant.name !== 'Base' && <em>{variant.name}</em>}
    </button>
  )
}

const openFolder = (place: 'output' | 'lora') => void attempt(() => api('POST /show-in-folder', { body: { place } }))

export function Sidebar() {
  const field = useUi((s) => s.field)
  const wide = useUi((s) => s.sidebarWide)
  const list = useCharacters((s) => s.list)
  const lasts = useCharacters((s) => s.lasts)
  const trainings = useEngine((s) => s.trainings)
  const currentTraining = useLab((s) => s.training)
  const mode = useLab((s) => s.mode)
  const favorites = list?.filter((k) => k.favorite) ?? []
  const last = lasts.flatMap((id) => findCharacter(list, id) ?? []).filter((k) => !k.favorite).slice(0, LAST_COUNT)
  return (
    <aside className="sidebar">
      <div className="sidebar-top drag">
        <Button icon={PanelLeft} hint={wide ? t('Collapse sidebar') : t('Expand sidebar')} shortcut="Ctrl B" onClick={() => useUi.setState({ sidebarWide: !wide })} />
        {wide && <button type="button" className="find" onClick={() => useUi.setState({ palette: true })}><Search size={15} /><span>{t('Find')}</span><kbd>Ctrl K</kbd></button>}
      </div>
      <nav aria-label={t('Areas')}>
        {FIELDS.map(({ field: a, name, icon: Icon }, i) => (
          <button key={a} type="button" className={cx('nav', field === a && 'active')} aria-current={field === a ? 'page' : undefined} aria-label={name}
            data-hint={wide ? undefined : name} data-shortcut={wide ? undefined : `Ctrl ${i + 1}`} onClick={() => goToArea(a)}><Icon size={17} strokeWidth={1.75} /><span>{name}</span></button>
        ))}
      </nav>
      <div className="sidebar-list">
        {wide && (
          <>
            {trainings.length > 0 && <h4>{t('Trainings')}</h4>}
            {trainings.map((e) => (
              <button key={e.id} type="button" className={cx('nav thin', field === 'lab' && mode === 'epoch' && currentTraining === e.id && 'selected')} onClick={() => openTraining(e.id)}>
                <span>{e.name}</span>{e.new > 0 && <i className="dot" role="img" aria-label={t('New epochs')} data-hint={tn(e.new, '{n} new epoch', '{n} new epochs')} />}
              </button>
            ))}
            {favorites.length > 0 && <h4>{t('Favorites')}</h4>}
            {favorites.map((k) => <CharacterRow key={k.id} k={k} />)}
            {last.length > 0 && <h4>{t('Recent')}</h4>}
            {last.map((k) => <CharacterRow key={k.id} k={k} />)}
          </>
        )}
      </div>
      <div className="sidebar-folders">
        <Button icon={Images} hint={t('Open output folder')} name={t('Open output folder')} onClick={() => openFolder('output')}>{wide && t('Outputs')}</Button>
        <Button icon={Layers2} hint={t('Open LoRA folder')} name={t('Open LoRA folder')} onClick={() => openFolder('lora')}>{wide && t('LoRAs')}</Button>
      </div>
      <ComfyStatusRow narrow={!wide} />
      <JobCard narrow={!wide} />
    </aside>
  )
}
