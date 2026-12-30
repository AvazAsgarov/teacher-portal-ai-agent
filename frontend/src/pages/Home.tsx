import { ArrowUp, NotePencil } from '@phosphor-icons/react'
import { Command } from '../agent/Command'
import { EXAMPLES, MIC } from '../agent/examples'
import { useAgent } from '../agent/state'
import { Thread } from '../agent/Thread'
import { Day } from '../components/Day'
import { Failure, Whole } from '../components/ui'
import type { Session, Timetable } from '../lib/types'

export function Home() {
  const { turns, reset } = useAgent()
  if (!turns.length) return <Welcome />
  return (
    <div className="talk">
      <Thread />
      <div className="talk-foot">
        <Command variant="bar" />
        <button className="tool new-talk" aria-label="Yeni söhbət" title="Yeni söhbət" onClick={reset}><NotePencil /></button>
      </div>
    </div>
  )
}

const COUNT = ['', 'Bir', 'İki', 'Üç', 'Dörd', 'Beş', 'Altı', 'Yeddi']

function greeting(session: Session) {
  const hour = new Date().getHours()
  return `${hour < 5 || hour >= 18 ? 'Axşamınız' : hour < 12 ? 'Sabahınız' : 'Günortanız'} xeyir, ${session.teacher.address}`
}

/** What is still open today. The strip of lessons shows the rest. */
function dayLine(t: Timetable) {
  const own = t.lessons.filter((l) => l.date === t.today)
  if (!own.length) return 'Bu gün dərsiniz yoxdur'
  const left = own.filter((l) => !l.attendance_saved).length
  return left ? `${COUNT[left] ?? left} dərsin davamiyyəti qalıb` : 'Davamiyyət yazılıb'
}

function Welcome() {
  const { session, sessionError, retrySession, today, setDraft } = useAgent()
  return (
    <div className="welcome">
      {sessionError && !session && <Failure text={sessionError} retry={retrySession} />}
      <h1>{session ? greeting(session) : '\u00a0'}<span>{today ? dayLine(today) : '\u00a0'}</span></h1>
      <Command variant="hero" />
      <ul className="examples" aria-label="Nümunə tapşırıqlar">
        {EXAMPLES.map((x) => (
          <li key={x.text}>
            <button onClick={() => {
              // The microphone and the file picker are the field's own: an example only presses them.
              if (x.press) document.querySelector<HTMLElement>(x.press)?.click()
              if (x.press !== MIC) { setDraft(x.text); document.querySelector<HTMLTextAreaElement>('.command textarea')?.focus() }
            }}>
              <i><x.icon /><ArrowUp weight="bold" /></i><span><Whole text={x.text} /></span>
            </button>
          </li>
        ))}
      </ul>
      <Day large />
    </div>
  )
}
