import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { AppRoot, Spinner } from '@telegram-apps/telegram-ui'
import {
  ArrowRight,
  Bell,
  BellRing,
  BusFront,
  ChevronRight,
  Clock3,
  RefreshCw,
  Search,
  Send,
  Trash2,
  UsersRound,
} from 'lucide-react'
import '@telegram-apps/telegram-ui/dist/styles.css'
import '@fontsource-variable/manrope'
import './style.css'
import { request, tg, type Directory, type Journey, type Schedule, type Subscription } from './api'
import { dayLabel, seats, SearchPanel, Details, type Choice } from './components'

function useData<T>(path: string | null, revision: number): { data?: T; error?: string } {
  const [state, set] = useState<{ key: string; data?: T; error?: string }>()
  const key = path + ':' + revision
  useEffect(() => {
    if (!path) return
    let active = true
    request<T>(path)
      .then((data) => active && set({ key, data }))
      .catch((error) => active && set({ key, error: error.message }))
    return () => {
      active = false
    }
  }, [path, key])
  return state?.key === key ? state : {}
}

function Status({ error, retry }: { error?: string; retry: () => void }) {
  return (
    <div className="empty" role="status">
      {error ? (
        <>
          <p>{error}</p>
          <button className="action" onClick={retry}>
            <RefreshCw />
            Повторить
          </button>
        </>
      ) : (
        <Spinner size="m" />
      )}
    </div>
  )
}

function App() {
  const [dark, setDark] = useState(tg?.colorScheme === 'dark')
  const [search, setSearch] = useState(true)
  const [selected, setSelected] = useState<Journey>()
  const [choice, setChoice] = useState<Choice>()
  const [revision, setRevision] = useState(0)
  const refresh = () => setRevision((value) => value + 1)
  const [routesRevision, setRoutesRevision] = useState(0)
  const authorized = !!tg?.initData
  const directory = useData<Directory>(authorized ? 'routes' : null, routesRevision)
  const subscriptions = useData<Subscription[]>(authorized ? 'subscriptions' : null, revision)
  const routes = directory.data?.routes
  const initial = routes?.find(([a, b]) => a === 'Минск' && b === 'Слоним') ?? routes?.[0]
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
  )
  const list = subscriptions.data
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
            <nav>
              <button aria-pressed={search} onClick={() => setSearch(true)}>
                <Search />
                Рейсы
              </button>
              <button
                aria-pressed={!search}
                onClick={() => {
                  setSearch(false)
                  refresh()
                }}
              >
                <Bell />
                Подписки{!!list?.length && <b>{list.length}</b>}
              </button>
            </nav>
          )}
        </header>
        <div className="hero">
          <h1>{search ? 'Куда едем?' : 'Подписки'}</h1>
          <span>{search ? 'Маршрутки по Беларуси' : 'Уведомления в Telegram'}</span>
        </div>
        {!authorized ? (
          <div className="empty login">
            <Send />
            <h2>Откройте Мрою в Telegram</h2>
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
              <SearchPanel directory={directory.data} journey={journey} change={setSelected} />
              <div className="title">
                <h2>Расписание</h2>
                <span>
                  <Clock3 />
                  Время минское
                </span>
                <button className="icon" aria-label="Обновить расписание" onClick={refresh}>
                  <RefreshCw />
                </button>
              </div>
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
              ) : (
                <div className="rows">
                  {schedule.data.trips.map((trip) => {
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
                          setChoice({ kind: 'trip', item: journey, trip, watching: watched?.places })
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
                              Следить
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
        ) : (
          <div className="subscriptions">
            {!list ? (
              <Status error={subscriptions.error} retry={refresh} />
            ) : !list.length ? (
              <div className="empty">
                <Bell />
                <h2>Подписок пока нет</h2>
                <p>Выберите рейс, на который не хватает мест, или дату без расписания.</p>
                <button className="action" onClick={() => setSearch(true)}>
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
        {choice && <Details choice={choice} close={() => setChoice(undefined)} refresh={refresh} />}
      </main>
    </AppRoot>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
