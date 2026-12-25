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
  const { day } = await open(page, 'trip')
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
  await page.getByLabel('Остановка посадки').selectOption('5')
  await button(page, 'Подтвердить бронь').click()
  await expect(dialog).toContainText('Бронь оформлена')
  await expect.poll(() => page.evaluate(() => Telegram.WebApp.guard)).toBe(false)
  expect(await page.evaluate(() => Telegram.WebApp.buzz)).toContain('success')
  await button(page, 'Мои поездки').click()
  await expect(button(page, 'Отменить бронь')).toBeVisible()
  await back(page)
  const card = page.getByRole('region', { name: 'Ближайшая поездка' })
  await expect(card).toContainText('09:00')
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
  await expect(page.getByText(/Открытие бронирования/)).toBeVisible()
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
  await button(page, 'Встать в резерв').click()
  await login(page, '+375290000001')
  await button(page, 'Подтвердить резерв').click()
  await expect(dialog).toContainText('Заявка на резерв создана')
  await button(page, 'Мои поездки').click()
  await expect(button(page, 'Отменить резерв')).toBeVisible()
  const next = page.waitForResponse((r) => r.url().endsWith('/api/tickets/next'))
  await back(page)
  expect(await (await next).json()).toEqual({ ticket: null })
  await expect(page.getByRole('region', { name: 'Ближайшая поездка' })).toHaveCount(0)
})
