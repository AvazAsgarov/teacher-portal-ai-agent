import { BELLS, day, ordinal } from '../lib/format'
import type { SubstitutionCard as Card } from '../lib/types'
import { CardShell } from './CardShell'
import { useAgent, type CardItem } from './state'

export function SubstitutionCard({ item, card }: { item: CardItem; card: Card }) {
  const { edit, confirm } = useAgent()
  const id = card.proposal_id
  const locked = item.status !== 'open'
  const selected = (item.draft.selected as string[] | undefined) ?? card.rows.filter((r) => r.selected && !r.exists).map((r) => r.row_id)
  const reason = item.draft.reason ?? card.reason ?? ''
  const toggle = (row: string) => edit(id, (d) => ({ ...d, selected: selected.includes(row) ? selected.filter((x) => x !== row) : [...selected, row] }))
  return (
    <CardShell item={item} title="Əvəzetmə sorğusu" when={`${day(card.date)}, ${card.weekday}`} sentence={card.utterance}
      inked={[card.weekday, 'bütün dərslərim', card.reason ?? '']}
      summary={<p>{!selected.length ? 'Ən azı bir dərs seçin.' : !reason.trim() ? 'Səbəbi yazın.' : `Sorğu ${day(card.date)} üçün göndəriləcək.`}</p>}
      action={`${selected.length} sorğunu göndər`} ready={selected.length > 0 && !!reason.trim()}
      onSave={() => confirm(id, { selected, reason: reason.trim() })} page={{ to: '/substitutions', label: 'Sorğulara bax' }}>
      <div className="slots">
        {card.rows.map((r) => {
          const on = selected.includes(r.row_id)
          return (
            <label key={r.row_id} className="slot" data-on={on || undefined}>
              <input type="checkbox" checked={on} disabled={locked || r.exists} onChange={() => toggle(r.row_id)} aria-label={`${r.class_name}, ${ordinal(r.period)} dərs`} />
              <span className="slot-time">{BELLS[r.period]}</span>
              <strong>{r.class_name}</strong>
              <span>{ordinal(r.period)} dərs</span>
              {r.exists && <small>sorğu artıq göndərilib</small>}
            </label>
          )
        })}
      </div>
      <label className="reason">
        <span>Səbəb</span>
        <input className="field" value={reason} maxLength={200} readOnly={locked} required aria-invalid={!locked && !reason.trim()} placeholder="Məsələn: təlim, seminar"
          onChange={(e) => edit(id, (d) => ({ ...d, reason: e.target.value }))} />
      </label>
    </CardShell>
  )
}
