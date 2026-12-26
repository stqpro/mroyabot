import { test, expect } from '@playwright/test'

const button = (page, name) => page.getByRole('button', { name, exact: true })
const back = (page) => page.evaluate(() => window.Telegram.WebApp.BackButton.click())

async function open(page, link = '', native = true, screen = 'auto') {
  const response = await page.request.get('/fixture')
  const fixture = await response.json()
  // Supply the native bridge before the app starts. Never contact Telegram.
  await page.route('https://telegram.org/**', (route) =>
    route.fulfill({ contentType: 'text/javascript', body: '' }),
  )
  const start = link === 'full' ? 'trip_' + new URLSearchParams(fixture.full).get('trip') : ''
  await page.addInitScript(
    ({ init, native, start, screen }) => {
      const events = new Map()
      const buzz = []
      window.Telegram = {
        WebApp: {
          initData: init,
          initDataUnsafe: { start_param: start },
          isVersionAtLeast: () => native,
          openTelegramLink(url) {
            this.shareLink = url
          },
          calls: [],
          ready() {
            this.calls.push('ready')
          },
          expand() {
            this.calls.push('expand')
          },
          close() {},
          onEvent(event, fn) {
            events.set(event, fn)
          },
          offEvent(event) {
            events.delete(event)
          },
          setHeaderColor(color) {
            this.headerColor = color
          },
          isFullscreen: screen === 'native',
          setFullscreen(full) {
            this.isFullscreen = full
            events.get('fullscreenChanged')?.()
          },
          requestFullscreen() {
            this.calls.push('request')
            if (screen === 'throw') throw new Error('Unsupported')
            if (screen === 'silent') return
            if (screen === 'reject') return events.get('fullscreenFailed')?.({ error: 'UNSUPPORTED' })
            this.setFullscreen(true)
          },
          exitFullscreen() {
            this.calls.push('exit')
            this.setFullscreen(false)
          },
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
    { init: fixture.init, native, start, screen },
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
  expect(await page.evaluate(() => Telegram.WebApp.calls)).toEqual(['ready', 'expand'])
  await expect(page.locator('.screen-toggle')).toHaveCount(0)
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
  const vehicle = setting('Назначение или смена автомобиля')
  await expect(vehicle).not.toBeChecked()
  await vehicle.click()
  await expect(vehicle).toBeChecked()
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
  await expect(vehicle).toBeChecked()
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
  await d.getByRole('group', { name: 'До включительно' }).getByLabel('Часы').selectOption('10')
  await expect(button(d, 'Отслеживать')).toBeDisabled()
  await button(d, 'Вечер').click()
  await d.getByLabel('Нужно мест').selectOption('2')
  expect(await d.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await button(d, 'Отслеживать').click()
  await button(d, 'Готово').click()
  await page.locator('nav button').filter({ hasText: 'Подписки' }).click()
  await expect(page.locator('.watch-date')).toContainText('18:00–23:59')
  await button(page, 'Изменить время').click()
  const from = d.getByRole('group', { name: 'Отправление с' })
  await expect(from.getByLabel('Часы')).toHaveValue('18')
  await from.getByLabel('Часы').selectOption('13')
  await from.getByLabel('Минуты').selectOption('07')
  await button(d, 'Сохранить').click()
  await button(d, 'Готово').click()
  await expect(page.locator('.watch-date')).toContainText('13:07–23:59')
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

test('request fullscreen once per launch and keep the user-selected mode until reload', async ({
  page,
}) => {
  await open(page, 'date')
  const exit = button(page, 'Выйти из полноэкранного режима')
  const enter = button(page, 'На весь экран')
  const calls = () => page.evaluate(() => Telegram.WebApp.calls)
  await expect(exit).toBeEnabled()
  expect(await calls()).toEqual(['ready', 'request'])
  await expect(page.locator('.app')).toHaveCSS('padding-top', '48px')
  await button(page, 'Вечер').click()
  await exit.click()
  await expect(enter).toBeEnabled()
  await expect(page.locator('.app')).toHaveCSS('padding-top', '0px')
  await expect(page.locator('.departure')).toHaveCount(1)
  await button(page, 'Профиль').click()
  await button(page, 'Тёмная').click()
  await expect.poll(() => page.evaluate(() => Telegram.WebApp.headerColor)).toBe('#101725')
  await button(page, 'Поиск').click()
  expect(await calls()).toEqual(['ready', 'request', 'exit'])
  await enter.click()
  await expect(exit).toBeEnabled()
  await page.evaluate(() => Telegram.WebApp.setFullscreen(false))
  await expect(enter).toBeEnabled()
  expect(await calls()).toEqual(['ready', 'request', 'exit', 'request'])
  await page.reload()
  await expect(exit).toBeEnabled()
  expect(await calls()).toEqual(['ready', 'request'])
})

test('native fullscreen honors device and Telegram insets in portrait and landscape', async ({
  page,
}) => {
  await open(page, 'trip', true, 'native')
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('09:00')
  expect(await page.evaluate(() => Telegram.WebApp.calls)).toEqual(['ready'])
  // Like telegram-web-app.js, update CSS properties when the client reports new insets.
  const insets = (values) =>
    page.evaluate((values) => {
      for (const [key, value] of Object.entries(values))
        document.documentElement.style.setProperty('--tg-' + key, value + 'px')
    }, values)
  await insets({
    'safe-area-inset-top': 47,
    'content-safe-area-inset-top': 52,
    'safe-area-inset-bottom': 34,
  })
  await expect(page.locator('.app')).toHaveCSS('padding-top', '99px')
  await expect(page.locator('nav')).toHaveCSS('padding-bottom', '41px')
  await back(page)
  await expect(button(page, 'Выйти из полноэкранного режима')).toBeVisible()
  expect((await page.locator('.brand').boundingBox()).y).toBeGreaterThanOrEqual(99)
  await button(page, 'Отслеживать по времени').click()
  await insets({ 'viewport-height': 530 })
  const sheet = await dialog.boundingBox()
  expect(sheet.y).toBeGreaterThanOrEqual(99)
  expect(sheet.y + sheet.height).toBeLessThanOrEqual(530)
  await page.setViewportSize({ width: 844, height: 390 })
  await insets({
    'safe-area-inset-top': 0,
    'content-safe-area-inset-top': 44,
    'safe-area-inset-bottom': 21,
    'safe-area-inset-left': 47,
    'content-safe-area-inset-right': 30,
  })
  const box = await dialog.boundingBox()
  expect(box.y).toBeGreaterThanOrEqual(44)
  expect(box.y + box.height).toBeLessThanOrEqual(390 - 21)
  const nav = await page.locator('nav').boundingBox()
  expect(nav.x).toBeGreaterThanOrEqual(47)
  expect(nav.x + nav.width).toBeLessThanOrEqual(844 - 30)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await dialog.getByLabel('Нужно мест').selectOption('3')
  await back(page)
  await expect(dialog).toHaveCount(0)
})

for (const mode of ['reject', 'throw', 'silent']) {
  test('fullscreen fallback on ' + mode, async ({ page }) => {
    await open(page, 'date', true, mode)
    await expect(page.locator('.departure').first()).toBeVisible()
    await expect
      .poll(() => page.evaluate(() => Telegram.WebApp.calls), { timeout: 7500 })
      .toEqual(['ready', 'request', 'expand'])
    if (mode === 'reject') await expect(page.locator('.screen-toggle')).toHaveCount(0)
    else await expect(button(page, 'На весь экран')).toBeEnabled()
    await button(page, 'Профиль').click()
    expect(await page.evaluate(() => Telegram.WebApp.calls)).toHaveLength(3)
  })
}

test.describe('24-hour time with a 12-hour device locale', () => {
  test.use({ locale: 'en-US' })
  test.describe('touchscreen search filters', () => {
    test.use({ hasTouch: true, viewport: { width: 320, height: 740 } })
    test('show 24-hour bounds, clear touch outlines and retain keyboard focus', async ({ page }) => {
      await open(page, 'date')
      await button(page, 'Фильтры').tap()
      const filters = page.locator('.filters')
      const from = filters.getByRole('group', { name: 'Отправление с' })
      const to = filters.getByRole('group', { name: 'До включительно' })
      const hour = from.getByLabel('Часы')
      const minute = from.getByLabel('Минуты')
      const selected = filters.locator('option:checked')
      await expect(selected).toHaveText(['00', '00', '23', '59'])
      await expect(filters.locator('input[type=time]')).toHaveCount(0)
      await expect(button(page, 'Сбросить')).toHaveCount(0)
      await button(page, 'Вечер').tap()
      await expect(selected).toHaveText(['18', '00', '23', '59'])
      await hour.tap()
      // selectOption updates the DOM but cannot dismiss Chromium's native popup.
      await page.keyboard.press('Escape')
      await hour.selectOption('13')
      await expect(hour).toBeFocused()
      await expect(hour).toHaveCSS('outline-style', 'none')
      await expect(from).toHaveCSS('outline-style', 'none')
      await page.keyboard.press('Tab')
      await expect(minute).toBeFocused()
      await expect(minute).toHaveCSS('outline-style', 'solid')
      await minute.selectOption('07')
      await to.getByLabel('Часы').selectOption('14')
      await to.getByLabel('Минуты').selectOption('30')
      await expect(filters).toContainText('13:07 – 14:30')
      await expect(page.locator('.departure')).toHaveCount(1)
      await expect(page.locator('.departure')).toContainText('14:30')
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      await button(page, 'Отслеживать по времени').tap()
      await expect(page.getByRole('dialog').locator('.times option:checked')).toHaveText([
        '13',
        '07',
        '14',
        '30',
      ])
      await button(page, 'Закрыть').tap()
      await button(page, 'Сбросить').tap()
      await expect(selected).toHaveText(['00', '00', '23', '59'])
      await expect(page.locator('.departure')).toHaveCount(5)
    })
  })

  test('presets and manual selection keep hours and minutes in 24-hour format', async ({ page }) => {
    await open(page, 'date')
    await button(page, 'Отслеживать по времени').click()
    const dialog = page.getByRole('dialog')
    const from = dialog.getByRole('group', { name: 'Отправление с' })
    const to = dialog.getByRole('group', { name: 'До включительно' })
    await expect(from.getByLabel('Часы').locator('option')).toHaveCount(24)
    await expect(to.getByLabel('Минуты').locator('option')).toHaveCount(60)
    for (const [preset, a, b] of [
      ['Весь день', '00:00', '23:59'],
      ['Утро', '00:00', '11:59'],
      ['День', '12:00', '17:59'],
      ['Вечер', '18:00', '23:59'],
    ]) {
      await button(dialog, preset).click()
      for (const [group, expected] of [
        [from, a],
        [to, b],
      ]) {
        const parts = await group.locator('option:checked').allTextContents()
        expect(parts.join(':')).toBe(expected)
      }
    }
    await to.getByLabel('Часы').selectOption('18')
    await to.getByLabel('Минуты').selectOption('05')
    await button(dialog, 'Отслеживать').click()
    await button(dialog, 'Готово').click()
    await page.locator('nav button').filter({ hasText: 'Подписки' }).click()
    await expect(page.locator('.watch-date')).toContainText('18:00–18:05')
  })
})
