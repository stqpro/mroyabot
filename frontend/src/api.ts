export type Route = [string, string]
export type Directory = { routes: Route[]; today: string; last_day: string; version: string }
export type Trip = { id: number; time: string; free_places: number; vehicle: string }
export type Schedule = { trips: Trip[]; can_follow_date: boolean }
export type Journey = { departure: string; destination: string; date: string }
export type Subscription = Journey & { id: string; time: string; places: number }

interface WebApp {
  initData: string
  colorScheme: 'dark' | 'light'
  ready(): void
  expand(): void
  close(): void
  onEvent(event: 'themeChanged', fn: () => void): void
  offEvent(event: 'themeChanged', fn: () => void): void
}
declare global {
  interface Window {
    Telegram?: { WebApp?: WebApp }
  }
}

export const tg = window.Telegram?.WebApp

export async function request<T>(path: string, method = 'GET', body?: object): Promise<T> {
  const res = await fetch('/api/' + path, {
    method,
    headers: { Authorization: 'tma ' + tg?.initData, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(22000),
  }).catch(() => {
    throw new Error('Проверьте соединение и попробуйте ещё раз.')
  })
  const data = await res.json().catch(() => null)
  if (!res.ok || !data) throw new Error(data?.detail || 'Сервис временно недоступен.')
  return data
}
