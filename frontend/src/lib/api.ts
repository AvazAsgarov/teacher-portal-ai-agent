import { ApiError, serverMessage } from './error'
import { readEvents } from './sse'
import type { Api } from './types'

const TIMEOUT = 20_000
const CHAT_TIMEOUT = 60_000

async function send(path: string, init: RequestInit = {}, timeout = TIMEOUT): Promise<Response> {
  const limit = AbortSignal.timeout(timeout)
  const signal = init.signal ? AbortSignal.any([init.signal, limit]) : limit
  let res: Response
  try {
    res = await fetch(`/api${path}`, { ...init, signal })
  } catch (e) {
    if (init.signal?.aborted) throw e
    throw new ApiError(limit.aborted ? 'Server vaxtında cavab vermədi. Yenidən cəhd edin.' : 'Serverlə əlaqə yoxdur.')
  }
  if (!res.ok) throw new ApiError(serverMessage(await res.json().catch(() => null), res.status))
  return res
}

const get = async <T>(path: string) => (await send(path)).json() as Promise<T>
const post = async <T>(path: string, body: unknown = {}) =>
  (await send(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json() as Promise<T>
const cls = encodeURIComponent

const http: Api = {
  session: () => get('/session'),
  timetable: (week) => get(`/timetable${week ? `?week=${week}` : ''}`),
  attendance: (name, date) => get(`/classes/${cls(name)}/attendance${date ? `?date=${date}` : ''}`),
  saveAttendance: (body) => post('/manual/attendance', body),
  scores: (name) => get(`/classes/${cls(name)}/scores`),
  saveScores: (body) => post('/manual/scores', body),
  substitutions: () => get('/substitutions'),
  sendSubstitutions: (body) => post('/manual/substitutions', body),
  journal: () => get('/journal'),
  undo: (id) => post(`/journal/${id}/undo`),
  confirm: (id, edits) => post(`/proposals/${id}/confirm`, edits),
  cancel: (id) => post(`/proposals/${id}/cancel`),
  newConversation: () => post('/conversations'),
  chat: async (body, onEvent, signal) => {
    const res = await send('/chat', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
    }, CHAT_TIMEOUT)
    try {
      await readEvents(res.body!, onEvent)
    } catch (e) {
      if (e instanceof ApiError || signal.aborted) throw e
      throw new ApiError('Əlaqə kəsildi. Yenidən cəhd edin.')
    }
  },
  upload: async (file) => (await send(`/files?name=${cls(file.name)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
  })).json(),
  transcribe: async (audio) => (await send('/transcribe', {
    method: 'POST', headers: { 'Content-Type': audio.type || 'audio/webm' }, body: audio,
  }, 40_000)).json(),
  help: (id) => get(`/help/${cls(id)}`),
  runs: () => get('/runs'),
  rate: (id, rating, comment) => post(`/runs/${id}/rating`, { rating, comment }),
}

export const FIXTURES = import.meta.env.VITE_FIXTURES === '1'
export const api: Api = FIXTURES ? (await import('./fixtures')).fixtures : http
