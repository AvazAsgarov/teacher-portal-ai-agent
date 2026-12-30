import { ShieldCheck } from '@phosphor-icons/react'
import { parseScore, score } from '../lib/format'
import type { Problem, RowDecision, ScoreRow, ScoresCard as Card } from '../lib/types'
import { CardShell } from './CardShell'
import { useAgent, type CardItem, type Draft } from './state'

const WHY: Record<Problem, (r: ScoreRow, className: string) => string> = {
  misspelled: () => 'Bu ad siyahıda belə yazılmayıb.',
  unknown: (_, className) => `${className} siyahısında belə şagird yoxdur.`,
  out_of_range: (r) => `Faylda ${r.raw_score || 'yararsız bal'} yazılıb, bal 0-100 olmalıdır.`,
  duplicate: () => 'Bu şagird faylda bir neçə dəfə var. Birini saxlayın.',
  formula: (r) => `Xanada bal əvəzinə düstur və ya mətn var${r.raw_score ? `: ${r.raw_score}` : ''}.`,
  overwrite: (r) => `Bu şagirdin artıq balı var: ${score(r.old)}.`,
}
/** The cell holds no usable score. Such a row may still carry the bad number itself, such as 105. */
const unreadable = (r: ScoreRow) => r.problem === 'out_of_range' || r.problem === 'formula'

/** What a row stands at now. The row's own fields decide what it needs; `problem` only explains why. */
export function settle(r: ScoreRow, draft: Draft) {
  const d = draft.scores?.[r.row_id] ?? {}
  const text = d.text ?? (unreadable(r) ? '' : score(r.score))
  const value = parseScore(text)
  const student = d.student_id ?? r.student_id
  const badScore = value === undefined || (value === null && (r.score !== null || unreadable(r)))
  // A corrected cell with a known pupil needs no second click.
  const implied = r.problem && r.student_id !== null && unreadable(r) && !badScore ? 'accept' : undefined
  const action = d.action ?? (r.problem || r.student_id === null ? implied : 'accept')
  return { text, value, student, badScore, action, settled: action === 'skip' || (action === 'accept' && student !== null && !badScore) }
}

export function ScoresCard({ item, card }: { item: CardItem; card: Card }) {
  const { edit, confirm } = useAgent()
  const { draft } = item
  const id = card.proposal_id
  const locked = item.status !== 'open'
  const hard = (r: ScoreRow) => !!r.problem || r.student_id === null
  const problems = card.rows.filter(hard)
  const ready = card.rows.filter((r) => !hard(r))
  const state = new Map(card.rows.map((r) => [r.row_id, settle(r, draft)]))
  const kept = card.rows.filter((r) => { const s = state.get(r.row_id)!; return s.settled && s.action === 'accept' })
  const left = card.rows.filter((r) => !state.get(r.row_id)!.settled).length
  const taken = kept.map((r) => state.get(r.row_id)!.student)
  const twice = new Set(taken).size !== taken.length
  const patch = (r: ScoreRow, change: NonNullable<Draft['scores']>[string]) => edit(id, (d) => ({ ...d, scores: { ...d.scores, [r.row_id]: { ...d.scores?.[r.row_id], ...change } } }))
  const save = () => {
    const decisions: RowDecision[] = card.rows.filter((r) => hard(r) || draft.scores?.[r.row_id]).map((r) => {
      const s = state.get(r.row_id)!
      return s.action === 'skip' ? { row_id: r.row_id, action: 'skip', student_id: null, score: null }
        : { row_id: r.row_id, action: 'accept', student_id: s.student, score: s.value ?? null }
    })
    confirm(id, { decisions })
  }
  const missing = card.missing.filter((n) => !kept.some((r) => r.suggestions.some((o) => Number(o.value) === state.get(r.row_id)!.student && o.label.startsWith(n))))
  return (
    <CardShell item={item} title={`${card.class_name}, ${card.assessment} balları`} about={`${card.class_name}, ${card.assessment}`} sentence={card.utterance} inked={[card.class_name, card.assessment]} warnings={card.warnings}
      summary={<p>{twice ? 'Eyni şagird üçün iki sətir seçilib. Birini buraxın.' : left > 0 && `${left} sətir qərarınızı gözləyir`}</p>}
      action={`${kept.length} balı yadda saxla`} ready={!left && !twice && kept.length > 0} onSave={save}
      page={{ to: `/scores/${card.class_name}`, label: 'Ballar səhifəsində bax' }}>
      {problems.length > 0 && (
        <section className="problems" aria-label="Qərar gözləyən sətirlər">
          {problems.map((r) => <ProblemRow key={r.row_id} row={r} card={card} state={state.get(r.row_id)!} locked={locked} patch={(c) => patch(r, c)} />)}
        </section>
      )}
      <section className="ready" aria-label="Fayldan oxunan ballar">
        <ul>
          {ready.map((r) => {
            const s = state.get(r.row_id)!
            return (
              <li key={r.row_id} data-skip={s.action === 'skip' || undefined}>
                <span className="who">{r.name}</span>
                {r.old !== null && r.old !== s.value && <small className="was">əvvəl: {score(r.old)}</small>}
                <input className="field score" inputMode="decimal" aria-label={`${r.name}, bal`} value={s.text} readOnly={locked} aria-invalid={s.badScore}
                  onChange={(e) => patch(r, { text: e.target.value })} />
              </li>
            )
          })}
        </ul>
        {ready.filter((r) => r.note || r.old_note).map((r) => <FileNote key={r.row_id} row={r} who={r.name} />)}
        {missing.length > 0 && <p className="missing">Faylda yoxdur, balı boş qalacaq: {missing.join(', ')}</p>}
      </section>
    </CardShell>
  )
}

