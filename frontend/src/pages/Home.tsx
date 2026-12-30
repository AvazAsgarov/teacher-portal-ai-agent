import { useState } from 'react'
import { NotePencil } from '@phosphor-icons/react'
import { Command } from '../agent/Command'
import { EXAMPLES } from '../agent/examples'
import { useAgent } from '../agent/state'
import { Thread } from '../agent/Thread'
import { Day } from '../components/Day'
import { Failure } from '../components/ui'
import type { Session, Timetable } from '../lib/types'

export function Home() {
  const { turns, reset } = useAgent()
  if (!turns.length) return <Welcome />
  return (
    <div className="talk">
      <Thread />
      <div className="talk-foot">
        <Command variant="bar" />
        <button className="button quiet new-talk" onClick={reset}><NotePencil /> Yeni söhbət</button>
      </div>
    </div>
  )
}

const COUNT = ['', 'bir', 'iki', 'üç', 'dörd', 'beş', 'altı', 'yeddi']

function greeting(session: Session) {
  const hour = new Date().getHours()
  const [first, last = ''] = session.teacher.name.split(' ')
  return `${hour < 5 || hour >= 18 ? 'Axşamınız' : hour < 12 ? 'Sabahınız' : 'Günortanız'} xeyir, ${first} ${/v[ay]$|eva$|ova$/.test(last) ? 'müəllimə' : 'müəllim'}`
}

/** One true sentence about the day, from the timetable. */
function dayLine(t: Timetable) {
  const own = t.lessons.filter((l) => l.date === t.today)
  if (!own.length) return 'Bu gün dərsiniz yoxdur.'
  const left = own.filter((l) => !l.attendance_saved).length
  const count = `Bu gün ${COUNT[own.length] ?? own.length} dərsiniz var`
  if (left === own.length) return `${count}, davamiyyət hələ yazılmayıb.`
  return left ? `${count}, ${COUNT[left] ?? left} dərsin davamiyyəti qalıb.` : `${count}, davamiyyətin hamısı yazılıb.`
}

function Welcome() {
  const { session, sessionError, retrySession, today, setDraft } = useAgent()
  const [wantsFile, setWantsFile] = useState(false)
  return (
    <div className="welcome">
      {sessionError && !session && <Failure text={sessionError} retry={retrySession} />}
      <h1>{session ? greeting(session) : '\u00a0'}<span>{today ? dayLine(today) : '\u00a0'}</span></h1>
      <Command variant="hero" />
      <ul className="examples" aria-label="Nümunə tapşırıqlar">
        {EXAMPLES.map((x) => (
          <li key={x.title}>
            <button onClick={() => {
              setDraft(x.text)
              setWantsFile(!!x.file)
              document.querySelector<HTMLTextAreaElement>('.command textarea')?.focus()
            }}>
              <x.icon /><span>{x.text}</span>
            </button>
          </li>
        ))}
      </ul>
      {wantsFile && <p className="command-note">Balların olduğu Excel faylını sancaq düyməsi ilə əlavə edin və ya xananın üstünə atın.</p>}
      <Day large />
    </div>
  )
}
