import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router'
import { useAgent } from '../agent/state'
import { Empty, Failure, Loading, PageHead, type SaveState } from '../components/ui'
import { Tick } from '../components/Mark'
import { api } from '../lib/api'
import { addDays, BELLS, day, monday, ordinal, period, weekday } from '../lib/format'
import { message, useLoad } from '../lib/hooks'
import type { Lesson } from '../lib/types'

const loadSubs = () => api.substitutions()

export function Substitutions() {
  const { version, openCards } = useAgent()
  const { data, error, retry } = useLoad(loadSubs, version)
  const waiting = openCards.flatMap((c) => (c.kind === 'substitution'
    ? c.card.rows.filter((r) => !r.exists && ((c.draft.selected as string[] | undefined)?.includes(r.row_id) ?? r.selected)).map((r) => ({ ...r, date: c.card.date, reason: c.draft.reason ?? c.card.reason ?? '' })) : []))
  return (
    <>
      <PageHead title="Əvəzetmə" sub="Sorğunun göndərilməsi həmkarınızın razılaşması demək deyil." />
      <div className="two">
        <NewRequest />
        <section>
          {error && <Failure text={error} retry={retry} stale={!!data} />}
          {!data ? !error && <Loading rows={4} /> : !data.length && !waiting.length ? <Empty title="Sorğu yoxdur">Yeni sorğunu soldakı formadan və ya köməkçiyə yazaraq göndərin.</Empty> : (
            <ul className="panel requests" aria-label="Sorğular">
              {waiting.map((r) => (
                <li key={`w${r.row_id}`} data-waiting>
                  <time dateTime={r.date}><b>{Number(r.date.slice(8))}</b>{day(r.date).split(' ')[1]}</time>
                  <div><strong>{r.class_name}, {period(r.period)}</strong><span>{weekday(r.date)}, {BELLS[r.period]}</span></div>
                  <p>{r.reason}</p><span className="chip" data-status="open">Yadda saxlanmayıb</span>
                </li>
              ))}
              {data.map((s) => (
                <li key={s.id}>
                  <time dateTime={s.date}><b>{Number(s.date.slice(8))}</b>{day(s.date).split(' ')[1]}</time>
                  <div><strong>{s.class_name}, {period(s.period)}</strong><span>{weekday(s.date)}, {BELLS[s.period]}</span></div>
                  <p>{s.reason}</p><span className="chip" data-status="saved">Göndərilib</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </>
  )
}

function NewRequest() {
  const { session, changed, version } = useAgent()
  const [params] = useSearchParams()
  const [date, setDate] = useState(params.get('date') ?? '')
  const [off, setOff] = useState<number[]>([])
  const [reason, setReason] = useState('')
  const [tried, setTried] = useState(false)
  const [state, setState] = useState<SaveState>({ kind: 'idle' })
  const today = session?.today
  const weeks = useMemo(() => (today ? [0, 7, 14, 21].map((n) => addDays(monday(today), n)) : []), [today])
  const load = useCallback(async () => (await Promise.all(weeks.map((w) => api.timetable(w)))).flatMap((t) => t.lessons), [weeks])
  const { data } = useLoad(load, version)
  const lessons: Lesson[] = (data ?? []).filter((l) => today && l.date > today && l.date <= addDays(today, 21))
  const dates = [...new Set(lessons.map((l) => l.date))].sort()
  const own = lessons.filter((l) => l.date === date)
  const periods = own.map((l) => l.period).filter((p) => !off.includes(p))
  const saving = state.kind === 'saving'
  useEffect(() => { setOff([]) }, [date])
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setTried(true)
    if (saving || !date || !reason.trim() || !periods.length) return
    setState({ kind: 'saving' })
    try {
      const result = await api.sendSubstitutions({ date, periods, reason: reason.trim() })
      setState({ kind: 'saved', text: result.message })
      setReason('')
      setDate('')
      setTried(false)
      changed()
    } catch (err) {
      setState({ kind: 'error', text: `Sorğu göndərilmədi. ${message(err)}` })
    }
  }
  return (
    <form className="panel form" data-help="substitution-new" onSubmit={submit} noValidate>
      <h2>Yeni sorğu</h2>
      <fieldset disabled={saving}>
        <label><span>Tarix</span>
          <select className="field" value={date} aria-invalid={tried && !date} onChange={(e) => { setDate(e.target.value); setState({ kind: 'idle' }) }}>
            <option value="" disabled>Dərs gününü seçin</option>
            {dates.map((d) => <option key={d} value={d}>{day(d)}, {weekday(d).toLocaleLowerCase('az')}</option>)}
          </select>
        </label>
        {tried && !date && <p className="error-text">Tarixi seçin.</p>}
        {own.length > 0 && (
          <div className="picks" role="group" aria-label="Dərslər">
            {own.map((l) => (
              <label key={l.lesson_id}>
                <input type="checkbox" checked={!off.includes(l.period)} onChange={() => setOff((o) => (o.includes(l.period) ? o.filter((p) => p !== l.period) : [...o, l.period]))} />
                <span><b>{l.class_name}</b>{ordinal(l.period)} dərs</span>
              </label>
            ))}
          </div>
        )}
        <label><span>Səbəb</span><input className="field" value={reason} maxLength={200} aria-invalid={tried && !reason.trim()} onChange={(e) => { setReason(e.target.value); if (state.kind !== 'idle') setState({ kind: 'idle' }) }} /></label>
        {tried && !reason.trim() && <p className="error-text">Səbəbi yazın.</p>}
        <button className="button primary" data-help="substitution-send">{saving ? 'Göndərilir…' : periods.length ? `${periods.length} sorğunu göndər` : 'Sorğunu göndər'}</button>
      </fieldset>
      <p role="status">{state.kind === 'saved' ? <span className="ok"><Tick /> {state.text}</span> : state.kind === 'error' && <span className="error-text">{state.text}</span>}</p>
    </form>
  )
}
