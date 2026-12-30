import { useState } from 'react'
import { DownloadSimple, ThumbsDown, ThumbsUp } from '@phosphor-icons/react'
import { Empty, Failure, Loading, PageHead } from '../components/ui'
import { useAgent } from '../agent/state'
import { api, FIXTURES } from '../lib/api'
import { dayTime, decimal } from '../lib/format'
import { message, useLoad } from '../lib/hooks'
import type { Run } from '../lib/types'

const load = () => api.runs()

export function History() {
  const { turns } = useAgent()
  const { data, error, retry } = useLoad(load, turns.filter((t) => !t.running).length)
  return (
    <>
      <PageHead title="Tarixçə" sub="Köməkçiyə verdiyiniz tapşırıqlar. Qiymətiniz onu yaxşılaşdırmağa kömək edir.">
        {!FIXTURES && !!data?.length && <a className="button" href="/api/runs/export" download><DownloadSimple /> Faylı endir</a>}
      </PageHead>
      {error && <Failure text={error} retry={retry} stale={!!data} />}
      {!data ? !error && <Loading rows={5} /> : !data.length ? <Empty title="Hələ tapşırıq yoxdur">Aşağıdakı xanaya bir cümlə yazın.</Empty>
        : <ul className="panel runs">{data.map((r) => <RunRow key={r.id} run={r} />)}</ul>}
    </>
  )
}

function RunRow({ run }: { run: Run }) {
  const [rating, setRating] = useState(run.rating)
  const [comment, setComment] = useState(run.comment ?? '')
  const [saved, setSaved] = useState(run.comment ?? '')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const rate = async (value: 'good' | 'bad') => {
    if (busy) return
    setBusy(true)
    setError('')
    try { await api.rate(run.id, value, comment); setRating(value); setSaved(comment) } catch (e) { setError(message(e)) } finally { setBusy(false) }
  }
  return (
    <li>
      <div className="run-main">
        <p className="run-said">{run.utterance}</p>
        {run.heard && run.heard !== run.utterance && <p className="muted">Eşidilən: {run.heard}</p>}
        <p className="muted">{run.result}</p>
      </div>
      <details><summary>Addımlar: {run.steps.length}</summary><ol>{run.steps.map((s, i) => <li key={i}>{s}</li>)}</ol></details>
      <p className="run-when">{dayTime(run.created_at)}<span>{decimal(run.seconds, 1)} san</span></p>
      <div className="rate" role="group" aria-label="Qiymət">
        <button aria-label="Yaxşı" aria-pressed={rating === 'good'} disabled={busy} onClick={() => rate('good')}><ThumbsUp weight={rating === 'good' ? 'fill' : 'regular'} /></button>
        <button aria-label="Pis" aria-pressed={rating === 'bad'} disabled={busy} onClick={() => rate('bad')}><ThumbsDown weight={rating === 'bad' ? 'fill' : 'regular'} /></button>
      </div>
      {rating && (
        <form className="run-comment" onSubmit={(e) => { e.preventDefault(); void rate(rating) }}>
          <input className="field" aria-label="Şərh" placeholder="Şərh: nə yaxşı idi, nə səhv getdi?" value={comment} onChange={(e) => setComment(e.target.value)} />
          <button className="button" disabled={busy || comment === saved}>Şərhi saxla</button>
        </form>
      )}
      {error && <p className="error-text" role="alert">{error}</p>}
    </li>
  )
}
