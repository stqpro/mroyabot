import { useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { request } from './api'
export function useData<T>(
  path: string | null,
  revision = 0,
  keepPrevious = false,
  retainOnError = false,
): { data?: T; error?: string } {
  const [state, set] = useState<{ key: string; data?: T; error?: string }>()
  const key = keepPrevious ? (path ?? '') : path + ':' + revision
  useEffect(() => {
    if (!path) {
      set(undefined)
      return
    }
    let active = true
    request<T>(path)
      .then((data) => active && set({ key, data }))
      .catch(
        (error) =>
          active &&
          set((previous) => ({
            key,
            error: error.message,
            data: retainOnError && previous?.key === key ? previous.data : undefined,
          })),
      )
    return () => {
      active = false
    }
  }, [path, revision, key, retainOnError])
  return path && state?.key === key ? state : {}
}

export function Status({
  error,
  retry,
  rows = 2,
}: {
  error?: string
  retry: () => void
  rows?: number
}) {
  if (!error)
    return (
      <div className="skeletons" role="status" aria-label="Загрузка" aria-busy="true">
        {Array.from({ length: rows }, (_, i) => (
          <div className="skeleton" key={i}>
            <span className="shimmer" />
            <span className="shimmer" />
            <span className="shimmer" />
          </div>
        ))}
      </div>
    )
  return (
    <div className="empty" role="status">
      <p>{error}</p>
      <button className="action" onClick={retry}>
        <RefreshCw />
        Повторить
      </button>
    </div>
  )
}
