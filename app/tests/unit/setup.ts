// The stores need a window environment while they load.
class Store {
  private m = new Map<string, string>()
  getItem(k: string) { return this.m.get(k) ?? null }
  setItem(k: string, v: string) { this.m.set(k, String(v)) }
  removeItem(k: string) { this.m.delete(k) }
}
const empty = () => undefined
const root = globalThis as Record<string, unknown>
root.window = globalThis
root.localStorage = new Store()
root.addEventListener ??= empty
root.document = { addEventListener: empty, documentElement: { dataset: {} }, hidden: false }
root.matchMedia = () => ({ matches: true, addEventListener: empty })
root.shell = new Proxy({ theme: 'dark', language: 'en', version: '1' }, { get: (h, name) => name in h ? h[name as keyof typeof h] : empty })
