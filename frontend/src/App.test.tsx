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
  it('opens reminders and history from the overview and adds two reminder recipients by Telegram ID', async () => {
    const posted: { path: string; body: unknown }[] = []
    const reminders: unknown[] = []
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
        if (path.endsWith('/recipients')) return json(204)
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
      fireEvent.click(main.getByRole('button', { name: 'Добавить получателя' }))
      await main.findByDisplayValue('')
    }
    expect(posted.slice(1).map(({ body }) => body)).toEqual([
      { telegram_id: 5101 }, { telegram_id: 5102 },
    ])
  })

  it('adds, edits and archives a medication with separate days for each recipient', async () => {
    const writes: { method: string; body?: Record<string, unknown> }[] = []
    let course: Record<string, unknown> | undefined
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/me') return json(200, preferences)
      if (path.startsWith('/api/patients?')) return json(200, [patient])
      if (path.endsWith('/family')) return json(200, [
        { user_id: 'first', role: 'RECIPIENT', display_name: 'Анна' },
        { user_id: 'second', role: 'RECIPIENT', display_name: 'Иван' },
      ])
      if (init?.method === 'DELETE') {
        writes.push({ method: 'DELETE' })
        course = { ...course, archived_at: '2026-12-07', active: false }
        return json(204)
      }
      if (init?.method === 'POST' || init?.method === 'PUT') {
        const body = JSON.parse(String(init.body))
        writes.push({ method: init.method, body })
        course = { ...body, id: 'course', slots: [{ id: 'slot', local_time: '08:00', timezone: 'Asia/Tashkent', days: 127 }] }
        return json(200, course)
      }
      if (path.endsWith('/courses')) return json(200, course ? [course] : [])
      if (path.endsWith('/analytics')) return json(200, { recorded: 0, confirmed: 0, unconfirmed: 0 })
      return json(200, [])
    }))
    render(<App />)
    const nav = within(await screen.findByRole('navigation', { name: 'Меню' }))
    fireEvent.click(nav.getByRole('button', { name: 'Лекарства' }))
    fireEvent.click(screen.getByRole('button', { name: 'Добавить лекарство' }))
    fireEvent.change(screen.getByLabelText('Название лекарства'), { target: { value: 'Тестовое' } })
    fireEvent.change(screen.getByLabelText('Местное время 1'), { target: { value: '08:00' } })
    const anna = within(await screen.findByRole('group', { name: 'Анна' }))
    fireEvent.click(anna.getByRole('button', { name: 'Не напоминать' }))
    fireEvent.click(anna.getByRole('checkbox', { name: 'Пн' }))
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    expect(await screen.findByRole('heading', { name: 'Тестовое' })).toBeTruthy()
    expect(writes[0]?.body?.recipient_days).toEqual({ first: 1, second: 127 })

    fireEvent.click(screen.getByRole('button', { name: 'Редактировать лекарство' }))
    const ivan = within(await screen.findByRole('group', { name: 'Иван' }))
    fireEvent.click(ivan.getByRole('button', { name: 'Не напоминать' }))
    fireEvent.click(ivan.getByRole('checkbox', { name: 'Вт' }))
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    await screen.findByRole('button', { name: 'Удалить лекарство' })
    expect(writes[1]?.body?.recipient_days).toEqual({ first: 1, second: 2 })
    fireEvent.click(screen.getByRole('button', { name: 'Удалить лекарство' }))
    fireEvent.click(screen.getByRole('button', { name: /^Удалить$/ }))
    expect(await screen.findByText('В профиле пока нет лекарств.')).toBeTruthy()
    expect(writes.map(({ method }) => method)).toEqual(['POST', 'PUT', 'DELETE'])
  })

  it('directs unauthenticated browser visitors to the Telegram Mini App', async () => {
    const fetch = vi.fn(async () => json(401))
    vi.stubGlobal('fetch', fetch)
    render(<App />)
    expect(await screen.findByText(/отправьте \/start/i)).toBeTruthy()
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(fetch.mock.calls).toHaveLength(1)
    expect(fetch).toHaveBeenCalledWith('/api/me', expect.anything())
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
