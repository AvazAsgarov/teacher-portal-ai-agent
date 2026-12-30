import { useCallback, useState } from 'react'
import { CaretLeft, CaretRight } from '@phosphor-icons/react'
import { Link } from 'react-router'
import { useAgent } from '../agent/state'
import { Tick } from '../components/Mark'
import { Empty, Failure, Loading, PageHead } from '../components/ui'
import { api } from '../lib/api'
import { addDays, day, period, weekday } from '../lib/format'
import { useLoad } from '../lib/hooks'

const ROW = 76

export function TimetablePage() {
  const { version } = useAgent()
  const [week, setWeek] = useState<string>()
  const load = useCallback(() => api.timetable(week), [week])
  const { data, error, retry } = useLoad(load, version)
  const days = data ? [0, 1, 2, 3, 4].map((n) => addDays(data.week_start, n)) : []
  const periods = data ? Array.from({ length: Math.max(4, ...data.lessons.map((l) => l.period)) }, (_, i) => i + 1) : []
  return (
    <>
      <PageHead title="Cədvəl" sub={data && `${day(days[0])} – ${day(days[4])}`}>
        {data && (
          <div className="stepper">
            <button aria-label="Əvvəlki həftə" onClick={() => setWeek(addDays(data.week_start, -7))}><CaretLeft weight="bold" /></button>
            <button onClick={() => setWeek(undefined)}>Bu həftə</button>
            <button aria-label="Növbəti həftə" onClick={() => setWeek(addDays(data.week_start, 7))}><CaretRight weight="bold" /></button>
          </div>
        )}
      </PageHead>
      {error && <Failure text={error} retry={retry} stale={!!data} />}
      {!data ? !error && <Loading /> : !data.lessons.length ? <Empty title="Bu həftə dərsiniz yoxdur">Başqa həftəyə yuxarıdakı oxlarla keçin.</Empty> : (
        <div className="panel week" data-help="timetable" style={{ '--row': `${ROW}px`, '--rows': periods.length } as React.CSSProperties}>
          <div className="week-times">{periods.map((p) => {
            const l = data.lessons.find((x) => x.period === p)
            return <span key={p}><b>{l?.starts_at ?? p}</b>{l?.ends_at}</span>
          })}</div>
          {days.map((d) => (
            <section key={d} data-today={d === data.today || undefined}>
              <h2>{weekday(d)}<small>{day(d)}{d === data.today && ', bu gün'}</small></h2>
              <div className="week-day">
                {data.lessons.filter((l) => l.date === d).map((l) => {
                  const future = d > data.today
                  return (
                    <Link key={l.lesson_id} className="lesson" data-class={l.class_name} data-saved={l.attendance_saved || undefined} style={{ gridRow: l.period }}
                      aria-label={`${l.class_name}, ${period(l.period)}, ${day(d)}`}
                      to={future ? `/substitutions?date=${d}` : `/attendance/${l.class_name}?date=${d}&lesson=${l.lesson_id}`}>
                      <strong>{l.class_name}</strong>
                      <span>{l.attendance_saved ? <><Tick size={14} /> yazılıb</> : future ? period(l.period) : 'yazılmayıb'}</span>
                    </Link>
                  )
                })}
              </div>
            </section>
          ))}
        </div>
      )}
    </>
  )
}
