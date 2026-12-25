import { test, expect } from '@playwright/test'

const button = (page, name) => page.getByRole('button', { name, exact: true })
const back = (page) => page.evaluate(() => window.Telegram.WebApp.BackButton.click())

async function open(page, link = '', native = true) {
  const response = await page.request.get('/fixture')
  const fixture = await response.json()
  // Supply the native bridge before the app starts. Never contact Telegram.
  await page.route('https://telegram.org/**', (route) =>
    route.fulfill({ contentType: 'text/javascript', body: '' }),
  )
  const start = link === 'full' ? 'trip_' + new URLSearchParams(fixture.full).get('trip') : ''
  await page.addInitScript(
    ({ init, native, start }) => {
      const buzz = []
      window.Telegram = {
        WebApp: {
          initData: init,
          initDataUnsafe: { start_param: start },
          isVersionAtLeast: () => native,
          openTelegramLink(url) {
            this.shareLink = url
          },
          ready() {},
          expand() {},
          close() {},
          onEvent() {},
          offEvent() {},
          colorScheme: 'light',
          buzz,
          guard: false,
          BackButton: {
            show() {
              this.visible = true
            },
            hide() {
              this.visible = false
            },
            onClick(fn) {
              this.click = fn
            },
            offClick() {
              delete this.click
            },
          },
          HapticFeedback: {
            selectionChanged() {
              buzz.push('selection')
            },
            notificationOccurred(kind) {
              buzz.push(kind)
            },
          },
          enableClosingConfirmation() {
            this.guard = true
          },
          disableClosingConfirmation() {
            this.guard = false
          },
        },
      }
    },
    { init: fixture.init, native, start },
  )
  await page.goto(link && !start ? '/?' + (fixture[link] ?? link) : '/')
  return fixture
}

async function login(page, phone) {
  await page.getByLabel('Телефон').fill(phone)
  await button(page, 'Получить код').click()
  await page.getByLabel('Код из SMS').fill('0012')
  await button(page, 'Войти').click()
}

test('notification opens exact trip, Telegram back, booking, reverse search and cancellation', async ({
  page,
}) => {
  const { day, ticket } = await open(page, 'trip')
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('09:00')
  await expect(dialog.locator('.counter b')).toHaveText('2')
  await button(page, 'Забронировать').click()
  await expect(page.getByLabel('Телефон')).toBeVisible()
  expect(await page.evaluate(() => Telegram.WebApp.guard)).toBe(true)
  await back(page)
  await button(page, 'Забронировать').click()
  await login(page, '+375290000000')
  await expect(button(page, 'Подтвердить бронь')).toBeDisabled()
  await expect(dialog).toContainText('Стоимость · 61 BYN')
  await page.getByLabel('Остановка посадки').selectOption('5')
  await button(page, 'Подтвердить бронь').click()
  await expect(dialog).toContainText('Бронь оформлена')
  await expect.poll(() => page.evaluate(() => Telegram.WebApp.guard)).toBe(false)
  expect(await page.evaluate(() => Telegram.WebApp.buzz)).toContain('success')
  await button(page, 'Мои поездки').click()
  await expect(button(page, 'Отменить бронь')).toBeVisible()
  await page.goto('/?' + ticket)
  await expect(page.locator('.ticket[data-highlight=true]')).toContainText('09:00')
  await button(page, 'В календарь').click()
  await expect(page.getByText(/Файл .ics отправлен/)).toBeVisible()
  await button(page, 'Поделиться').click()
  const share = new URL(await page.evaluate(() => Telegram.WebApp.shareLink))
  expect(share.origin + share.pathname).toBe('https://t.me/share/url')
  expect(share.searchParams.get('text')).toContain('Минск → Слоним')
  expect(share.searchParams.get('text')).toContain('09:00')
  expect(share.searchParams.get('text')).not.toMatch(/Иванов|37529|Вокзал|№|Автовокзал/i)
  await back(page)
  const card = page.getByRole('region', { name: 'Ближайшая поездка' })
  await expect(card).toContainText('09:00')
  await expect(card).toContainText('До отправления')
  await expect(card).toContainText('Автовокзал Центральный')
  const search = page.waitForRequest((r) => r.url().includes('/api/trips?'))
  await button(page, 'Найти обратный рейс').click()
  const params = new URL((await search).url()).searchParams
  expect(Object.fromEntries(params)).toEqual({ departure: 'Слоним', destination: 'Минск', date: day })
  await card.locator('.next-info').click()
  await button(page, 'Отменить бронь').click()
  await back(page)
  await expect(button(page, 'Да, отменить')).toHaveCount(0)
  await button(page, 'Отменить бронь').click()
  await button(page, 'Да, отменить').click()
  await expect(page.getByText('Нет предстоящих поездок')).toBeVisible()
  await button(page, 'Архив').click()
  const tel = page.locator('a[href^="tel:"]')
  await expect(button(page, 'Показать номер')).toBeVisible()
  await expect(tel).toHaveCount(0)
  await button(page, 'Показать номер').click()
  await expect(tel).toHaveAttribute('href', /375290000000$/)
  await button(page, 'Скрыть номер').click()
  await expect(tel).toHaveCount(0)
  await button(page, 'Поиск').click()
  await expect(card).toHaveCount(0)
})

