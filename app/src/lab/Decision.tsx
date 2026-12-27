// Decision: scores, notes, finalists, the winner and its release.
import { useEffect, useState } from 'react'
import { ArrowRight, Copy, Flag, FolderOpen, Play, Plus, RotateCw, Trophy, X } from 'lucide-react'
import { api, ApiError } from '../api/client'
import type { EpochSetup, EpochProject, LoraList, ColumnInfo, ColumnScore, Release as ReleaseInfo } from '../api/types'
import { notify, attempt, notifyError } from '../state/notification'
import { openCharacter } from '../state/characterScreen'
import { findCharacter, useCharacters } from '../state/characters'
import { useEngine } from '../state/engine'
import { t, tn } from '../i18n'
import { copy } from '../image/Actions'
import { guessFromName } from '../characters/NewCharacter'
import { cx, number } from '../shared/format'
import { LinkButton, Button, List, Row, NumberField } from '../shared/Controls'
import { useInstantText } from '../shared/hooks'
import { askApproval } from '../shared/Layer'
import { changeMark, setMark, readProject, writeProject, generateGrid } from './state'
import { openBlind } from './Blind'
import { refreshCell, applyColumn } from './menus'
import { GROUPS, ScoreBar, scoreText } from './Scores'
import { CleanupRow } from './Cleanup'
import { guessFolder, normalPath, releaseCharacter, suggestedName } from './releaseName'

const FINAL_SEED = 2
const ORDER = { finalist: 0, candidate: 1, eliminated: 2 }

function NoteField({ grid, c }: { grid: string; c: ColumnInfo }) {
  const a = useInstantText(`note:${grid}:${c.key}`, c.note, (note) => setMark(grid, c.key, { note }, true), { singleRow: t('Note for {name}', { name: c.label }) })
  return <input className="field" aria-label={t('Note for {name}', { name: c.label })} placeholder={t('Note')} value={a.text} onChange={(e) => a.write(e.target.value)} onBlur={() => void a.process()} />
}

async function selectWinner(p: EpochProject, key: string): Promise<void> {
  await attempt(() => api('POST /epoch/{project}/winner', { path: { project: p.id }, body: { key } }))
  await readProject(p.id)
}

export function Decision({ p }: { p: EpochProject }) {
  const grid = p.grid.id
  const columns = p.grid.columns.filter((c) => !c.reference)
  const score = new Map<string, ColumnScore>(p.scores.columns.map((s) => [s.key, s]))
  const max = Math.max(0, ...p.scores.columns.map((s) => s.total.score))
  const scored = p.scores.row > 0
  const sorted = [...columns].sort((a, b) => ORDER[a.status] - ORDER[b.status] || (score.get(b.key)?.total.score ?? 0) - (score.get(a.key)?.total.score ?? 0))
  const finalist = columns.filter((c) => c.status === 'finalist').length
  const winner = columns.find((c) => c.key === p.winner)
  const blindName = p.blind ? t('Continue blind comparison ({done}/{total})', { done: p.blind_completed, total: p.blind_total }) : scored ? t('Compare again') : t('Start blind comparison')
  return (
    <div className="decision"><div className="decision-inner">
      <section>
        <CleanupRow grid={p.grid} />
        <h3>{t('Epochs')}{scored && <small className={cx(p.scores.old_setup && 'warning-text')}>{p.scores.old_setup ? tn(p.scores.row, 'Scores of an earlier setup, {n} row', 'Scores of an earlier setup, {n} rows') : tn(p.scores.row, 'Blind comparison, {n} row', 'Blind comparison, {n} rows')}{p.scores.invalid > 0 && `. ${tn(p.scores.invalid, '{n} row changed since then and is not counted.', '{n} rows changed since then and are not counted.')}`}</small>}<LinkButton onClick={() => openBlind(p.id)}>{blindName}</LinkButton></h3>
        {scored && <div className="decision-head"><span /><small data-hint={t('Points won out of the rows compared')}>{t('Total')}</small>{GROUPS.map(([k, name]) => <small key={k}>{name}</small>)}</div>}
        {sorted.map((c) => {
          const s = score.get(c.key)
          return (
            <div key={c.key} className={cx('decision-row', c.status, c.key === p.winner && 'winner')}>
              <span className="decision-name" title={c.error || undefined}><b>{c.label}</b><small>{c.error || c.detail}</small></span>
              {scored && <>{s ? <ScoreBar score={s.total} max={max} /> : <span className="score" />}{GROUPS.map(([k]) => <em key={k}>{s && scoreText(s[k])}</em>)}</>}
              <NoteField key={c.key} grid={grid} c={c} />
              <Button icon={Flag} fullIcon={c.status === 'finalist'} active={c.status === 'finalist'} hint={t('Finalist')} name={t('{name}: finalist', { name: c.label })} onClick={() => changeMark(grid, c.key, 'finalist')} />
              <Button icon={X} active={c.status === 'eliminated'} hint={t('Eliminate')} name={t('{name}: eliminate', { name: c.label })} onClick={() => changeMark(grid, c.key, 'eliminated')} />
              <Button icon={Trophy} className="winner-select" active={c.key === p.winner} name={c.key === p.winner ? t('{name}: winner', { name: c.label }) : t('{name}: choose as winner', { name: c.label })} onClick={() => void selectWinner(p, c.key === p.winner ? '' : c.key)}>{c.key === p.winner ? t('Winner') : t('Choose')}</Button>
            </div>
          )
        })}
        {p.final ? <div className="decision-footer"><span>{tn(p.final_seed, 'Final round: finalists only, with {n} extra seed', 'Final round: finalists only, with {n} extra seeds')}</span><LinkButton onClick={() => void writeProject(p.id, { final: false })}>{t('Leave the final round')}</LinkButton><Button onClick={() => void writeProject(p.id, { step: 3 })}>{t('Go to the grid')}<ArrowRight size={15} /></Button></div>
          : finalist > 1 && <div className="decision-footer"><span>{t('Try the {n} finalists again with the same prompts and two new seeds', { n: finalist })}</span><Button icon={Play} onClick={() => void writeProject(p.id, { final: true, final_seed: FINAL_SEED }).then((y) => { if (y) void generateGrid(grid) })}>{t('Start final round')}</Button></div>}
      </section>
      {winner ? <Release key={winner.key} p={p} c={winner} /> : <NoWinner p={p} />}
    </div></div>
  )
}

