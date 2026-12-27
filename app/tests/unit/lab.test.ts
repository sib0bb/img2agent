import { describe, expect, it } from 'vitest'
import type { Cell, RowInfo, Variant, Column, ColumnInfo, Grid } from '../../src/api/types'
import { cellKey, setupTiles, neighborCell, cleanup, cleanText } from '../../src/lab/view'
import { releaseName } from '../../src/lab/Decision'
import { guessFolder, releaseCharacter, suggestedName } from '../../src/lab/releaseName'
import { startValues, sortValues, readValue, convertModel, convertToColumns } from '../../src/lab/columns'

const column = (key: string, p: Partial<ColumnInfo> = {}) => ({ key, label: `E ${key}`, status: 'candidate', definition: {}, width: 832, height: 1216, ...p }) as ColumnInfo
const row = (key: string, p: Partial<RowInfo> = {}) => ({ key, name: `S ${key}`, prompt: 'park', seed: 1, width: null, height: null, frame: '', dataset: '', ...p }) as RowInfo
const cell = (s: string, r: string, p: Partial<Cell> = {}): Cell => ({ column: s, row: r, image: `${s}${r}.png`, status: 'clean', reasons: [], lora: 'verified', lora_message: '', seed: 1, digest: '', time: 1, ...p })
const grid = (cells: Cell[], p: Partial<Grid> = {}) => ({ id: 't', columns: ['a', 'b', 'c'].map((x) => column(x)), rows: ['1', '2'].map((x) => row(x)), cells, diffs: [], ...p }) as unknown as Grid

describe('character grid columns', () => {
  const alice: Column = { kind: 'variant', variant_id: 'v1' }
  const lora: Column = { kind: 'lora', file: 'x.safetensors', strength: 0.8, identity: 'x_xy' }
  const styled = (s: Column, name: string, strength: number | null = null): Column => ({ ...s, overrides: { lora_add: [{ name, strength }] } })
  it('survives the round trip through the engine list', () => {
    for (const l of [[], [alice], [alice, styled(alice, 's1', 0.7), styled(alice, 's2'), lora], [styled(alice, 's1'), lora]]) expect(convertToColumns(convertModel(l))).toEqual(l)
  })
  it('the unstyled twin can be turned off; a column without a style always stays', () => {
    const m = convertModel([alice, styled(alice, 's1'), lora])
    expect(m).toMatchObject({ unstyled: true, styles: [{ name: 's1', targets: ['s:v1'] }] })
    expect(convertToColumns({ ...m, unstyled: false })).toEqual([styled(alice, 's1'), lora])
    expect(convertModel([styled(alice, 's1'), lora]).unstyled).toBe(false)
  })
})

describe('setting sweep', () => {
  it('reads a typed value and rejects an invalid one', () => {
    expect(['0,85', '2.5', 'abc', '', '-1'].map((v) => readValue('lora', v))).toEqual(['0.85', undefined, undefined, undefined, undefined])
    expect(readValue('steps', '12,4')).toBe('12')
    expect(['900×1150', '896 x 1152', '100x100', '896'].map((v) => readValue('resolution', v))).toEqual(['904x1152', '896x1152', undefined, undefined])
  })
  it('sorts numbers, keeps the rest in the order added, without duplicates', () => {
    expect(sortValues('cfg', ['10', '2', '10', '1.5'])).toEqual(['1.5', '2', '10'])
    expect(sortValues('sampler', ['z', 'a', 'z'])).toEqual(['z', 'a'])
  })
  it('starts with the current value of the character', () => {
    const s = { family: 'anima', sampler: 'euler', width: 1024, height: 1024 } as Variant
    expect(startValues('sampler', s, ['dpm', 'euler'])).toEqual(['euler', 'dpm'])
    expect(startValues('resolution', s, [])[0]).toBe('1024x1024')
  })
})