test('weekly calendar, partial outage, last day, date notification and subscriptions', async ({
  page,
}) => {
  await open(page, 'date')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByText('Завтра').locator('..')).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('.dates [aria-pressed=true]')).toHaveCSS(
    'background-color',
    'rgb(37, 100, 235)',
  )
  await button(page, 'Выбрать дату').click()
  const week = page.locator('.week button')
  await expect(week).toHaveCount(7)
  await expect(week.nth(1)).toContainText('Есть места')
  await expect(week.nth(2)).toContainText('Нет мест')
  await expect(week.nth(3)).toContainText('Нет рейсов')
  await expect(week.nth(4)).toContainText('Нет данных')
  const heights = await week.evaluateAll((days) => days.map((day) => day.offsetHeight))
  expect(new Set(heights).size).toBe(1)
  for (let i = 0; i < 4; i++) await button(page, 'Следующая неделя').click()
  await expect(week).toHaveCount(3)
  await expect(button(page, 'Следующая неделя')).toBeDisabled()
  await back(page)
  await button(page, 'Выбрать дату').click()
  await week.nth(3).click()
  await button(page, 'Отслеживать дату').click()
  await button(page, 'Отслеживать').click()
  await button(page, 'Готово').click()
  await page.locator('nav button').filter({ hasText: 'Подписки' }).click()
  await expect(page.getByText(/Открытие продаж/)).toBeVisible()
  await button(page, 'Удалить подписку').click()
  await button(page.getByRole('dialog'), 'Удалить подписку').click()
  await button(page, 'Готово').click()
  await expect(page.getByText('Подписок пока нет')).toBeVisible()
})

test('replaced departure never opens another trip at the same time', async ({ page }) => {
  await open(page, 'changed')
  await expect(page.getByText(/Рейс из уведомления больше недоступен/)).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByText('09:00')).toBeVisible()
})

test('expired link, slow schedule, small screens and older Telegram clients', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 710 })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  let resume
  const gate = new Promise((resolve) => {
    resume = resolve
  })
  await page.route('**/api/trips?*', async (r) => {
    await gate
    await r.continue()
  })
  await open(page, 'trip=invalid00000', false)
  await expect(page.getByText(/Ссылка устарела/)).toBeVisible()
  await expect(page.getByRole('status', { name: 'Загрузка' })).toBeVisible()
  await expect(page.locator('.shimmer').first()).toHaveCSS('animation-name', 'none')
  resume()
  await page.getByText('Завтра').click()
  await page.getByText('09:00').click()
  await button(page, 'Закрыть').click()
  await button(page, 'Выбрать дату').click()
  await expect(page.locator('.week button')).toHaveCount(7)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await button(page, 'Закрыть календарь').click()
  expect(await page.evaluate(() => Telegram.WebApp.buzz)).toEqual([])
})

test('Telegram start parameter rechecks sold-out trip and offers reserve, never a booking', async ({
  page,
}) => {
  await open(page, 'full')
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('10:45')
  await expect(dialog.locator('.counter b')).toHaveText('2')
  await expect(button(page, 'Забронировать')).toHaveCount(0)
  await expect(dialog.locator('.primary')).toHaveText('Отслеживать')
  await expect(dialog.locator('.secondary')).toHaveText('Встать в резерв')
  await button(page, 'Встать в резерв').click()
  await login(page, '+375290000001')
  await button(page, 'Подтвердить резерв').click()
  await expect(dialog).toContainText('Заявка на резерв создана')
  await button(page, 'Мои поездки').click()
  await expect(button(page, 'Отменить резерв')).toBeVisible()
  await expect(button(page, 'В календарь')).toHaveCount(0)
  const next = page.waitForResponse((r) => r.url().endsWith('/api/tickets/next'))
  await back(page)
  expect(await (await next).json()).toEqual({ ticket: null })
  await expect(page.getByRole('region', { name: 'Ближайшая поездка' })).toHaveCount(0)
})

