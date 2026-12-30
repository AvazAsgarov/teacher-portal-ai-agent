import type { ReactNode } from 'react'
import { ArrowCounterClockwise, Warning } from '@phosphor-icons/react'
import { Link } from 'react-router'
import { Tick } from '../components/Mark'
import { ink } from '../lib/format'
import { useAgent, type CardItem } from './state'

interface Props {
  item: CardItem
  title: string; when?: string
  sentence: string; inked: string[]
  warnings?: string[]
  children: ReactNode
  summary: ReactNode
  action: string; ready: boolean; onSave: () => void
  page: { to: string; label: string }
}

/** Every approval card: the inked sentence, the work, and one foot that says what will happen and then what did. */
export function CardShell({ item, title, when, sentence, inked, warnings = [], children, summary, action, ready, onSave, page }: Props) {
  const { cancel, undo, setSheet } = useAgent()
  const { status, result, error } = item
  const id = item.card.proposal_id
  const parts = ink(sentence, inked)
  let word = 0
  return (
    <article className="card" data-status={status} data-kind={item.kind} data-testid="card" aria-label={title}>
      <header>
        <div className="card-title">
          <h3>{title}</h3>{when && <span>{when}</span>}
          <Chip status={status} kind={item.kind} />
        </div>
        <blockquote>{parts.map((p, i) => (p.inked ? <mark key={i} style={{ animationDelay: `${250 + word++ * 110}ms` }}>{p.text}</mark> : p.text))}</blockquote>
        {warnings.map((w) => <p className="warning" key={w}><Warning weight="fill" /> {w}</p>)}
      </header>
      <div className="card-body">{children}</div>
      <footer aria-live="polite">
        {status === 'open' || status === 'saving' ? (
          <>
            <div className="card-summary">
              {error ? <p className="error-text" role="alert">{error}</p> : summary}
              <p className="fine">AI səhv edə bilər. Təsdiqdən əvvəl yoxlayın.</p>
            </div>
            <button className="button quiet" onClick={() => cancel(id)} disabled={status === 'saving'}>Ləğv et</button>
            <button className="button primary large" onClick={onSave} disabled={!ready || status === 'saving'} data-busy={status === 'saving' || undefined}>
              {status === 'saving' ? 'Yadda saxlanılır…' : action}
            </button>
          </>
        ) : status === 'saved' || status === 'undoing' ? (
          <>
            <span className="seal"><Tick size={40} /></span>
            <div className="card-summary"><p className="done" role="status">{result!.message}</p>
              {error ? <p className="error-text" role="alert">{error}</p> : <Link to={page.to} onClick={() => setSheet(false)}>{page.label}</Link>}</div>
            {result!.can_undo && result!.journal_id !== null && (
              <button className="button" onClick={() => undo(id)} disabled={status === 'undoing'}>
                <ArrowCounterClockwise weight="bold" /> {status === 'undoing' ? 'Geri alınır…' : 'Geri al'}
              </button>
            )}
          </>
        ) : (
          <p role="status">{status === 'undone' ? 'Geri qaytarıldı. Əvvəlki məlumat bərpa olundu.'
            : status === 'cancelled' ? 'Ləğv edildi. Heç nə yadda saxlanmadı.' : 'Bu kart yenisi ilə əvəz olunub.'}</p>
        )}
      </footer>
    </article>
  )
}

const CHIP = { open: 'Yadda saxlanmayıb', saving: 'Yadda saxlanmayıb', saved: 'Yadda saxlanıldı', undoing: 'Yadda saxlanıldı', undone: 'Geri qaytarıldı', cancelled: 'Ləğv edildi', superseded: 'Əvəz olunub' }
const Chip = ({ status, kind }: Pick<CardItem, 'status' | 'kind'>) => <span className="chip" data-status={status}>{status === 'saved' && kind === 'substitution' ? 'Göndərildi' : CHIP[status]}</span>