/** Why the chosen winner is not in the grid right now, and a one-click fix. */
function NoWinner({ p }: { p: EpochProject }) {
  if (!p.winner) return <p className="dim">{t('Choose a winner to prepare its release here.')}</p>
  const [, key, strength] = /^e:(.*)\|([^|]*)$/.exec(p.winner) ?? []
  const epoch = key?.split('|').at(-1)
  const write = (k: EpochSetup) => void writeProject(p.id, k)
  if (strength && !p.strengths.includes(Number(strength))) return <p className="dim">{t('The winner (epoch {epoch}) was chosen at strength {strength}, but the setup now only has {list}.', { epoch: epoch ?? '', strength: number(Number(strength)), list: p.strengths.map((g) => number(g)).join(', ') })} <LinkButton onClick={() => write({ strengths: [...p.strengths, Number(strength)].sort((a, b) => a - b) })}>{t('Add strength {strength}', { strength: number(Number(strength)) })}</LinkButton></p>
  if (p.final) return <p className="dim">{t('The winner (epoch {epoch}) is not a finalist, so the final round does not show it.', { epoch: epoch ?? '' })} <LinkButton onClick={() => write({ final: false })}>{t('Leave the final round')}</LinkButton></p>
  if (key?.startsWith(`${p.id}|`) && !p.epochs.includes(key)) return <p className="dim">{t('The winner (epoch {epoch}) is no longer selected in Setup.', { epoch: epoch ?? '' })} <LinkButton onClick={() => write({ epochs: [...p.epochs, key] })}>{t('Select it again')}</LinkButton></p>
  return <p className="dim">{t("The winner's training was removed from this test. Add it as a second training in Setup, or choose another winner.")}</p>
}

/** "power movie" → "power_movie_anima_v1" */
export const releaseName = (training: string, family: string) => `${guessFromName(training).toLocaleLowerCase('en').trim().replace(/\s+/g, '_') || 'lora'}_${family}_v1`

const NEW_FOLDER = '\n'