test('fares, arrival, presets, update timestamp and tracking on a small screen', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 710 })
  await open(page, 'date')
  await expect(page.locator('.updated')).toHaveText(/Обновлено \d\d:\d\d:\d\d/)
  const rows = page.locator('.departure')
  await expect(rows).toHaveCount(5)
  await expect(rows.first()).toContainText('30,50 BYN')
  await expect(rows.first()).toContainText('≈ 10:30 · 3 ч')
  await expect(rows.nth(3)).not.toContainText('BYN')
  await expect(rows.nth(3)).not.toContainText('≈')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await button(page, 'День').click()
  await expect(rows).toHaveCount(1)
  await expect(rows).toContainText('14:30')
  await button(page, 'Вечер').click()
  await expect(rows).toContainText('18:00')
  await rows.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.locator('.primary')).toHaveText('Забронировать')
  await button(page, 'Увеличить').click()
  await expect(dialog.locator('.primary')).toHaveText('Отслеживать')
  await expect(dialog).toContainText('Всего 61 BYN')
  await button(page, 'Уменьшить').click()
  await expect(dialog.locator('.primary')).toHaveText('Забронировать')
  await button(page, 'Закрыть').click()
  await button(page, 'Утро').click()
  await expect(rows).toHaveCount(3)
  await rows.last().click()
  await dialog.locator('.primary').click()
  await button(page, 'Готово').click()
  await expect(rows.last()).toContainText('Слежу')
  await rows.last().click()
  await expect(dialog.locator('.primary')).toHaveText('Обновить подписку')
  await button(page, 'Закрыть').click()
  await button(page, 'Утро').click()
  await expect(rows).toHaveCount(5)
})

test('date strip and next available date use live schedule and handle partial failures', async ({
  page,
}) => {
  const { day } = await open(page, 'date')
  const dots = page.locator('.day-dot')
  for (const [index, status] of [
    [1, 'available'],
    [2, 'full'],
    [3, 'empty'],
    [4, 'unknown'],
  ]) {
    await expect(dots.nth(index)).toHaveAttribute('data-status', status)
  }
  await dots.nth(2).click()
  await button(page, 'Вечер').click()
  await button(page, 'Найти ближайшую дату с местами').click()
  await expect(page.getByText('Часть дат не удалось проверить.')).toBeVisible()
  const request = page.waitForRequest((r) => r.url().includes('/api/trips?'))
  await page.locator('.next-date .action').click()
  const chosen = new URL((await request).url()).searchParams.get('date')
  expect(Date.parse(chosen) - Date.parse(day)).toEqual(4 * 86400000)
  await expect(page.locator('.departure')).toHaveCount(1)
  await expect(page.locator('.departure')).toContainText('18:00')
})

test('next date respects seats and evening across weeks and stops at the last day', async ({ page }) => {
  await open(page, 'date')
  await button(page, 'Фильтры').click()
  await button(page, '2+').click()
  await button(page, 'Вечер').click()
  const searches = []
  page.on('request', (r) => {
    const url = new URL(r.url())
    if (url.pathname === '/api/calendar' && url.searchParams.has('earliest'))
      searches.push(url.searchParams)
  })
  await button(page, 'Найти ближайшую дату с местами').click()
  await expect(page.getByText(/подходящих мест не найдено/)).toBeVisible()
  expect(searches).toHaveLength(5)
  expect(searches.every((s) => s.get('earliest') === '18:00')).toBe(true)
})

test('edit and pause a watch, mute a category and persist reminder choices', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 780 })
  await open(page, 'full')
  await button(page, 'Отслеживать').click()
  await button(page, 'Готово').click()
  const watches = () => page.locator('nav button').filter({ hasText: 'Подписки' }).click()
  await watches()
  await expect(page.getByText('1 из 7')).toBeVisible()
  await expect(page.getByText('0 из 3')).toBeVisible()
  await expect(page.locator('.watch-card')).not.toContainText(/Интервал|Ожидает проверки|Проверено/)
  await page.getByLabel('Нужно мест').selectOption('3')
  await expect(page.getByLabel('Нужно мест')).toHaveValue('3')
  await button(page, 'Приостановить').click()
  await expect(button(page, 'Возобновить')).toBeVisible()
  await button(page, 'Возобновить').click()
  await expect(button(page, 'Приостановить')).toBeVisible()
  await button(page, 'Профиль').click()
  const setting = (name) => page.getByRole('switch', { name, exact: true })
  await expect(setting('Смена водителя')).not.toBeChecked()
  await expect(setting('За час')).toBeChecked()
  await expect(setting('За 3 часа')).not.toBeChecked()
  await setting('За 3 часа').click()
  await expect(setting('За 3 часа')).toBeChecked()
  await setting('Свободные места').click()
  await expect(setting('Свободные места')).not.toBeChecked()
  await watches()
  await expect(button(page, 'Включить в профиле')).toBeVisible()
  await button(page, 'Включить в профиле').click()
  await expect(setting('За 3 часа')).toBeChecked()
  await setting('Свободные места').click()
  await expect(setting('Свободные места')).toBeChecked()
  await watches()
  await expect(page.getByLabel('Нужно мест')).toHaveValue('3')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await button(page, 'Расписание').click()
  await expect(page.locator('.departure').nth(2)).toContainText('Слежу')
})

