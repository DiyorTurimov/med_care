// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from './App'

const patient = { id: 'synthetic-profile', name: 'Тестовый профиль', can_manage: true }
const preferences = { locale: 'ru', senior_mode: false, private_notices: true }

function json(status: number, body?: unknown) {
  return new Response(body === undefined ? null : JSON.stringify(body), { status })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  document.documentElement.classList.remove('senior')
})

describe('MedCare web', () => {
  it('uses a one-time browser code and navigates to authenticated care', async () => {
    let authenticated = false
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === '/api/auth/browser') {
        expect(JSON.parse(String(init?.body)).code).toBe('x'.repeat(43))
        expect(init?.cache).toBe('no-store')
        authenticated = true
        return json(204)
      }
      if (!authenticated) return json(401)
      if (url === '/api/me') return json(200, preferences)
      if (url.startsWith('/api/patients?')) return json(200, [patient])
      if (url.endsWith('/analytics')) return json(200, { recorded: 0, confirmed: 0, unconfirmed: 0 })
      return json(200, [])
    })
    vi.stubGlobal('fetch', fetch)
    render(<App />)
    const code = await screen.findByLabelText('Одноразовый код')
    fireEvent.change(code, { target: { value: 'x'.repeat(43) } })
    fireEvent.click(screen.getByRole('button', { name: 'Войти' }))
    expect(await screen.findByRole('heading', { name: 'Обзор' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Дневник' }))
    expect(await screen.findByRole('heading', { name: 'Добавить запись' })).toBeTruthy()
  })

  it('shows the selected script and senior mode and hides the private diary for a shared profile', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url === '/api/me'
      ? json(200, { locale: 'uz-Cyrl', senior_mode: true, private_notices: true })
      : url.startsWith('/api/patients?') ? json(200, [{ ...patient, can_manage: false }])
        : url.endsWith('/analytics') ? json(200, { recorded: 0, confirmed: 0, unconfirmed: 0 }) : json(200, [])))
    await act(async () => { render(<App />) })
    expect(await screen.findByRole('heading', { name: 'Умумий кўриниш' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Кундалик' })).toBeNull()
    expect(document.documentElement.classList.contains('senior')).toBe(true)
  })

  it('requires fresh consent for every external assistant request', async () => {
    const payloads: unknown[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (url === '/api/me') return json(200, preferences)
      if (url === '/api/assistant') return json(200, { external_available: true })
      if (url === '/api/assistant/questions') {
        payloads.push(JSON.parse(String(init?.body)))
        return json(200, { questions: ['Тестовый вопрос'] })
      }
      return json(200, [])
    }))
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Помощник' }))
    fireEvent.click(await screen.findByLabelText('Использовать внешний ИИ'))
    const context = screen.getByLabelText<HTMLInputElement>('Текст, который увидит внешний ИИ')
    const consent = screen.getByLabelText<HTMLInputElement>(/Разрешаю передать/)
    fireEvent.change(context, { target: { value: 'Синтетический текст' } })
    fireEvent.click(consent)
    fireEvent.click(screen.getByRole('button', { name: 'Подготовить вопросы' }))
    expect(await screen.findByText('Тестовый вопрос')).toBeTruthy()
    expect(payloads).toEqual([{ topic: 'symptoms', external: true, consent: true, context: 'Синтетический текст' }])
    expect(consent.checked).toBe(false)
    expect(context.value).toBe('')
  })
})
