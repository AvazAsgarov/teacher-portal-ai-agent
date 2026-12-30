import { useCallback, useRef, useState } from 'react'
import { FileArrowUp } from '@phosphor-icons/react'
import { useParams } from 'react-router'
import { settle } from '../agent/ScoresCard'
import { useAgent } from '../agent/state'
import { ClassTabs, Empty, Failure, Loading, PageHead, SaveBar, Segmented, type SaveState } from '../components/ui'
import { api } from '../lib/api'
import { decimal, parseScore, score } from '../lib/format'
import { LEAVE, message, useLoad, useUnsaved } from '../lib/hooks'
import type { Assessment } from '../lib/types'

export function Scores() {
  const name = useParams().class!
  return <ScoresPage key={name} name={name} />
}

function ScoresPage({ name }: { name: string }) {
  const { session, version } = useAgent()
  const load = useCallback(() => api.scores(name), [name])
  const { data, error, retry } = useLoad(load, version)
  const [chosen, setChosen] = useState<string>()
  const [dirty, setDirty] = useState(false)
  const [state, setState] = useState<SaveState>({ kind: 'idle' })
  const saving = state.kind === 'saving'
  useUnsaved(dirty, saving)
  const current = data?.assessments.find((a) => String(a.id) === chosen) ?? data?.assessments.at(-1)
  const choose = (id: string) => {
    if (dirty && !window.confirm(LEAVE)) return
    setDirty(false)
    setState({ kind: 'idle' })
    setChosen(id)
  }
  return (
    <>
      <PageHead title={`Ballar, ${name}`} sub={current && (current.average === null ? 'Bal hələ yazılmayıb' : `${current.title} üzrə orta bal ${decimal(current.average, 1)}`)}>
        <ImportButton />
        <ClassTabs base="/scores" classes={session?.classes ?? []} />
      </PageHead>
      {error && <Failure text={error} retry={retry} stale={!!data} />}
      {!data ? !error && <Loading rows={10} /> : !current
        ? <Empty title="Qiymətləndirmə yoxdur">Bu sinif üçün hələ KSQ yaradılmayıb.</Empty>
        : <>
            <div className="sub-tools">
              <Segmented name="assessment" label="Qiymətləndirmə" disabled={saving} value={String(current.id)} onChange={choose}
                options={data.assessments.map((a) => ({ value: String(a.id), label: a.title }))} />
            </div>
            <Sheet key={`${current.id}|${JSON.stringify(current.rows)}`} name={name} assessment={current} {...{ dirty, setDirty, state, setState }} />
          </>}
    </>
  )
}

function ImportButton() {
  const { attach, setDraft, draft, uploading, fileError } = useAgent()
  const input = useRef<HTMLInputElement>(null)
  const name = useParams().class!
  return (
    <>
      {fileError && <span role="alert" className="error-text">{fileError}</span>}
      <input ref={input} type="file" accept=".xlsx" hidden data-testid="scores-file" onChange={(e) => {
        const f = e.target.files?.[0]
        e.target.value = ''
        if (!f) return
        void attach(f)
        if (!draft) setDraft(`Bu balları ${name}-nin KSQ-2 qiymətləndirməsinə köçür.`)
      }} />
      <button className="button" data-help="scores-import" disabled={!!uploading} onClick={() => input.current?.click()}><FileArrowUp /> {uploading ? 'Yüklənir…' : 'Excel-dən köçür'}</button>
    </>
  )
}

function Sheet({ name, assessment, dirty, setDirty, state, setState }: {
  name: string; assessment: Assessment; dirty: boolean; setDirty: (v: boolean) => void; state: SaveState; setState: (s: SaveState) => void
}) {
  const { changed, openCards } = useAgent()
  const [rows, setRows] = useState(() => assessment.rows.map((r) => ({ ...r, text: score(r.score), note: r.note ?? '' })))
  const saving = state.kind === 'saving'
  const proposed = new Map<number, number | null>()
  for (const item of openCards) if (item.kind === 'scores' && item.card.class_name === name && item.card.assessment === assessment.title)
    for (const r of item.card.rows) { const s = settle(r, item.draft); if (s.settled && s.action === 'accept') proposed.set(s.student!, s.value ?? null) }
  const edit = (id: number, patch: { text?: string; note?: string }) => {
    if (saving) return
    setRows((rs) => rs.map((r) => (r.student_id === id ? { ...r, ...patch } : r)))
    setDirty(true)
    setState({ kind: 'idle' })
  }
  const invalid = rows.filter((r) => parseScore(r.text) === undefined).length
  const filled = rows.filter((r) => r.text.trim() !== '').length
  const save = async () => {
    if (saving) return
    setState({ kind: 'saving' })
    try {
      const result = await api.saveScores({ class_name: name, assessment_id: assessment.id, rows: rows.map((r) => ({ student_id: r.student_id, score: parseScore(r.text) ?? null, note: r.note.trim() || null })) })
      setDirty(false)
      setState({ kind: 'saved', text: result.message })
      changed()
    } catch (e) {
      setState({ kind: 'error', text: `Yadda saxlanılmadı. ${message(e)}` })
    }
  }
  return (
    <>
      <ol className="panel roster scores">
        {rows.map((r, i) => {
          const bad = parseScore(r.text) === undefined
          const wish = proposed.get(r.student_id)
          return (
            <li key={r.student_id}>
              <span className="num">{i + 1}</span>
              <span className="who">{r.name}
                {wish !== undefined && wish !== r.score && <small className="proposal">Köməkçinin təklifi: {score(wish)}. Yadda saxlanmayıb</small>}</span>
              <span className="bar" aria-hidden="true"><i style={{ width: `${bad ? 0 : parseScore(r.text) ?? 0}%` }} /></span>
              <div className="score-cell">
                {bad && <span className="error-text">0-100 olmalıdır</span>}
                <input className="field score" inputMode="decimal" readOnly={saving} aria-label={`${r.name}, bal`} aria-invalid={bad} value={r.text} placeholder="–" onChange={(e) => edit(r.student_id, { text: e.target.value })} />
              </div>
              <input className="field plain" aria-label={`${r.name}, qeyd`} placeholder="Qeyd" value={r.note} maxLength={200} readOnly={saving} onChange={(e) => edit(r.student_id, { note: e.target.value })} />
            </li>
          )
        })}
      </ol>
      <SaveBar state={state} idle={invalid > 0 ? <span className="error-text">{invalid} bal düzgün deyil. Əvvəlcə düzəldin.</span>
        : <>Yazılıb: {filled}  ·  Boş: {rows.length - filled}{dirty && <strong className="unsaved">Dəyişiklik yadda saxlanmayıb</strong>}</>}>
        <button className="button primary" data-help="scores-save" onClick={save} disabled={invalid > 0 || !dirty || saving}>Yadda saxla</button>
      </SaveBar>
    </>
  )
}
