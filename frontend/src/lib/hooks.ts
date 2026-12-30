import { useCallback, useEffect, useState } from 'react'
import { useBlocker } from 'react-router'
import { ApiError } from './error'

export const message = (e: unknown) => (e instanceof ApiError ? e.message : 'Gözlənilməz xəta baş verdi. Yenidən cəhd edin.')

/** Loads on mount and whenever `version` changes. A failed reload keeps the old data beside the error. `load` must be stable. */
export function useLoad<T>(load: () => Promise<T>, version = 0) {
  const [state, setState] = useState<{ data?: T; error?: string }>({})
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    load().then(
      (data) => current && setState({ data }),
      (e) => current && setState((s) => ({ data: s.data, error: message(e) })),
    )
    return () => { current = false }
  }, [load, attempt, version])
  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  return { ...state, retry }
}

export const LEAVE = 'Yadda saxlanmamış dəyişikliklər itəcək. Davam edilsin?'

/** Asks before unsaved edits are lost; stays on the page while a save is running. */
export function useUnsaved(dirty: boolean, saving: boolean) {
  // Asked inside the predicate: an effect would ask twice under StrictMode.
  const blocker = useBlocker(useCallback(() => saving || (dirty && !window.confirm(LEAVE)), [dirty, saving]))
  useEffect(() => { if (blocker.state === 'blocked') blocker.reset() }, [blocker])
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
}