test('launch icon renders while Telegram is loading and disappears after mount', async ({ page }) => {
  let resume
  const gate = new Promise((resolve) => {
    resume = resolve
  })
  await page.route('https://telegram.org/**', async (route) => {
    await gate
    await route.fulfill({ contentType: 'text/javascript', body: '' })
  })
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.goto('/', { waitUntil: 'commit' })
  try {
    await expect(page.locator('#root:empty')).toHaveCSS('background-color', 'rgb(16, 23, 37)')
    expect(
      await page.locator('#root').evaluate((el) => getComputedStyle(el, '::before').maskImage),
    ).toContain('mroyabot.svg')
    for (const icon of ['mroyabot', 'route', 'express']) {
      const response = await page.request.get('/launch/' + icon + '.svg')
      expect(response.headers()['content-type']).toContain('image/svg+xml')
      const svg = await response.text()
      const paths = await page.evaluate((source) => {
        const doc = new DOMParser().parseFromString(source, 'image/svg+xml')
        return [...doc.querySelectorAll('path')].map((el) => el.getAttribute('d'))
      }, svg)
      expect(paths).toHaveLength(1)
      if (icon === 'mroyabot') {
        expect(svg).toContain('<path d="')
        expect(paths[0]).toMatch(/^M[^MmZz]+Z$/)
      }
    }
  } finally {
    resume()
  }
  await expect(page.getByText('Откройте МрояБот в Telegram')).toBeVisible()
  await expect(page.locator('#root:empty')).toHaveCount(0)
})

test('track a range, validate the bounds, edit it and reopen the filtered schedule', async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 740 })
  await open(page, 'date')
  await button(page, 'Отслеживать по времени').click()
  const d = page.getByRole('dialog')
  await button(d, 'Вечер').click()
  await d.getByLabel('До включительно').fill('10:00')
  await expect(button(d, 'Отслеживать')).toBeDisabled()
  await button(d, 'Вечер').click()
  await d.getByLabel('Нужно мест').selectOption('2')
  expect(await d.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await button(d, 'Отслеживать').click()
  await button(d, 'Готово').click()
  await page.locator('nav button').filter({ hasText: 'Подписки' }).click()
  await expect(page.locator('.watch-date')).toContainText('18:00–23:59')
  await button(page, 'Изменить время').click()
  await d.getByLabel('Отправление с').fill('13:00')
  await button(d, 'Сохранить').click()
  await button(d, 'Готово').click()
  await expect(page.locator('.watch-date')).toContainText('13:00–23:59')
  await button(page, 'Приостановить').click()
  await expect(button(page, 'Возобновить')).toBeVisible()
  await button(page, 'Расписание').click()
  await expect(page.locator('.departure')).toHaveCount(1)
  await expect(page.locator('.departure')).toContainText('14:30')
})

test('retain stale schedule until pull to refresh and persist appearance on reload', async ({
  page,
}) => {
  await open(page, 'date')
  await expect(page.locator('.next-label')).toBeVisible()
  await page.route('**/api/trips?*', (r) => r.abort(), { times: 1 })
  await button(page, 'Обновить расписание').click()
  await expect(page.locator('.stale')).toBeVisible()
  await expect(page.locator('.departure').first()).toBeDisabled()
  await page.evaluate(() => {
    window.scrollTo({ top: 0, behavior: 'instant' })
    for (const [type, y] of [
      ['touchstart', 10],
      ['touchmove', 120],
      ['touchend', 0],
    ]) {
      const touches = y
        ? [new Touch({ identifier: 1, target: document.body, clientX: 25, clientY: y })]
        : []
      document.body.dispatchEvent(new TouchEvent(type, { touches, bubbles: true, cancelable: true }))
    }
  })
  await expect(page.locator('.stale')).toHaveCount(0)
  await expect(page.locator('.next-label')).toBeVisible()
  await expect(page.locator('.departure').first()).toBeEnabled()
  await button(page, 'Профиль').click()
  await button(page, 'Тёмная').click()
  await expect(page.locator('.app.dark')).toBeVisible()
  await page.reload()
  await expect(page.locator('.app.dark')).toBeVisible()
})
