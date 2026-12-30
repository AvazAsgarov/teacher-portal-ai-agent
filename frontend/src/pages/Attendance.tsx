import { useCallback, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { cellStatus, selectedLessons } from '../agent/AttendanceCard'
import { useAgent } from '../agent/state'
import { ClassTabs, Empty, Failure, Loading, PageHead, SaveBar, Segmented, STATUS_OPTIONS, type SaveState } from '../components/ui'
import { api } from '../lib/api'
import { day, period, STATUS_LABEL, STATUSES, weekday } from '../lib/format'
import { message, useLoad, useUnsaved } from '../lib/hooks'
import type { AttendanceSheet, Status } from '../lib/types'

type LessonSheet = AttendanceSheet['lessons'][number]

export function Attendance() {
  const name = useParams().class!
  const [params] = useSearchParams()
  const date = params.get('date') ?? undefined
  return <AttendancePage key={`${name}|${date}`} name={name} date={date} />
}

function AttendancePage({ name, date }: { name: string; date?: string }) {
  const { session, version } = useAgent()
  const [params] = useSearchParams()
  const load = useCallback(() => api.attendance(name, date), [name, date])
  const { data, error, retry } = useLoad(load, version)
  const lesson = data?.lessons.find((l) => String(l.lesson_id) === params.get('lesson')) ?? data?.lessons[0]
  return (
    <>
      <PageHead title={`Davamiyyət, ${name}`} sub={data && `${day(data.date)}, ${weekday(data.date).toLocaleLowerCase('az')}`}>
        <ClassTabs base="/attendance" classes={session?.classes ?? []} />
      </PageHead>
      {error && <Failure text={error} retry={retry} stale={!!data} />}
      {!data ? !error && <Loading rows={10} /> : !lesson
        ? <Empty title="Bu gün bu siniflə dərsiniz yoxdur">Dərs günlərini <Link to="/timetable">cədvəldə</Link> görə bilərsiniz.</Empty>
        // A new key after each save elsewhere: the sheet starts again from what the server holds.
        : <Sheet key={`${lesson.lesson_id}|${JSON.stringify(lesson.rows)}|${lesson.saved}`} lesson={lesson} data={data} />}
    </>
  )
}

function Sheet({ lesson, data }: { lesson: LessonSheet; data: AttendanceSheet }) {
  const { changed, openCards } = useAgent()
  const [params] = useSearchParams()
  const [rows, setRows] = useState(lesson.rows)
  const [all, setAll] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [state, setState] = useState<SaveState>(() => saved.get(lesson.lesson_id) ?? { kind: 'idle' })
  const saving = state.kind === 'saving'
  useUnsaved(dirty, saving)

  // What an open card proposes for this very lesson is shown on the page, marked as not saved.
  const proposed = new Map<number, Status>()
  for (const item of openCards) if (item.kind === 'attendance' && item.card.date === data.date && selectedLessons(item.card, item.draft).includes(lesson.lesson_id))
    for (const r of item.card.lessons.find((l) => l.lesson_id === lesson.lesson_id)?.rows ?? []) proposed.set(r.student_id, cellStatus(r, item.draft))

  const edit = (id: number, patch: { status?: Status; note?: string }) => {
    if (saving) return
    setRows((rs) => rs.map((r) => (r.student_id === id ? { ...r, ...patch } : r)))
    setDirty(true)
    setState({ kind: 'idle' })
  }
  const save = async () => {
    if (saving) return
    setState({ kind: 'saving' })
    try {
      const result = await api.saveAttendance({
        date: data.date, class_name: data.class_name, periods: all ? data.lessons.map((l) => l.period) : [lesson.period],
        // null keeps a saved note, "" clears it.
        rows: rows.map((r, i) => ({ student_id: r.student_id, status: r.status, note: r.note === lesson.rows[i].note ? null : (r.note ?? '').trim() })),
      })
      setDirty(false)
      const next: SaveState = { kind: 'saved', text: result.message }
      saved.clear()
      saved.set(lesson.lesson_id, next)
      setTimeout(() => saved.clear(), 4000)
      setState(next)
      changed()
    } catch (e) {
      setState({ kind: 'error', text: `Yadda saxlanılmadı. ${message(e)}` })
    }
  }
  const counts = STATUSES.map((s) => [s, rows.filter((r) => r.status === s).length] as const).filter(([, n]) => n > 0)
  const query = (id: number) => { const p = new URLSearchParams(params); p.set('lesson', String(id)); return `?${p}` }
  return (
    <>
      <div className="sub-tools">
        <nav className="tabs" aria-label="Dərs">
          {data.lessons.map((l) => <Link key={l.lesson_id} to={query(l.lesson_id)} aria-current={l === lesson ? 'page' : undefined}>{period(l.period)}</Link>)}
        </nav>
        {!lesson.saved && <span className="chip" data-status="open">Yadda saxlanmayıb</span>}
      </div>
      <ol className="panel roster" data-lesson={lesson.lesson_id}>
        {rows.map((r, i) => {
          const wish = proposed.get(r.student_id)
          return (
            <li key={r.student_id} data-status={r.status}>
              <span className="num">{i + 1}</span>
              <span className="who">{r.name}
                {wish && wish !== r.status && <small className="proposal">Köməkçinin təklifi: {STATUS_LABEL[wish]}. Yadda saxlanmayıb</small>}</span>
              <div data-help={i === 0 ? 'attendance-status' : undefined}>
                <Segmented name={`s-${r.student_id}`} label={`${r.name}, status`} value={r.status} options={STATUS_OPTIONS} disabled={saving} onChange={(status) => edit(r.student_id, { status })} />
              </div>
              <input className="field plain" aria-label={`${r.name}, qeyd`} placeholder="Qeyd" value={r.note ?? ''} maxLength={200} readOnly={saving} onChange={(e) => edit(r.student_id, { note: e.target.value })} />
            </li>
          )
        })}
      </ol>
      <SaveBar state={state} idle={<>{counts.map(([s, n]) => `${STATUS_LABEL[s]}: ${n}`).join('  ·  ')}{dirty && <strong className="unsaved">Dəyişiklik yadda saxlanmayıb</strong>}</>}>
        {data.lessons.length > 1 && (
          <label className="check"><input type="checkbox" checked={all} disabled={saving} onChange={(e) => setAll(e.target.checked)} /><span>{data.lessons.length} dərsin hamısına</span></label>
        )}
        <button className="button primary" data-help="attendance-save" onClick={save} disabled={saving}>Yadda saxla</button>
      </SaveBar>
    </>
  )
}

/** The sheet restarts after a save; the message must outlive it. */
const saved = new Map<number, SaveState>()
