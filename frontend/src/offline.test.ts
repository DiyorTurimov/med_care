import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'

const worker = readFileSync(new URL('../public/sw.js', import.meta.url), 'utf8')

describe('offline privacy', () => {
  it('never intercepts API responses and uses a public offline fallback for navigation', async () => {
    const listeners: Record<string, (event: { request: { url: string; method: string; mode: string }, respondWith: ReturnType<typeof vi.fn> }) => void> = {}
    const match = vi.fn(async () => 'fallback')
    const self = { location: { origin: 'https://medcare.test' }, addEventListener: (name: string, action: typeof listeners[string]) => { listeners[name] = action } }
    new Function('self', 'caches', 'fetch', worker)(self, { match }, () => Promise.reject(new Error('offline')))
    const respondWith = vi.fn()
    listeners.fetch({ request: { url: 'https://medcare.test/api/documents/1', method: 'GET', mode: 'navigate' }, respondWith })
    expect(respondWith).not.toHaveBeenCalled()
    listeners.fetch({ request: { url: 'https://medcare.test/', method: 'GET', mode: 'navigate' }, respondWith })
    await expect(respondWith.mock.calls[0]![0]).resolves.toBe('fallback')
    expect(match).toHaveBeenCalledWith('/offline.html')
  })
})
