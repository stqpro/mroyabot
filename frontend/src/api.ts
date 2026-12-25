export type Route = [string, string]
export type SavedRoutes = { favorites: Route[]; recent: Route[] }
export type TicketMode = 'booking' | 'reserve' | 'archive'
export type Directory = SavedRoutes & {
  routes: Route[]
  today: string
  last_day: string
  version: string
}
export type Day = {
  date: string
  status: 'available' | 'full' | 'empty' | 'unknown'
  max_places?: number
}
export type Trip = {
  price: number | null
  duration: number | null
  id: number
  time: string
  free_places: number
  vehicle: string
}
export type Schedule = { updated_at: string; trips: Trip[]; can_follow_date: boolean }
export type Journey = { departure: string; destination: string; date: string }
export type NextTicket = Journey & { time: string; pickup: string }
export type NotificationTarget = Journey & {
  until?: string
  time: string
  trip_id: number | null
  places: number
}
export type Subscription = Journey & {
  paused: boolean
  muted: boolean
  until: string
  id: string
  time: string
  places: number
}

type WebAppEvent = 'themeChanged' | 'fullscreenChanged' | 'fullscreenFailed'
type WebAppListener = (event?: { error?: string }) => void

interface WebApp {
  initData: string
  initDataUnsafe?: { start_param?: string }
  isVersionAtLeast?(version: string): boolean
  BackButton?: {
    show(): void
    hide(): void
    onClick(fn: () => void): void
    offClick(fn: () => void): void
  }
  HapticFeedback?: {
    selectionChanged(): void
    notificationOccurred(kind: 'success' | 'error'): void
  }
  enableClosingConfirmation?(): void
  disableClosingConfirmation?(): void
  colorScheme: 'dark' | 'light'
  openTelegramLink?(url: string): void
  ready(): void
  expand(): void
  isFullscreen?: boolean
  requestFullscreen?(): void
  exitFullscreen?(): void
  setHeaderColor?(color: string): void
  close(): void
  onEvent(event: WebAppEvent, fn: WebAppListener): void
  offEvent(event: WebAppEvent, fn: WebAppListener): void
}
declare global {
  interface Window {
    Telegram?: { WebApp?: WebApp }
  }
}

export const tg = window.Telegram?.WebApp

export async function request<T>(path: string, method = 'GET', body?: object): Promise<T> {
  const changesTicket = path === 'orders/confirm' || (method === 'DELETE' && path.startsWith('tickets/'))
  const fallback = changesTicket
    ? 'Ответ не получен. Проверьте раздел «Поездки» перед повторной попыткой.'
    : 'Сервис временно недоступен. Проверьте соединение.'
  const res = await fetch('/api/' + path, {
    method,
    headers: { Authorization: 'tma ' + tg?.initData, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(changesTicket ? 75000 : path === 'orders/preview' ? 55000 : 30000),
  }).catch(() => {
    throw new Error(fallback)
  })
  const data = await res.json().catch(() => null)
  if (!res.ok || !data) throw new Error(data?.detail || fallback)
  return data
}