describe('grid view', () => {
  it('only the item of a changed cell is renewed', () => {
    const first = setupTiles(grid([cell('a', '1'), cell('b', '1')]))
    const last = setupTiles(grid([cell('a', '1'), cell('b', '1', { time: 2 })]), first)
    const [a, b] = ['a', 'b'].map((s) => cellKey(s, '1'))
    expect(last.items.get(a)).toBe(first.items.get(a))
    expect(last.cells.get(a)).toBe(first.cells.get(a))
    expect(last.items.get(b)).not.toBe(first.items.get(b))
  })
  it('arrows skip empty cells and eliminated columns; up and down stay in an eliminated column', () => {
    const g = setupTiles(grid(['a', 'b', 'c'].flatMap((s) => [cell(s, '1'), cell(s, '2')]).filter((h) => h.column !== 'c' || h.row !== '2'), { columns: [column('a'), column('b', { status: 'eliminated' }), column('c')] }))
    expect(neighborCell(g, { row: 0, column: 0 }, 0, 1)).toEqual({ row: 0, column: 2 })
    expect(neighborCell(g, { row: 1, column: 0 }, 0, 1)).toBeUndefined()
    expect(neighborCell(g, { row: 0, column: 1 }, 1, 0)).toEqual({ row: 1, column: 1 })
    expect(neighborCell(g, { row: 0, column: 0 }, 0, -1)).toBeUndefined()
  })
  it('says the grid is fair only when every cell is verified, ignoring eliminated columns', () => {
    expect(cleanup(grid([]))).toBeUndefined()
    expect(cleanup(grid([cell('a', '1')]))).toMatchObject({ warning: false, text: 'Same seed, same settings, LoRA loaded' })
    expect(cleanText({ diffs: ['CFG'] }, false)).toBe('Same seed, different: CFG')
    const t = cleanup(grid([cell('a', '1', { status: 'old', reasons: ['Different CFG: 2'] }), cell('a', '2', { status: 'faulty' }), cell('b', '1', { lora: 'unverified' })]))!
    expect(t).toMatchObject({ warning: true, text: '1 cell has different settings, LoRA not loaded in 1 cell, LoRA not verified in 1 cell' })
    expect(t.problems.map((s) => s.reason)).toEqual(['Different CFG: 2', 'Generated with different settings', 'Could not verify that the LoRA was loaded'])
    expect(cleanup(grid([cell('a', '1', { status: 'old' })], { columns: [column('a', { status: 'eliminated' })] }))).toBeUndefined()
  })
  it('folder and character name from the release name', () => {
    const loras = ['Series One\\series-alice-s1-anima.safetensors', 'Series One\\series-mira-anima.safetensors', 'Test\\series-x-anima.safetensors', 'other-a.safetensors']
    expect(['series-new-anima', 'unknown-a', 'lantern_v1'].map((a) => guessFolder(a, loras, ['Series One']))).toEqual(['Series One', '', ''])
    expect(releaseCharacter('series-alice-s1-anima-v2', loras)).toBe('Alice S1 v2')
    expect(releaseCharacter('series-mira-anima', loras)).toBe('Mira')
    expect(releaseCharacter('red-lantern-anima-v1', loras)).toBe('Red Lantern')
    expect(releaseCharacter('lantern_girl_anima_v1', [])).toBe('Lantern Girl')
  })
  it('finds the free name in the hint, whatever its language', () => {
    expect(suggestedName('red-lantern-v2', 'Use another name, for example: red-lantern-v3')).toBe('red-lantern-v3')
    expect(suggestedName('lantern (a)', '例: lantern (a) 2')).toBe('lantern (a) 2')
    expect(suggestedName('lantern', '')).toBeUndefined()
  })
  it('release name', () => expect([releaseName('lantern_girl_A', 'anima'), releaseName('', 'sdxl')]).toEqual(['lantern_girl_a_anima_v1', 'lora_sdxl_v1']))
})
