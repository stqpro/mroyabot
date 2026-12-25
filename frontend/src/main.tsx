import { useEffect, useState, useRef } from 'react'
import { createRoot } from 'react-dom/client'
import { AppRoot } from '@telegram-apps/telegram-ui'
import {
  ArrowRight,
  Bell,
  BellRing,
  BusFront,
  ChevronRight,
  X,
  Ticket,
  UserRound,
  Search,
  Send,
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
  type NotificationTarget,
  type Journey,
  type Schedule,
  type Subscription,
} from './api'
import { useData, Status } from './shared'
import { Preferences, Subscriptions } from './notifications'
import { RangeButton } from './range'
import { FullscreenButton, useTelegramScreen } from './fullscreen'
import { ThemePicker, readTheme, PullRefresh } from './appearance'
import { Account, Trips } from './account'
import { FindNext } from './planning'
import { bannerAt, seats, arrival, travelTime, fare } from './dates'
import { launchRef, useBackButton, haptic } from './telegram'
import { Saved, Filters, defaults, NextTrip } from './search'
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

const params = new URLSearchParams(location.search)
const ticketLink = params.get('ticket') || ''

function App() {
  const [systemDark, setDark] = useState(tg?.colorScheme === 'dark')
  const [appearance, setAppearance] = useState(readTheme)
  const dark = appearance === 'auto' ? systemDark : appearance === 'dark'
  const screen = useTelegramScreen(dark)
  const [tab, setTab] = useState<Tab>(ticketLink ? 'Поездки' : 'Поиск')
  const [ticketRef, setTicketRef] = useState(ticketLink)
  const [mode, setMode] = useState<TicketMode>(
    ticketLink && params.get('mode') === 'reserve' ? 'reserve' : 'booking',
  )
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
    haptic()
    setLaunch(null)
    setNotice('')
    setSelected(j)
    updateRoutes([j.departure, j.destination])
  }
  function go(page: Tab) {
    setTicketRef('')
    if (page !== tab) haptic()
    setLaunch(null)
    setNotice('')
    setChoice(undefined)
    setTab(page)
    refresh()
    window.scrollTo(0, 0)
  }
  const [launch, setLaunch] = useState(launchRef)
  const [notice, setNotice] = useState('')
  const [selected, setSelected] = useState<Journey>()
  const [choice, setChoice] = useState<Choice>()
  useBackButton(!search && !choice ? () => go('Поиск') : undefined)
  const [revision, setRevision] = useState(0)
  const refresh = () => setRevision((value) => value + 1)
  const [routesRevision, setRoutesRevision] = useState(0)
  const authorized = !!tg?.initData
  const directory = useData<Directory>(authorized ? 'routes' : null, routesRevision)
  const subscriptions = useData<Subscription[]>(authorized ? 'subscriptions' : null, revision, true)
  const routes = directory.data?.routes
  const validRef = !!launch && /^[a-zA-Z0-9_-]{12}$/.test(launch)
  const target = useData<NotificationTarget>(authorized && validRef ? 'notifications/' + launch : null)
  const linked = target.data
  const allowed = linked && routes?.some(([a, b]) => a === linked.departure && b === linked.destination)
  const initial =
    directory.data?.recent[0] ?? routes?.find(([a, b]) => a === 'Минск' && b === 'Слоним') ?? routes?.[0]
  const journey =
    selected ??
    (allowed && linked
      ? { departure: linked.departure, destination: linked.destination, date: linked.date }
      : !launch &&
        initial &&
        directory.data && {
          departure: initial[0],
          destination: initial[1],
          date: directory.data.today,
        })
  const schedule = useData<Schedule>(
    journey && search ? 'trips?' + new URLSearchParams(journey) : null,
    revision,
    true,
    true,
  )
  // Resolve the link once. Never open a different departure when a trip was replaced.
  useEffect(() => {
    if (!launch || !routes) return
    if (target.error || !validRef || (linked && !allowed)) {
      setNotice(target.error || 'Маршрут из уведомления недоступен. Выберите другой рейс.')
      setLaunch(null)
      return
    }
    if (!linked || !journey || (!schedule.data && !schedule.error)) return
    setSelected(journey)
    setLaunch(null)
    if (linked.until) {
      setFilter({ from: linked.time, to: linked.until, minimum: linked.places })
      return
    }
    if (!linked.time || !schedule.data) return
    const trip = schedule.data.trips.find((t) => t.id === linked.trip_id && t.time === linked.time)
    if (trip) setChoice({ kind: 'trip', trip, item: journey, minimum: linked.places })
    else setNotice('Рейс из уведомления больше недоступен. Выберите другое время.')
  }, [launch, validRef, routes, allowed, linked, journey, target.error, schedule.data, schedule.error])

  function reverse(ticket: Journey) {
    const d = directory.data
    if (!d) return
    const date = ticket.date >= d.today && ticket.date <= d.last_day ? ticket.date : d.today
    setFilter(defaults)
    select({ departure: ticket.destination, destination: ticket.departure, date })
    go('Поиск')
  }
  const list = subscriptions.data
  const filtered = schedule.data?.trips.filter(
    (t) =>
      t.time >= filter.from && (!filter.to || t.time <= filter.to) && t.free_places >= filter.minimum,
  )
  const nearest = filtered?.find((t) => t.free_places > 0)
  const needsDate = !filtered?.some((t) => t.free_places > 0)
  const findNext = journey && directory.data && schedule.data && (
    <FindNext
      key={JSON.stringify([journey, filter])}
      journey={journey}
      last={directory.data.last_day}
      filter={filter}
      choose={(date) => {
        select({ ...journey, date })
        window.scrollTo(0, 0)
      }}
    />
  )
  useEffect(() => {
    if ((!search && tab !== 'Подписки') || !authorized || choice) return
    const tick = () => {
      if (!document.hidden && !document.querySelector('dialog[open]')) refresh()
    }
    const timer = setInterval(tick, 60000)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [search, tab, authorized, choice])
  useEffect(() => {
    const theme = () => setDark(tg?.colorScheme === 'dark')
    tg?.onEvent('themeChanged', theme)
    return () => tg?.offEvent('themeChanged', theme)
  }, [])

  return (
    <AppRoot appearance={dark ? 'dark' : 'light'} className={'app' + (dark ? ' dark' : '')}>
      <main>
        {authorized && search && journey && !choice && <PullRefresh refresh={refresh} />}
        <header>
          <div className="brand">
            <i>
              <BusFront />
            </i>
            МрояБот
          </div>
          <FullscreenButton {...screen} />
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
          !journey || !directory.data || launch ? (
            <Status
              error={
                directory.error || (routes?.length === 0 ? 'Сейчас нет доступных маршрутов.' : undefined)
              }
              retry={() => setRoutesRevision(routesRevision + 1)}
            />
          ) : (
            <>
              <SearchPanel
                schedule={schedule.data}
                directory={directory.data}
                journey={journey}
                change={select}
              >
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
              {notice && (
                <div className="notice" role="status">
                  {notice}
                  <button className="icon" aria-label="Скрыть сообщение" onClick={() => setNotice('')}>
                    <X />
                  </button>
                </div>
              )}
              <NextTrip
                routes={directory.data.routes}
                revision={revision}
                reverse={reverse}
                open={() => {
                  setMode('booking')
                  go('Поездки')
                }}
              />
              <Filters
                updated={schedule.data?.updated_at}
                filter={filter}
                change={setFilter}
                refresh={refresh}
              />
              {schedule.error && schedule.data ? (
                <div className="stale" role="alert">
                  <div>
                    <strong>Данные могут устареть</strong>
                    <small>{schedule.error}</small>
                  </div>
                  <button className="link" onClick={refresh}>
                    Повторить
                  </button>
                </div>
              ) : (
                schedule.data && <RangeButton journey={journey} filter={filter} refresh={refresh} />
              )}
              {needsDate && findNext}
              {!schedule.data ? (
                <Status rows={4} error={schedule.error} retry={refresh} />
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
                        !s.until &&
                        s.time === trip.time,
                    )
                    return (
                      <button
                        className="row departure"
                        disabled={!!schedule.error}
                        data-next={!schedule.error && nearest === trip}
                        key={trip.id}
                        onClick={() => {
                          haptic()
                          setLaunch(null)
                          setChoice({
                            kind: 'trip',
                            item: journey,
                            trip,
                            watching: watched?.places,
                            minimum: filter.minimum,
                          })
                        }}
                      >
                        <span className="timing">
                          {!schedule.error && nearest === trip && (
                            <small className="next-label">Ближайший</small>
                          )}
                          <strong className="time">{trip.time}</strong>
                          {trip.duration && (
                            <small>
                              ≈ {arrival(trip.time, trip.duration)} · {travelTime(trip.duration)}
                            </small>
                          )}
                        </span>
                        <span className="vehicle">
                          <BusFront />
                          {trip.vehicle || 'Маршрутка'}
                        </span>
                        <span className="cost">
                          {trip.price != null && <strong>{fare(trip.price)}</strong>}
                          <span className={'seats ' + (!free ? 'full' : free < 3 ? 'few' : '')}>
                            <UsersRound />
                            {seats(free)}
                          </span>
                        </span>
                        <span className={'action' + (!free ? ' watch' : '')}>
                          {watched ? (
                            <>
                              <BellRing />
                              {watched.paused || watched.muted ? 'Пауза' : 'Слежу'}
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
              {!needsDate && findNext}
            </>
          )
        ) : tab === 'Профиль' ? (
          <section className="panel">
            <Account />
            <ThemePicker value={appearance} change={setAppearance} />
            <Preferences changed={refresh} />
            {directory.data && <small className="version">МрояБот · {directory.data.version}</small>}
          </section>
        ) : tab === 'Поездки' ? (
          <section className="panel">
            <Account>
              <Trips
                mode={mode}
                reverse={reverse}
                ticketRef={ticketRef}
                change={(m) => {
                  setTicketRef('')
                  setMode(m)
                }}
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
                <p>Выберите рейс, диапазон времени или дату без расписания.</p>
                <button className="action" onClick={() => go('Поиск')}>
                  К расписанию
                  <ArrowRight />
                </button>
              </div>
            ) : (
              <Subscriptions
                items={list}
                remove={(item) => setChoice({ kind: 'remove', item })}
                visit={({ departure, destination, date, time, until, places }) => {
                  setFilter(until ? { from: time, to: until, minimum: places } : defaults)
                  select({ departure, destination, date })
                  go('Поиск')
                }}
                profile={() => go('Профиль')}
                refresh={refresh}
              />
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
