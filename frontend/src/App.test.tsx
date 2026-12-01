// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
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
  it('opens reminders and history from the overview and creates separate Telegram invitations', async () => {
    const posted: { path: string; body: unknown }[] = []
    const reminders: unknown[] = []
    let inviteCount = 0
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/me') return json(200, preferences)
      if (path.startsWith('/api/patients?')) return json(200, [patient])
      if (path.endsWith('/analytics')) return json(200, { recorded: 0, confirmed: 0, unconfirmed: 0 })
      if (init?.method === 'POST') {
        const body = JSON.parse(String(init.body))
        posted.push({ path, body })
        if (path.endsWith('/reminders')) {
          reminders.push(...body.times.map((clock: string) => ({
            id: clock, medication_name: body.name, local_time: clock, days: 127, timezone: body.timezone,
          })))
          return json(201, reminders)
        }
        if (path.endsWith('/invites')) return json(201, { code: String(++inviteCount).repeat(43) })
      }
      if (path.includes('/reminders?')) return json(200, reminders)
      if (path.endsWith('/family')) return json(200, [
        { user_id: 'relative-1', display_name: 'Анна', notify: true },
        { user_id: 'relative-2', display_name: 'Иван', notify: true },
      ])
      return json(200, [])
    }))
    render(<App />)
    await screen.findByRole('heading', { name: 'Обзор' })
    const main = within(screen.getByRole('main'))
    fireEvent.click(await main.findByRole('button', { name: 'Напоминания' }))
    fireEvent.click(await main.findByRole('button', { name: 'Добавить расписание' }))
    fireEvent.change(main.getByLabelText('Название лекарства'), { target: { value: 'Тестовое лекарство' } })
    fireEvent.change(main.getByLabelText('Приёмов в день'), { target: { value: '3' } })
    const times = ['08:00', '14:00', '20:00']
    main.getAllByLabelText(/^Местное время [1-3]$/).forEach((input, index) => {
      fireEvent.change(input, { target: { value: times[index] } })
    })
    fireEvent.click(main.getByRole('button', { name: 'Сохранить и добавить ещё' }))
    expect(await main.findByText('Тестовое лекарство · 20:00')).toBeTruthy()
    expect(main.getByLabelText<HTMLInputElement>('Название лекарства').value).toBe('')
    expect(posted[0]?.body).toMatchObject({ name: 'Тестовое лекарство', times })
    fireEvent.click(main.getAllByRole('button', { name: 'Добавить время' })[0])
    expect(main.getByLabelText<HTMLInputElement>('Название лекарства').value).toBe('Тестовое лекарство')

    const nav = within(screen.getByRole('navigation', { name: 'Меню' }))
    fireEvent.click(nav.getByRole('button', { name: 'История приёмов' }))
    expect(main.getByRole('heading', { name: 'История приёмов', level: 1 })).toBeTruthy()
    fireEvent.click(nav.getByRole('button', { name: 'Семейный доступ' }))
    expect(await main.findAllByText(/Получает уведомления в Telegram/)).toHaveLength(2)
    for (const code of ['1', '2']) {
      fireEvent.click(main.getByRole('checkbox', { name: /Я подтверждаю согласие/ }))
      fireEvent.change(main.getByLabelText('Telegram ID'), { target: { value: `510${code}` } })
      fireEvent.click(main.getByRole('button', { name: 'Создать приглашение' }))
      expect(await main.findByDisplayValue(code.repeat(43))).toBeTruthy()
    }
    expect(posted.slice(1).map(({ body }) => body)).toEqual([
      { notify: true, telegram_id: 5101 }, { notify: true, telegram_id: 5102 },
    ])
  })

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
