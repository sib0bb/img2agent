import { beforeEach, describe, expect, it } from 'vitest'
import type { Setup, SetupItem } from '../../src/api/types'
import { useEngine } from '../../src/state/engine'
import { completing, readyFamily, setupFix, useSetup } from '../../src/state/setup'

type Kind = NonNullable<SetupItem['action']>['kind']
const item = (id: SetupItem['id'], state: SetupItem['state'], kind?: Kind): SetupItem => ({ id, state, title: id, detail: '', action: kind ? { kind, value: `${id}.safetensors` } : null })
const anima = (a: SetupItem['state'], b: SetupItem['state'], kind?: Kind) => [item('anima_model', a, a === 'ok' ? undefined : kind), item('anima_text_encoder', b), item('anima_vae', 'ok')]
const show = (items: SetupItem[]) => useSetup.setState({ setup: { connected: true, models: true, items } as Setup })

describe('setup check', () => {
  beforeEach(() => { useSetup.setState({ setup: undefined }); useEngine.setState({ options: { models: {}, samplers: [], schedulers: [], current: false } }) })
  it('offers found files only if they complete a family', () => {
    expect(completing([...anima('optional', 'ok', 'use_model'), item('sdxl_model', 'optional')])).toEqual(['anima_model'])
    expect(completing([...anima('optional', 'missing', 'use_model'), item('sdxl_model', 'optional', 'use_model')])).toEqual(['sdxl_model'])
    expect(completing([...anima('optional', 'missing', 'use_model'), item('sdxl_model', 'optional')])).toEqual([])
    expect(completing([])).toEqual([])
  })
  it('a character without a LoRA starts with the family that is ready', () => {
    expect(readyFamily()).toBe('anima')
    show([...anima('ok', 'ok'), item('sdxl_model', 'ok')])
    expect(readyFamily()).toBe('anima')
    show([...anima('ok', 'missing'), item('sdxl_model', 'ok')])
    expect(readyFamily()).toBe('sdxl')
  })
  it('an item without an action has no button', () => {
    expect(setupFix(item('comfy', 'ok'))).toBeUndefined()
    expect(setupFix(item('comfy', 'missing', 'start'))?.name).toBe('Start ComfyUI')
  })
})
