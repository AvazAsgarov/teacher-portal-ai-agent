import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { flushSync } from 'react-dom'
import { api } from '../lib/api'
import { message, useLoad } from '../lib/hooks'
import { sendWave, silk } from '../lib/silk'
import type { AgentEvent, Answer, Applied, CardOf, ChatBody, Question, Session, Status, Timetable } from '../lib/types'

export type CardStatus = 'open' | 'saving' | 'saved' | 'superseded' | 'cancelled' | 'undoing' | 'undone'
/** What the teacher changed on a card. Kept here, so it survives moving between pages. */
export interface Draft {
  selected?: (number | string)[]
  statuses?: Record<string, Status>
  reason?: string
  scores?: Record<string, { action?: 'accept' | 'skip'; student_id?: number | null; text?: string }>
}
export type CardItem = { type: 'card'; status: CardStatus; draft: Draft; result?: Applied; error?: string } & CardOf
export type Item =
  | { type: 'text'; text: string }
  | ({ type: 'answer' } & Answer)
  | { type: 'choice'; questions: Question[]; answered?: Record<string, string> }
  | { type: 'guide'; article: string }
  | { type: 'error'; text: string }
  | CardItem
export interface Turn {
  id: number; text: string; file?: string; steps: string[]; items: Item[]
  running: boolean; stopped?: boolean
  /** This turn is the answer to a question, not a new sentence. */
  picked?: boolean
}
export interface Attached { id: string; name: string; rows: number }

interface Agent {
  session?: Session; sessionError?: string; retrySession: () => void
  today?: Timetable
  /** First and last names in the teacher's own classes. */
  names: string[]
  turns: Turn[]; busy: boolean
  queued: boolean; draft: string; setDraft: (v: string) => void
  file: Attached | null; attach: (f: File) => Promise<void>; detach: () => void; uploading: string | null; fileError: string; clearFileError: () => void
  send: (text?: string) => void; answer: (turn: number, item: number, values: Record<string, string>) => void; stop: () => void; reset: () => void
  edit: (id: number, patch: (d: Draft) => Draft) => void
  confirm: (id: number, edits: Parameters<typeof api.confirm>[1]) => void; cancel: (id: number) => void; undo: (id: number) => void
  /** Grows whenever saved data changed; pages reload on it. */
  version: number; changed: () => void
  sheet: boolean; setSheet: (v: boolean) => void
  openCards: CardItem[]
}
const Context = createContext<Agent | null>(null)
export const useAgent = () => useContext(Context)!

/** Animates the field between its two places where the browser can. */
export function moveView(change: () => void): Promise<void> | void {
  if (!document.startViewTransition || matchMedia('(prefers-reduced-motion: reduce)').matches) return change()
  const move = document.startViewTransition(() => flushSync(change))
  move.ready.catch(() => {}) // skipped, for example in a hidden tab: the change itself is still made
  return move.updateCallbackDone
}

const loadSession = () => api.session()
const loadToday = () => api.timetable()

const READABLE = 450 // ms

