import { useState } from 'react'
import { ArrowCounterClockwise, ArrowRight } from '@phosphor-icons/react'
import { useAgent } from '../agent/state'
import { Empty, Failure, Loading, PageHead } from '../components/ui'
import { api } from '../lib/api'
import { dayTime } from '../lib/format'
import { message, useLoad } from '../lib/hooks'
import type { JournalEntry } from '../lib/types'

const load = () => api.journal()

export function Journal() {
  const { version } = useAgent()
  const { data, error, retry } = useLoad(load, version)
  const firstUndo = data?.find((e) => e.can_undo && !e.undone_at)?.id
  return (
    <>
      <PageHead title="Jurnal" sub="Təsdiq etdiyiniz hər dəyişiklik burada qalır." />
      {error && <Failure text={error} retry={retry} stale={!!data} />}
      {!data ? !error && <Loading rows={4} /> : !data.length ? <Empty title="Jurnal boşdur">İlk dəyişikliyi yadda saxlayanda burada görünəcək.</Empty>
        : <ul className="entries">{data.map((e) => <Entry key={e.id} entry={e} help={e.id === firstUndo} />)}</ul>}
    </>
  )
}

const SHOWN = 6

function Entry({ entry, help }: { entry: JournalEntry; help: boolean }) {
  const { changed } = useAgent()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [all, setAll] = useState(false)
  const undo = async () => {
    if (busy) return
    setBusy(true)
    setError('')
    try { await api.undo(entry.id); changed() } catch (e) { setError(message(e)) } finally { setBusy(false) }
  }
  const shown = all ? entry.changes : entry.changes.slice(0, SHOWN)
  return (
    <li className="panel entry" data-undone={!!entry.undone_at || undefined}>
      <header>
        <div><h2>{entry.title}</h2><p>{dayTime(entry.created_at)}, {entry.utterance === null ? 'əl ilə' : 'köməkçi ilə'}</p></div>
        {entry.undone_at ? <span className="chip" data-status="undone">Geri qaytarılıb</span>
          : entry.can_undo && <button className="button" data-help={help ? 'journal-undo' : undefined} disabled={busy} onClick={undo}><ArrowCounterClockwise weight="bold" /> {busy ? 'Geri alınır…' : 'Geri al'}</button>}
      </header>
      {error && <p className="error-text" role="alert">{error}</p>}
      {entry.utterance && <blockquote>{entry.utterance}</blockquote>}
      <ul className="changes">
        {shown.map((c, i) => <li key={i}><span>{c.name}</span><span>{c.before && <><s>{c.before}</s><ArrowRight aria-label="yeni:" /></>}<b>{c.after ?? 'silinib'}</b></span></li>)}
      </ul>
      {entry.changes.length > SHOWN && <button className="link" onClick={() => setAll(!all)}>{all ? 'Yığ' : `Hamısını göstər (${entry.changes.length})`}</button>}
    </li>
  )
}
