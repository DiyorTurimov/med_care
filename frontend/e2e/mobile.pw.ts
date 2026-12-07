import { expect, test } from '@playwright/test'

for (const [width, height] of [[360, 800], [390, 844], [430, 932]]) {
  for (const theme of ['light', 'dark'] as const) {
    test(`${width}×${height} ${theme}`, async ({ page }) => {
      await page.setViewportSize({ width, height })
      await page.route('**/api/**', async (route) => {
        const path = new URL(route.request().url()).pathname
        if (path === '/api/me') return route.fulfill({ json: { locale: 'ru', senior_mode: false, theme, timezone: 'Asia/Tashkent' } })
        if (path === '/api/patients') return route.fulfill({ json: [{ id: 'test', name: 'Синтетический профиль', avatar: '🌿', can_manage: true, role: 'OWNER' }] })
        if (path.endsWith('/today')) return route.fulfill({ json: { date: '2026-12-01', members: 7, entries: [
          { id: 'fixture', medication_name: 'Синтетическая запись', due_at: '2026-12-01T09:00:00Z', status: 'SCHEDULED' },
        ] } })
        if (path.endsWith('/analytics')) return route.fulfill({ json: { recorded: 0, confirmed: 0, unconfirmed: 0 } })
        if (path.endsWith('/family')) return route.fulfill({ json: [
          { user_id: 'anna', role: 'RECIPIENT', display_name: 'Анна', telegram_connected: true, notify: true },
          { user_id: 'ivan', role: 'RECIPIENT', display_name: 'Иван', telegram_connected: true, notify: true },
        ] })
        return route.fulfill({ json: [] })
      })
      await page.goto('/')
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
      await expect(page.getByText('Синтетическая запись').last()).toBeVisible()
      const nav = page.locator('.bottom-nav')
      await expect(nav).toBeInViewport()
      const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)
      expect(await fits()).toBe(true)
      await nav.getByRole('button', { name: 'Лекарства' }).click()
      await page.getByRole('button', { name: 'Добавить лекарство' }).click()
      await page.getByLabel('Приёмов в день').selectOption('4')
      await expect(page.getByLabel('Местное время 4')).toBeVisible()
      const recipient = page.getByRole('group', { name: 'Анна' })
      await recipient.getByRole('button', { name: 'Не напоминать' }).click()
      await recipient.getByRole('checkbox', { name: 'Пн' }).check()
      await expect(recipient.getByRole('checkbox', { name: 'Вт' })).not.toBeChecked()
      expect(await fits()).toBe(true)
      await nav.getByRole('button', { name: 'Семейный доступ' }).click()
      await expect(page.getByLabel('Telegram ID')).toBeVisible()
      expect(await fits()).toBe(true)
      await nav.getByRole('button', { name: 'История приёмов' }).click()
      await expect(page.getByRole('heading', { name: 'История приёмов', level: 1 })).toBeVisible()
      expect(await fits()).toBe(true)
    })
  }
}
