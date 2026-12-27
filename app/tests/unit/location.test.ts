import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { findLocation, writeLocation, chosenRoot } from '../../electron/location'

let k: string
const at = (...p: string[]) => path.join(k, ...p)
beforeEach(() => { k = mkdtempSync(path.join(tmpdir(), 'location-')) })
afterEach(() => rmSync(k, { recursive: true, force: true }))

it('uses the saved folder, else Documents; a missing folder is not replaced by an empty one', () => {
  expect(findLocation(at('profile'), at('documents'))).toEqual({})
  mkdirSync(at('documents', 'img2agent'), { recursive: true })
  expect(findLocation(at('profile'), at('documents'))).toEqual({ root: at('documents', 'img2agent') })
  writeLocation(at('profile'), at('new'))
  expect(findLocation(at('profile'), at('documents'))).toEqual({ missing: at('new') })
  mkdirSync(at('new'))
  expect(findLocation(at('profile'), at('documents'))).toEqual({ root: at('new') })
  writeFileSync(at('profile', 'location.json'), 'broken')
  expect(findLocation(at('profile'), at('documents'))).toEqual({ root: at('documents', 'img2agent') })
})
it('does not scatter data in a folder that has other files', () => {
  mkdirSync(at('empty')); mkdirSync(at('full', 'other'), { recursive: true }); mkdirSync(at('given', 'data'), { recursive: true })
  expect(['empty', 'full', 'given'].map((a) => chosenRoot(at(a)))).toEqual([at('empty'), at('full', 'img2agent'), at('given')])
})
