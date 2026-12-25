import { useEffect, useState, useRef } from 'react'
import { createRoot } from 'react-dom/client'
import { AppRoot } from '@telegram-apps/telegram-ui'
import {
  ArrowRight,
  Bell,
  BellRing,
  BusFront,
  ChevronRight,
  Ticket,
  UserRound,
  Search,
  Send,
  Trash2,
  UsersRound,
} from 'lucide-react'
import '@telegram-apps/telegram-ui/dist/styles.css'
import '@fontsource-variable/manrope'
import './style.css'
import {
  request,
  tg,
  type Route,
  type SavedRoutes,
  type TicketMode,
  type Directory,
  type Journey,
  type Schedule,
  type Subscription,
} from './api'
import { useData, Status } from './shared'
import { Account, Trips } from './account'
import { bannerAt, dayLabel, seats } from './dates'
import { Saved, Filters, defaults } from './search'
import { SearchPanel, Details, type Choice } from './components'

const tabs = [
  ['Поиск', Search, 'Куда едем?', 'Маршрутки по Беларуси'],
  ['Поездки', Ticket, 'Мои поездки', 'Брони, резерв и архив'],
  ['Подписки', Bell, 'Подписки', 'Уведомления в Telegram'],
  ['Профиль', UserRound, 'Профиль', 'Аккаунт prosta.by'],
] as const
type Tab = (typeof tabs)[number][0]

function Hero({ title, subtitle }: { title: string; subtitle: string }) {
  const [period, setPeriod] = useState(() => bannerAt(Date.now()).period)
  useEffect(() => {
    let timer: number
    function sync() {
      window.clearTimeout(timer)
      if (document.hidden) return
      const { period, delay } = bannerAt(Date.now())
      setPeriod(period)
      timer = window.setTimeout(sync, delay)
    }
    sync()
    document.addEventListener('visibilitychange', sync)
    window.addEventListener('pageshow', sync)
    return () => {
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', sync)
      window.removeEventListener('pageshow', sync)
    }
  }, [])
  return (
    <div className={'hero ' + period}>
      <h1>{title}</h1>
      <span>{subtitle}</span>
    </div>
  )
}

