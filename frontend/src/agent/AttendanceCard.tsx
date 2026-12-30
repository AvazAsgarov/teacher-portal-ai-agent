import { StatusPicker } from '../components/ui'
import { BELLS, day, ordinal, STATUS_LABEL } from '../lib/format'
import type { AttendanceCard as Card, AttendanceEdits, AttendanceRow, Status } from '../lib/types'
import { CardShell } from './CardShell'
import { useAgent, type CardItem, type Draft } from './state'

export const cellStatus = (row: AttendanceRow, draft: Draft) => draft.statuses?.[row.row_id] ?? row.new
export const selectedLessons = (card: Card, draft: Draft) => (draft.selected as number[] | undefined) ?? card.lessons.filter((l) => l.selected).map((l) => l.lesson_id)

/** A saved note stays only while the status stays and no new note replaces it. */
const losesNote = (row: AttendanceRow, status: Status) => !!row.old_note && (row.note ? row.note !== row.old_note : status !== row.old)

export function AttendanceCard({ item, card }: { item: CardItem; card: Card }) {
  const { edit, confirm } = useAgent()
  const { draft } = item
  const id = card.proposal_id
  const locked = item.status !== 'open'
  const selected = selectedLessons(card, draft)
  const classes = [...new Set(card.lessons.map((l) => l.class_name))]
  const chosen = card.lessons.filter((l) => selected.includes(l.lesson_id))

  const toggle = (lesson: number) => edit(id, (d) => ({ ...d, selected: selected.includes(lesson) ? selected.filter((x) => x !== lesson) : [...selected, lesson] }))
  const set = (row: AttendanceRow, status: Status) => edit(id, (d) => {
    const statuses = { ...d.statuses, [row.row_id]: status }
    // Late is written to one lesson only, so a second one moves it.
    if (status === 'late') for (const l of card.lessons) for (const r of l.rows)
      if (r.student_id === row.student_id && r.row_id !== row.row_id && (statuses[r.row_id] ?? r.new) === 'late') statuses[r.row_id] = 'present'
    return { ...d, statuses }
  })
  const save = () => {
    const statuses: AttendanceEdits['statuses'] = {}
    for (const l of chosen) for (const r of l.rows) if (cellStatus(r, draft) !== r.new) statuses[r.row_id] = cellStatus(r, draft)
    confirm(id, { selected_lessons: selected, statuses })
  }
  const pupils = (s: Status) => new Set(chosen.flatMap((l) => l.rows.filter((r) => cellStatus(r, draft) === s).map((r) => r.student_id))).size
  const totals = ([['absent', 'yoxdur'], ['late', 'gecikib'], ['excused', 'üzrlüdür']] as const).filter(([s]) => pupils(s)).map(([s, w]) => `${pupils(s)} şagird ${w}`)

  return (
    <CardShell item={item} title="Davamiyyət" when={`${day(card.date)}, ${card.weekday}`} sentence={card.utterance}
      inked={[...classes, ...card.lessons.flatMap((l) => l.rows.map((r) => r.name.split(' ')[0]))]} warnings={card.warnings}
      summary={<p>{chosen.length ? totals.join(', ') || 'Hamı dərsdədir' : 'Ən azı bir dərs seçin.'}</p>}
      action={`${chosen.length} dərsi yadda saxla`} ready={chosen.length > 0} onSave={save}
      page={{ to: `/attendance/${classes[0]}`, label: 'Davamiyyət səhifəsində bax' }}>
      <div className="matrices">
        {classes.map((name) => {
          const lessons = card.lessons.filter((l) => l.class_name === name)
          const rows = [...new Map(lessons.flatMap((l) => l.rows.map((r) => [r.student_id, r.name]))).entries()]
          return (
            <table className="matrix" key={name}>
              <thead>
                <tr>
                  <th scope="col"><strong>{name}</strong></th>
                  {lessons.map((l) => (
                    <th scope="col" key={l.lesson_id} data-off={!selected.includes(l.lesson_id) || undefined}>
                      <label className="check">
                        <input type="checkbox" checked={selected.includes(l.lesson_id)} disabled={locked} onChange={() => toggle(l.lesson_id)} aria-label={`${name}, ${ordinal(l.period)} dərs`} />
                        <span>{ordinal(l.period)} dərs<small>{BELLS[l.period]}</small></span>
                      </label>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map(([student, full]) => (
                  <tr key={student}>
                    <th scope="row">{full}</th>
                    {lessons.map((l) => {
                      const row = l.rows.find((r) => r.student_id === student)
                      const off = !selected.includes(l.lesson_id)
                      if (!row) return <td key={l.lesson_id} data-off={off || undefined}><span className="unchanged">dəyişmir</span></td>
                      const status = cellStatus(row, draft)
                      return (
                        <td key={l.lesson_id} data-off={off || undefined}>
                          <StatusPicker label={`${full}, ${ordinal(l.period)} dərs`} value={status} disabled={locked || off} onChange={(s) => set(row, s)} />
                          {row.old && row.old !== status && <small className="was">əvvəl: {STATUS_LABEL[row.old]}</small>}
                          {row.note && status === row.new && <small className="note">Qeyd: {row.note}</small>}
                          {row.old_note && (losesNote(row, status)
                            ? <small className="note losing">Köhnə qeyd silinəcək: {row.old_note}</small>
                            : <small className="note">Qeyd qalır: {row.old_note}</small>)}
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <th scope="row">İştirak edir</th>
                  {lessons.map((l) => {
                    const count = l.present_count + l.rows.reduce((n, r) => n + Number(cellStatus(r, draft) === 'present') - Number(r.new === 'present'), 0)
                    return <td key={l.lesson_id} data-off={!selected.includes(l.lesson_id) || undefined}><b>{count}</b> şagird{!l.started && <small className="was">dərs hələ başlamayıb</small>}</td>
                  })}
                </tr>
              </tfoot>
            </table>
          )
        })}
      </div>
    </CardShell>
  )
}
