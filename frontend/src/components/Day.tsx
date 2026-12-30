import type { CSSProperties } from 'react'
import { Link } from 'react-router'
import { useAgent } from '../agent/state'
import { period } from '../lib/format'
import { Tick } from './Mark'

/** Today's lessons as one line of time. Small in the header, large on home. */
export function Day({ large }: { large?: boolean }) {
  const { today } = useAgent()
  const lessons = today?.lessons.filter((l) => l.date === today.today) ?? []
  if (!lessons.length) return null
  return (
    <ol className={large ? 'day large' : 'day'} aria-label="Bu günün dərsləri" data-help={large ? 'timetable' : undefined}>
      {lessons.map((l, i) => (
        <li key={l.lesson_id} style={{ '--i': i } as CSSProperties} data-saved={l.attendance_saved}>
          <Link to={`/attendance/${l.class_name}?lesson=${l.lesson_id}`}
            aria-label={`${period(l.period)}, ${l.class_name}, ${l.starts_at}: ${l.attendance_saved ? 'davamiyyət yazılıb' : 'davamiyyət yazılmayıb'}`}>
            <strong>{l.class_name}</strong>
            {large && <span className="when">{l.starts_at}</span>}
            {l.attendance_saved ? <Tick size={large ? 20 : 13} /> : large && <span className="dot" />}
          </Link>
        </li>
      ))}
    </ol>
  )
}