function App() {
  const [dark, setDark] = useState(tg?.colorScheme === 'dark')
  const [tab, setTab] = useState<Tab>('Поиск')
  const [mode, setMode] = useState<TicketMode>('booking')
  const search = tab === 'Поиск'
  const [, , title, subtitle] = tabs.find(([name]) => name === tab)!
  const [filter, setFilter] = useState(defaults)
  const [saved, setSaved] = useState<SavedRoutes>()
  const [saveError, setSaveError] = useState('')
  const writes = useRef(Promise.resolve())
  function updateRoutes(route?: Route, favorite?: boolean) {
    // Keep rapid direction changes and favorite toggles in user order.
    writes.current = writes.current
      .then(async () => {
        setSaveError('')
        const data = route
          ? await request<SavedRoutes>('routes', 'POST', {
              departure: route[0],
              destination: route[1],
              favorite,
            })
          : await request<SavedRoutes>('routes/history', 'DELETE')
        setSaved(data)
      })
      .catch((e) => setSaveError(e.message))
  }
  function select(j: Journey) {
    setSelected(j)
    updateRoutes([j.departure, j.destination])
  }
  function go(page: Tab) {
    setChoice(undefined)
    setTab(page)
    refresh()
    window.scrollTo(0, 0)
  }
  const [selected, setSelected] = useState<Journey>()
  const [choice, setChoice] = useState<Choice>()
  const [revision, setRevision] = useState(0)
  const refresh = () => setRevision((value) => value + 1)
  const [routesRevision, setRoutesRevision] = useState(0)
  const authorized = !!tg?.initData
  const directory = useData<Directory>(authorized ? 'routes' : null, routesRevision)
  const subscriptions = useData<Subscription[]>(authorized ? 'subscriptions' : null, revision, true)
  const routes = directory.data?.routes
  const initial =
    directory.data?.recent[0] ?? routes?.find(([a, b]) => a === 'Минск' && b === 'Слоним') ?? routes?.[0]
  const journey =
    selected ??
    (initial &&
      directory.data && {
        departure: initial[0],
        destination: initial[1],
        date: directory.data.today,
      })
  const schedule = useData<Schedule>(
    journey && search ? 'trips?' + new URLSearchParams(journey) : null,
    revision,
    true,
  )
  const list = subscriptions.data
  const filtered = schedule.data?.trips.filter(
    (t) =>
      t.time >= filter.from && (!filter.to || t.time <= filter.to) && t.free_places >= filter.minimum,
  )
  useEffect(() => {
    if (!search || !authorized || choice) return
    const tick = () => {
      if (!document.hidden) refresh()
    }
    const timer = setInterval(tick, 60000)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [search, authorized, choice])
  useEffect(() => {
    tg?.ready()
    tg?.expand()
    const theme = () => setDark(tg?.colorScheme === 'dark')
    tg?.onEvent('themeChanged', theme)
    return () => tg?.offEvent('themeChanged', theme)
  }, [])

  return (
    <AppRoot appearance={dark ? 'dark' : 'light'} className={'app' + (dark ? ' dark' : '')}>
      <main>
        <header>
          <div className="brand">
            <i>
              <BusFront />
            </i>
            МрояБот
          </div>
          {authorized && (
            <nav aria-label="Разделы">
              {tabs.map(([name, Icon]) => (
                <button key={name} aria-pressed={tab === name} onClick={() => go(name)}>
                  <Icon />
                  {name}
                  {name === 'Подписки' && !!list?.length && <b>{list.length}</b>}
                </button>
              ))}
            </nav>
          )}
        </header>
        <Hero title={title} subtitle={subtitle} />
        {!authorized ? (
          <div className="empty login">
            <Send />
            <h2>Откройте МрояБот в Telegram</h2>
            <p>Отправьте боту /start и нажмите «Открыть приложение».</p>
          </div>
        ) : search ? (
          !journey || !directory.data ? (
            <Status
              error={directory.error || (routes && 'Сейчас нет доступных маршрутов.')}
              retry={() => setRoutesRevision(routesRevision + 1)}
            />
          ) : (
            <>
              <SearchPanel directory={directory.data} journey={journey} change={select}>
                <Saved
                  saved={saved ?? directory.data}
                  journey={journey}
                  save={updateRoutes}
                  clear={() => updateRoutes()}
                  choose={([departure, destination]) => select({ ...journey, departure, destination })}
                />
                {saveError && (
                  <small role="alert" className="error">
                    {saveError}
                  </small>
                )}
              </SearchPanel>
              <Filters filter={filter} change={setFilter} refresh={refresh} />
              {!schedule.data ? (
                <Status error={schedule.error} retry={refresh} />
              ) : !schedule.data.trips.length ? (
                <div className="empty">
                  <BusFront />
                  <h3>На эту дату рейсов нет</h3>
                  {schedule.data.can_follow_date ? (
                    <button
                      className="action"
                      onClick={() => setChoice({ kind: 'follow-date', item: journey })}
                    >
                      <Bell />
                      Отслеживать дату
                    </button>
                  ) : (
                    <p>Выберите другой день поездки.</p>
                  )}
                </div>
              ) : !filtered?.length ? (
                <div className="empty">
                  <h3>Нет рейсов по заданным условиям</h3>
                  <button className="action" onClick={() => setFilter(defaults)}>
                    Сбросить фильтры
                  </button>
                </div>
              ) : (
                <div className="rows">
                  {filtered.map((trip) => {
                    const free = trip.free_places
                    const watched = list?.find(
                      (s) =>
                        s.date === journey.date &&
                        s.departure === journey.departure &&
                        s.destination === journey.destination &&
                        s.time === trip.time,
                    )
                    return (
                      <button
                        className="row"
                        key={trip.id}
                        onClick={() =>
                          setChoice({
                            kind: 'trip',
                            item: journey,
                            trip,
                            watching: watched?.places,
                            minimum: filter.minimum,
                          })
                        }
                      >
                        <strong className="time">{trip.time}</strong>
                        <span className="vehicle">
                          <BusFront />
                          {trip.vehicle || 'Маршрутка'}
                        </span>
                        <span className={'seats ' + (!free ? 'full' : free < 3 ? 'few' : '')}>
                          <UsersRound />
                          {seats(free)}
                        </span>
                        <span className={'action' + (!free ? ' watch' : '')}>
                          {watched ? (
                            <>
                              <BellRing />
                              Слежу
                            </>
                          ) : free ? (
                            <>
                              Выбрать
                              <ChevronRight />
                            </>
                          ) : (
                            <>
                              <Bell />
                              Варианты
                            </>
                          )}
                        </span>
                      </button>
                    )
                  })}
                </div>
              )}
            </>
          )
        ) : tab === 'Профиль' ? (
          <section className="panel">
            <Account />
            {directory.data && <small className="version">МрояБот · {directory.data.version}</small>}
          </section>
        ) : tab === 'Поездки' ? (
          <section className="panel">
            <Account>
              <Trips
                mode={mode}
                change={setMode}
                routes={routes ?? []}
                search={(r) => {
                  setFilter(defaults)
                  if (r && directory.data)
                    select({ departure: r[0], destination: r[1], date: directory.data.today })
                  go('Поиск')
                }}
              />
            </Account>
          </section>
        ) : (
          <div className="subscriptions">
            {!list ? (
              <Status error={subscriptions.error} retry={refresh} />
            ) : !list.length ? (
              <div className="empty">
                <Bell />
                <h2>Подписок пока нет</h2>
                <p>Выберите рейс, на который не хватает мест, или дату без расписания.</p>
                <button className="action" onClick={() => go('Поиск')}>
                  К расписанию
                  <ArrowRight />
                </button>
              </div>
            ) : (
              <div className="rows">
                {list.map((s) => (
                  <div className="row" key={s.id}>
                    <i>
                      <Bell />
                    </i>
                    <div>
                      <strong>
                        {s.departure} → {s.destination}
                      </strong>
                      <small>
                        {dayLabel(s.date)} ·{' '}
                        {s.time ? s.time + ' · ' + seats(s.places) : 'Открытие бронирования'}
                      </small>
                    </div>
                    <button
                      className="icon"
                      aria-label="Удалить подписку"
                      onClick={() => setChoice({ kind: 'remove', item: s })}
                    >
                      <Trash2 />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        {choice && (
          <Details
            openTrips={(m) => {
              setMode(m)
              go('Поездки')
            }}
            choice={choice}
            close={() => setChoice(undefined)}
            refresh={refresh}
          />
        )}
      </main>
    </AppRoot>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