export function AgentProvider({ children }: { children: ReactNode }) {
  const session = useLoad(loadSession)
  const [version, setVersion] = useState(0)
  const today = useLoad(loadToday, version)
  const [names, setNames] = useState<string[]>([])
  const classes = session.data?.classes
  useEffect(() => {
    if (!classes) return
    // Only for lighting up names while the agent works, so a failure is not worth a word.
    void Promise.all(classes.map((c) => api.attendance(c)))
      .then((sheets) => setNames(sheets.flatMap((s) => s.lessons[0]?.rows.flatMap((r) => r.name.split(' ')) ?? [])))
      .catch(() => {})
  }, [classes])
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const [file, setFile] = useState<Attached | null>(null)
  const [uploading, setUploading] = useState<string | null>(null)
  const [fileError, setFileError] = useState('')
  // Enter was pressed while the file was still being read: send as soon as it is ready.
  const [queued, setQueued] = useState(false)
  const [sheet, setSheet] = useState(false)
  const [busy, setBusy] = useState(false)
  const conversation = useRef<Promise<string> | null>(null)
  const running = useRef<AbortController | null>(null)
  const nextId = useRef(1)
  // Guards that must hold between two clicks of the same frame.
  const saving = useRef(new Set<number>())
  const turnsRef = useRef(turns)
  useEffect(() => { turnsRef.current = turns }, [turns])

  const changed = useCallback(() => setVersion((v) => v + 1), [])
  const patchTurn = useCallback((id: number, f: (t: Turn) => Turn) => setTurns((ts) => ts.map((t) => (t.id === id ? f(t) : t))), [])
  const patchCard = useCallback((id: number, f: (c: CardItem) => CardItem) => setTurns((ts) => ts.map((t) => ({
    ...t, items: t.items.map((i) => (i.type === 'card' && i.card.proposal_id === id ? f(i) : i)),
  }))), [])

  const run = useCallback(async (label: string, body: Omit<ChatBody, 'conversation_id'>, attached: Attached | null) => {
    if (running.current) return
    const control = new AbortController()
    running.current = control
    const id = nextId.current++
    const giveBack = () => {
      if (!body.text) return
      setDraft((d) => d || body.text!)
      if (attached) setFile((f) => f ?? attached)
    }
    const begin = () => {
      setBusy(true)
      setDraft('')
      setFile(null)
      setTurns((ts) => [...ts, { id, text: label, file: attached?.name, steps: [], items: [], running: true, picked: !!body.choices }])
    }
    if (turnsRef.current.length) begin()
    else moveView(begin)
    silk.mood = 'work'
    // A step stays long enough to be read, even when the server is faster.
    const pace = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : READABLE
    let shown: Promise<void> = Promise.resolve()
    const onEvent = (e: AgentEvent) => {
      shown = shown.then(async () => {
        // The first result replaces the working stage: the sentence travels to its new place.
        const first = e.type !== 'step' && e.type !== 'done' && !turnsRef.current.find((t) => t.id === id)?.items.length
        await (first ? moveView(() => show(e)) : show(e))
        if (e.type === 'step' && pace && !control.signal.aborted) await new Promise((r) => setTimeout(r, pace))
      })
    }
    const show = (e: AgentEvent) => {
      if (control.signal.aborted) return
      if (e.type === 'step') return patchTurn(id, (t) => ({ ...t, steps: [...t.steps, e.label] }))
      if (e.type === 'done') return
      if (e.type === 'error') { giveBack(); return patchTurn(id, (t) => ({ ...t, items: [...t.items, { type: 'error', text: e.message }] })) }
      if (e.type === 'card') {
        setTurns((ts) => ts.map((t) => {
          // A new card of the same kind replaces the open one.
          const items = t.items.map((i): Item => (i.type === 'card' && i.kind === e.kind && i.status === 'open' ? { ...i, status: 'superseded', error: undefined } : i))
          return t.id === id ? { ...t, items: [...items, { ...e, status: 'open', draft: {} }] } : { ...t, items }
        }))
        return
      }
      patchTurn(id, (t) => ({ ...t, items: [...t.items, e] }))
    }
    let stopped = false
    try {
      conversation.current ??= api.newConversation().then((c) => c.conversation_id)
      const conversation_id = await conversation.current.catch((e) => { conversation.current = null; throw e })
      await api.chat({ ...body, conversation_id }, onEvent, control.signal)
      await shown
      stopped = control.signal.aborted
    } catch (e) {
      await shown
      giveBack()
      stopped = control.signal.aborted
      if (!stopped) patchTurn(id, (t) => ({ ...t, items: [...t.items, { type: 'error', text: message(e) }] }))
    }
    patchTurn(id, (t) => ({ ...t, running: false, stopped }))
    if (running.current === control) {
      running.current = null
      silk.mood = 'rest'
      setBusy(false)
    }
  }, [patchTurn])

  const send = useCallback((text?: string) => {
    const said = (text ?? draft).trim()
    if (!said) return
    if (uploading) return setQueued(true)
    void run(said, { text: said, ...(file && { file_id: file.id }) }, file)
  }, [draft, file, run, uploading])

  useEffect(() => {
    if (!queued || uploading) return
    setQueued(false)
    if (file) send()
  }, [file, queued, send, uploading])

  const answer = useCallback((turnId: number, index: number, values: Record<string, string>) => {
    if (running.current) return
    const item = turnsRef.current.find((t) => t.id === turnId)?.items[index]
    if (item?.type !== 'choice' || item.answered) return
    patchTurn(turnId, (t) => ({ ...t, items: t.items.map((i, n) => (n === index && i.type === 'choice' ? { ...i, answered: values } : i)) }))
    void run(turnsRef.current.find((t) => t.id === turnId)!.text, { choices: values }, null)
  }, [patchTurn, run])

  const stop = useCallback(() => running.current?.abort(), [])
  const reset = useCallback(() => {
    running.current?.abort()
    running.current = null
    conversation.current = null
    silk.mood = 'rest'
    moveView(() => { setTurns([]); setBusy(false); setSheet(false); setDraft(''); setFile(null); setQueued(false) })
  }, [])

  const attach = useCallback(async (f: File) => {
    setFileError('')
    if (!/\.xlsx$/i.test(f.name)) return setFileError('Yalnız .xlsx faylı əlavə etmək olar.')
    setUploading(f.name)
    try {
      const up = await api.upload(f)
      setFile({ id: up.file_id, name: up.name, rows: up.rows })
    } catch (e) {
      setFileError(`Fayl yüklənmədi. ${message(e)}`)
    } finally {
      setUploading(null)
    }
  }, [])

  const once = useCallback(async (id: number, work: () => Promise<void>) => {
    if (saving.current.has(id)) return
    saving.current.add(id)
    try { await work() } finally { saving.current.delete(id) }
  }, [])
  const find = (id: number) => turnsRef.current.flatMap((t) => t.items).find((i): i is CardItem => i.type === 'card' && i.card.proposal_id === id)

  const confirm = useCallback((id: number, edits: Parameters<typeof api.confirm>[1]) => void once(id, async () => {
    if (find(id)?.status !== 'open') return
    patchCard(id, (c) => ({ ...c, status: 'saving', error: undefined }))
    try {
      const result = await api.confirm(id, edits)
      patchCard(id, (c) => ({ ...c, status: 'saved', result }))
      sendWave()
      changed()
    } catch (e) {
      patchCard(id, (c) => ({ ...c, status: 'open', error: `Yadda saxlanılmadı. ${message(e)}` }))
    }
  }), [changed, once, patchCard])
  const cancel = useCallback((id: number) => void once(id, async () => {
    if (find(id)?.status !== 'open') return
    try {
      await api.cancel(id)
      patchCard(id, (c) => ({ ...c, status: 'cancelled', error: undefined }))
    } catch (e) {
      patchCard(id, (c) => ({ ...c, error: message(e) }))
    }
  }), [once, patchCard])
  const undo = useCallback((id: number) => void once(id, async () => {
    const journalId = find(id)?.result?.journal_id
    if (!journalId || find(id)?.status !== 'saved') return
    patchCard(id, (c) => ({ ...c, status: 'undoing', error: undefined }))
    try {
      await api.undo(journalId)
      patchCard(id, (c) => ({ ...c, status: 'undone' }))
      changed()
    } catch (e) {
      patchCard(id, (c) => ({ ...c, status: 'saved', error: message(e) }))
    }
  }), [changed, once, patchCard])
  const edit = useCallback((id: number, patch: (d: Draft) => Draft) => patchCard(id, (c) => (c.status === 'open' ? { ...c, draft: patch(c.draft), error: undefined } : c)), [patchCard])

  const openCards = useMemo(() => turns.flatMap((t) => t.items).filter((i): i is CardItem => i.type === 'card' && (i.status === 'open' || i.status === 'saving')), [turns])
  return (
    <Context value={{
      session: session.data, sessionError: session.error, retrySession: session.retry, today: today.data, names,
      turns, busy, queued, draft, setDraft, file, attach, detach: () => setFile(null), uploading, fileError, clearFileError: () => setFileError(''),
      send, answer, stop, reset, edit, confirm, cancel, undo, version, changed, sheet, setSheet, openCards,
    }}>{children}</Context>
  )
}