function FileNote({ row, who }: { row: ScoreRow; who?: string }) {
  if (!row.note && !row.old_note) return null
  return (
    <div className="file-note">
      {row.note && <p>{who && <>{who}, qeyd: </>}<q>{row.note}</q><small><ShieldCheck weight="fill" /> Fayldakı mətn. Əmr kimi icra olunmur.</small></p>}
      {row.old_note && row.old_note !== row.note && row.note && <p className="losing">Köhnə qeyd əvəz olunacaq: {row.old_note}</p>}
    </div>
  )
}

function ProblemRow({ row, card, state, locked, patch }: {
  row: ScoreRow; card: Card; state: ReturnType<typeof settle>; locked: boolean; patch: (c: NonNullable<Draft['scores']>[string]) => void
}) {
  const { action, student, settled, badScore, text } = state
  const needsPupil = row.student_id === null
  const needsScore = unreadable(row)
  const why = row.problem ? WHY[row.problem](row, card.class_name) : 'Şagirdi seçin.'
  const pick = (v: string) => patch({ student_id: Number(v), action: 'accept' })
  return (
    <div className="problem" data-settled={settled || undefined} data-action={action}>
      <div className="problem-what">
        <p><strong>{row.file_name}</strong>{!needsScore && row.score !== null && <b>{score(row.score)}</b>}</p>
        {(!settled || row.problem === 'overwrite') && <p className="why">{why}{needsPupil && needsScore && row.suggestions.length > 0 && ' Şagirdi də seçin.'}</p>}
        <FileNote row={row} />
      </div>
      <div className="problem-do" role="group" aria-label={`${row.file_name} üçün qərar`}>
        {needsPupil && row.suggestions.map((o) => (
          <button key={o.value} type="button" className="option" aria-pressed={action === 'accept' && student === Number(o.value)} disabled={locked} onClick={() => pick(o.value)}>
            {row.suggestions.length === 1 ? `${o.label} kimi yaz` : o.label}
          </button>
        ))}
        {needsScore && (!needsPupil || row.suggestions.length > 0) && (
          <label className="fix"><span>Düzgün bal</span>
            <input className="field score" inputMode="decimal" value={text} readOnly={locked} aria-label={`${row.file_name}, düzgün bal`} aria-invalid={text !== '' && badScore}
              onChange={(e) => patch({ text: e.target.value, action: needsPupil && state.student === null ? undefined : 'accept' })} />
          </label>
        )}
        {!needsPupil && !needsScore && (
          <button type="button" className="option" aria-pressed={action === 'accept'} disabled={locked} onClick={() => patch({ action: 'accept' })}>
            {row.problem === 'overwrite' ? `${score(row.score)} ilə əvəz et` : 'Bu sətri yaz'}
          </button>
        )}
        <button type="button" className="option" aria-pressed={action === 'skip'} disabled={locked} onClick={() => patch({ action: 'skip' })}>
          {row.problem === 'overwrite' ? `${score(row.old)} qalsın` : 'Sətri burax'}
        </button>
      </div>
    </div>
  )
}