function Release({ p, c }: { p: EpochProject; c: ColumnInfo }) {
  const [name, setName] = useState(p.release || p.suggested_name || releaseName(p.name, p.family))
  const [loras, setLoras] = useState<LoraList>()
  const [selected, setSelected] = useState(p.release_lora ? p.release_lora.split('\\').slice(0, -1).join('\\') : undefined)
  const [newFolder, setNewFolder] = useState(false)
  const [writtenName, setWrittenName] = useState<string>()
  const settings = useEngine((s) => s.settings)
  useEffect(() => { void attempt(() => api('GET /loras')).then(setLoras) }, [])
  const temp = [settings?.training_folder, settings?.trial_folder].flatMap((k) => k ? [normalPath(k)] : [])
  const folders = (loras?.folders ?? []).map(([k]) => k).filter((k) => !/style/i.test(k) && !temp.some((g) => `${normalPath(k)}\\`.startsWith(`${g}\\`)))
  const folder = selected ?? guessFolder(name, (loras?.loras ?? []).map((l) => l.name), folders)
  const characterName = writtenName ?? releaseCharacter(name, (loras?.loras ?? []).map((l) => l.name))
  const [strength, setStrength] = useState(p.winner_strength ?? c.strength ?? 1)
  const [running, setRunning] = useState(false)
  const [conflict, setConflict] = useState<ApiError>()
  const [release, setRelease] = useState<ReleaseInfo>()
  const character = useCharacters((s) => findCharacter(s.list, p.character))
  const second = useEngine((s) => s.trainings.find((e) => e.id === c.training && e.id !== p.id))
  const trigger = String(release?.info.trigger ?? second?.trigger ?? p.trigger)
  const ready = !p.release_block && p.release && p.release === name.trim() && normalPath(p.release_lora) === normalPath(`${folder}\\${p.release}.safetensors`) && strength === p.winner_strength
  const suggestion = suggestedName(name.trim(), conflict?.hint ?? '')
  async function prepare(requested = name, overwrite = false) {
    const warnings = p.release_warnings ?? []
    if (warnings.length && !await askApproval({ title: t('Prepare {name} for release anyway?', { name: c.label }), text: warnings.join(' '), yes: t('Prepare anyway') })) return
    setRunning(true)
    setConflict(undefined)
    try {
      const y = await api('POST /release', { body: { project: p.id, name: requested.trim(), folder: folder.trim(), strength, overwrite, approved: true } })
      setRelease(y)
      setName(y.name)
      setNewFolder(false)
      if (y.updated) notify(t('{name} now uses this LoRA', { name: y.updated }))
      await readProject(p.id)
    } catch (h) {
      if (h instanceof ApiError && h.code === 'exists') setConflict(h)
      else notifyError(h)
    } finally { setRunning(false) }
  }
  return (
    <section className="release">
      <h3>{t('Prepare release')}<small>{c.training === p.id ? p.name : c.detail}, {c.label}</small></h3>
      <div className="box">
        <Row name={t('File name')}><input className="field" aria-label={t('File name')} spellCheck={false} value={name} onChange={(e) => { setName(e.target.value); setConflict(undefined) }} onKeyDown={(e) => { if (e.key === 'Enter' && name.trim() && folder.trim() && !ready) void prepare() }} /><span className="dim">.safetensors</span></Row>
        <Row name={t('LoRA folder')}>
          {newFolder ? <><input className="field" autoFocus aria-label={t('New folder name')} placeholder={t('New folder name')} spellCheck={false} value={folder} onChange={(e) => { setSelected(e.target.value); setConflict(undefined) }} /><Button icon={X} hint={t('Choose from the list')} onClick={() => { setNewFolder(false); setSelected(undefined) }} /></>
            : <List label={t('LoRA folder')} value={folder} options={[...(folder ? [] : [['', t('Choose')] as [string, string]]), ...(folder && !folders.includes(folder) ? [folder] : []), ...folders, [NEW_FOLDER, t('New folder…')]]}
              onChange={(v) => { setConflict(undefined); if (v === NEW_FOLDER) { setNewFolder(true); setSelected('') } else setSelected(v) }} />}
        </Row>
        {!character && <Row name={t('Character name')}><input className="field" aria-label={t('Name of the character to add')} spellCheck={false} value={characterName} onChange={(e) => setWrittenName(e.target.value)} /></Row>}
        <Row name={t('Recommended strength')}><NumberField label={t('Recommended strength')} step={0.05} min={0.05} max={2} value={strength} onChange={(v) => v && setStrength(v)} /></Row>
        <Row name={t('Trigger')}><span className="value">{trigger}</span><Button icon={Copy} hint={t('Copy')} onClick={() => void copy(trigger, t('Trigger'))} /></Row>
      </div>
      {p.release_block ? <p className="warning-text" role="alert">{p.release_block}</p> : (p.release_warnings?.length ?? 0) > 0 && <p className="warning-text" role="status">{p.release_warnings!.join(' ')}</p>}
      {conflict && <p className="warning-text" role="alert">{conflict.message} {suggestion && <LinkButton onClick={() => void prepare(suggestion)}>{t('Use the name “{name}”', { name: suggestion })}</LinkButton>} <LinkButton onClick={() => void prepare(name, true)}>{t('Replace it and keep the old file next to it')}</LinkButton></p>}
      <div className="release-footer">
        <span className="dim" role="status">{running ? t('Copying and verifying') : ready ? t('Ready: {path} in the LoRA folder, with a copy in the Releases folder', { path: p.release_lora }) : folder.trim() ? t('Copies the file to {folder} in the LoRA folder and to the Releases folder; the original stays in place', { folder: folder.trim() }) : t('Choose the LoRA folder to copy it to')}</span>
        {ready ? (
          <>
            <Button icon={FolderOpen} onClick={() => void attempt(() => api('POST /show-in-folder', { body: { place: 'release', name: p.release } }))}>{t('Show in folder')}</Button>
            {character ? <Button onClick={() => openCharacter(character.id)}>{t('Open {name}', { name: character.name })}</Button>
              : <Button kind="main" icon={Plus} onClick={() => void applyColumn(p.grid.id, c, { new: true, name: characterName.trim() || p.name, strength }).then(() => readProject(p.id))}>{t('Add as a character')}</Button>}
          </>
        ) : p.release_block ? <Button kind="main" icon={RotateCw} onClick={() => void refreshCell(p.grid.id, p.grid.rows.map((r) => ({ column: c.key, row: r.key })))}>{t('Generate again')}</Button>
          : <Button kind="main" disabled={running || !name.trim() || !folder.trim()} onClick={() => void prepare()}>{t('Prepare release')}</Button>}
      </div>
    </section>
  )
}
