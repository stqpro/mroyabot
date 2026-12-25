import { useEffect, useState } from 'react'
import { Spinner } from '@telegram-apps/telegram-ui'
import { RefreshCw } from 'lucide-react'
import { request } from './api'
export function useData<T>(
  path: string | null,
  revision = 0,
  keepPrevious = false,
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
      .catch((error) => active && set({ key, error: error.message }))
    return () => {
      active = false
    }
  }, [path, revision, key])
  return path && state?.key === key ? state : {}
}

export function Status({ error, retry }: { error?: string; retry: () => void }) {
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
