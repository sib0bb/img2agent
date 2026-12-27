// UI text. The English sentence is the key; the other languages live in zh-CN.json and ja.json.
// A missing translation falls back to English. Changing the language reloads the window, so module-level t() is safe.
import ja from './ja.json'
import zh from './zh-CN.json'

export const LANGUAGES = [['en', 'English'], ['zh-CN', '简体中文'], ['ja', '日本語']] as const
export type Language = (typeof LANGUAGES)[number][0]
type Vars = Record<string, string | number>

const DICTIONARIES: Record<Language, Record<string, string>> = { en: {}, 'zh-CN': zh, ja }
let current: Language = 'en'

export const isLanguage = (value: unknown): value is Language => LANGUAGES.some(([id]) => id === value)
export const setLanguage = (language: Language) => { current = language }
export const language = () => current

/** The closest supported language for a system locale such as "zh-Hans-CN" or "ja-JP". */
export function matchLanguage(locale: string): Language {
  const code = locale.toLowerCase().split('-')[0]
  return code === 'zh' ? 'zh-CN' : code === 'ja' ? 'ja' : 'en'
}

const fill = (text: string, vars?: Vars) => vars ? text.replace(/\{(\w+)\}/g, (all, name: string) => name in vars ? String(vars[name]) : all) : text

export const t = (text: string, vars?: Vars) => fill(DICTIONARIES[current][text] ?? text, vars)

/** Plural: tn(3, '{n} image', '{n} images'). Chinese and Japanese only translate the plural form. */
export function tn(n: number, one: string, other: string, vars?: Vars): string {
  return n === 1 && current === 'en' ? fill(one, { n, ...vars }) : t(other, { n, ...vars })
}
