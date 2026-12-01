import { useEffect, useState } from 'react'
import { api, ApiError } from './api'
import type { Label } from './i18n'

export function errorLabel(error: unknown): Label {
  if (error instanceof ApiError) {
    if ([400, 401, 413, 415, 422].includes(error.status)) return 'invalid'
    if ([403, 404].includes(error.status)) return 'unavailable'
    if (error.status === 409) return 'duplicate'
    if (error.status === 429) return 'slowDown'
  }
  return 'genericError'
}

export function useResource<T>(path: string | null, revision: number) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: Label }>({ path: null })
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    setState((previous) => previous.path === path ? previous : { path })
    api<T>(path, { signal: controller.signal }).then(
      (data) => { if (!controller.signal.aborted) setState({ path, data }) },
      (error) => { if (!controller.signal.aborted) setState({ path, error: errorLabel(error) }) },
    )
    return () => controller.abort()
  }, [path, revision])
  return state.path === path ? state : { path }
}
