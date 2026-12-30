import { useEffect, useRef, useState } from 'react'
import { ArrowRight, FileXls, Warning } from '@phosphor-icons/react'
import { useNavigate } from 'react-router'
import { Whole } from '../components/ui'
import { Drop, Tick } from '../components/Mark'
import { api } from '../lib/api'
import { ink, score } from '../lib/format'
import { highlight } from '../lib/highlight'
import { message } from '../lib/hooks'
import type { Answer, Article, Question } from '../lib/types'
import { AttendanceCard } from './AttendanceCard'
import { ScoresCard } from './ScoresCard'
import { useAgent, type Item, type Turn } from './state'
import { SubstitutionCard } from './SubstitutionCard'

export function Thread() {
  const { turns } = useAgent()
  const root = useRef<HTMLDivElement>(null)
  const last = turns.at(-1)
  // Follow the newest thing: a card that is taller than the screen is shown from its top.
  const mark = `${last?.id}/${last?.steps.length}/${last?.items.length}/${last?.running}`
  useEffect(() => {
    const el = root.current?.querySelector<HTMLElement>('.turn:last-child .item:last-child') ?? root.current?.querySelector<HTMLElement>('.turn:last-child')
    if (!el) return
    const calm = matchMedia('(prefers-reduced-motion: reduce)').matches
    el.scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: el.offsetHeight > innerHeight - 300 ? 'start' : 'end' })
  }, [mark])
  return <div className="thread" ref={root} role="log" aria-label="Söhbət" aria-live="polite">{turns.map((t) => <TurnView key={t.id} turn={t} />)}</div>
}

function TurnView({ turn }: { turn: Turn }) {
  // The server's closing words come after the card; they introduce it, so they stand above it.
  // Only its fixed "the card is ready" adds nothing to the card itself.
  const card = turn.items.find((i) => i.type === 'card')
  const order = turn.items.map((_, i) => i).filter((i) => { const x = turn.items[i]; return !(card && x.type === 'text' && x.text.startsWith('Kart hazırdır')) })
  if (card) order.sort((a, b) => Number(turn.items[a].type === 'card') - Number(turn.items[b].type === 'card'))
  if (turn.running && !turn.items.length) return <section className="turn"><Stage turn={turn} /></section>
  return (
    <section className="turn">
      {/* The card and the answered question already hold these words. */}
      {!turn.picked && !(card?.type === 'card' && card.card.utterance === turn.text) && <div className="said"><p><Whole text={turn.text} /></p>{turn.file && <span className="file-chip"><FileXls weight="fill" /> <span>{turn.file}</span></span>}</div>}
      {order.map((i) => <div className="item" key={i}><ItemView item={turn.items[i]} turn={turn} index={i} /></div>)}
      {turn.stopped && <p className="stopped">Dayandırıldı. Heç nə yadda saxlanmadı.</p>}
    </section>
  )
}

const DAYS = ['bazar ertəsi', 'çərşənbə axşamı', 'çərşənbə', 'cümə axşamı', 'cümə', 'sabah', 'bu gün']

/** The agent at work: the teacher's sentence, large, with the words lighting up as they are recognised. */
function Stage({ turn }: { turn: Turn }) {
  const { session, names } = useAgent()
  const first = [...(session?.classes ?? []), ...DAYS]
  const then = [...names, ...(turn.text.match(/[KB]SQ-?\s?\d+/gi) ?? []), 'bütün dərslərim']
  const isFirst = new Set(ink(turn.text, first).filter((p) => p.inked).map((p) => p.text))
  let word = 0
  return (
    <div className="stage">
      <blockquote>
        {ink(turn.text, [...first, ...then]).map((p, i) => {
          if (!p.inked) return p.text
          const lit = isFirst.has(p.text) || turn.steps.length > 0
          return <mark key={i} data-lit={lit} style={{ transitionDelay: `${250 + word++ * 90}ms` }}>{p.text}</mark>
        })}
      </blockquote>
      {turn.file && <span className="file-chip"><FileXls weight="fill" /> <span>{turn.file}</span></span>}
      <Steps turn={turn} />
    </div>
  )
}

/** Only the present step is shown; the whole list is kept in the history. */
function Steps({ turn }: { turn: Turn }) {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), 8000)
    return () => clearTimeout(timer)
  }, [])
  return (
    <div className="work">
      <Drop />
      <p key={turn.steps.length} role="status">{slow ? 'Adi haldan uzun çəkir' : turn.steps.at(-1) ?? 'Tapşırıq oxunur'}</p>
    </div>
  )
}

function ItemView({ item, turn, index }: { item: Item; turn: Turn; index: number }) {
  switch (item.type) {
    case 'text': return <p className="reply">{item.text}</p>
    case 'error': return <ErrorView text={item.text} />
    case 'answer': return <AnswerView {...item} />
    case 'choice': return <Choice questions={item.questions} answered={item.answered} turn={turn.id} index={index} />
    case 'guide': return <Guide id={item.article} />
    case 'card':
      return item.kind === 'attendance' ? <AttendanceCard item={item} card={item.card} />
        : item.kind === 'substitution' ? <SubstitutionCard item={item} card={item.card} />
          : <ScoresCard item={item} card={item.card} />
  }
}

function ErrorView({ text }: { text: string }) {
  const { draft, send, busy } = useAgent()
  return (
    <div className="notice bad" role="alert">
      <Warning weight="fill" />
      <div><p>{text}</p></div>
      {draft && <button className="button" disabled={busy} onClick={() => send()}>Yenidən göndər</button>}
    </div>
  )
}

function AnswerView({ text, columns, rows, source }: Answer) {
  return (
    <div className="answer">
      <p className="reply">{text}</p>
      {rows.length > 0 && (
        <table>
          <thead><tr>{columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} data-number={typeof c === 'number' || undefined}>{typeof c === 'number' ? score(c) : c ?? '–'}</td>)}</tr>)}</tbody>
        </table>
      )}
      {source && <p className="source">{source}</p>}
    </div>
  )
}

function Choice({ questions, answered, turn, index }: { questions: Question[]; answered?: Record<string, string>; turn: number; index: number }) {
  const { answer, busy } = useAgent()
  const [picked, setPicked] = useState<Record<string, string>>({})
  const values = answered ?? picked
  const single = questions.length === 1
  const left = questions.filter((q) => !values[q.id]).length
  const pick = (q: string, v: string) => {
    if (single) return answer(turn, index, { [q]: v })
    setPicked((p) => ({ ...p, [q]: v }))
  }
  return (
    <div className="choice" data-answered={!!answered}>
      {questions.map((q) => (
        <fieldset key={q.id} disabled={!!answered || busy}>
          <legend>{q.text}</legend>
          <div className="options">
            {q.options.map((o) => {
              const [, name, where] = o.label.match(/^(.*?)(?:\s*\((.*)\))?$/)!
              return (
                <button key={o.value} type="button" aria-pressed={values[q.id] === o.value} data-none={o.value === 'none' || undefined} onClick={() => pick(q.id, o.value)}>
                  <strong>{name}</strong>{where && <span>{where}</span>}
                  {values[q.id] === o.value && <Tick />}
                </button>
              )
            })}
          </div>
        </fieldset>
      ))}
      {!single && !answered && (
        <div className="choice-foot">
          <span>{left > 0 && `${left} sual cavab gözləyir`}</span>
          <button className="button primary" disabled={left > 0 || busy} onClick={() => answer(turn, index, picked)}>Davam et</button>
        </div>
      )}
    </div>
  )
}

function Guide({ id }: { id: string }) {
  const { setDraft, setSheet, session } = useAgent()
  const [state, setState] = useState<{ article?: Article; error?: string }>({})
  const navigate = useNavigate()
  useEffect(() => { api.help(id).then((article) => setState({ article }), (e) => setState({ error: message(e) })) }, [id])
  if (state.error) return <ErrorView text={state.error} />
  if (!state.article) return <div className="skeleton" role="status" aria-label="Yüklənir"><i /><i /><i /></div>
  const { title, steps, page, target, example } = state.article
  const show = () => {
    setSheet(false)
    if (page !== '/') navigate(page.replace(':class', session?.classes.at(-1) ?? '7B'))
    void highlight(target)
  }
  const prepare = () => {
    setDraft(example!)
    document.querySelector<HTMLTextAreaElement>('.command textarea')?.focus()
  }
  return (
    <article className="guide" aria-label={title}>
      <ol>{steps.map((s) => <li key={s}>{s}</li>)}</ol>
      <footer>
        <button className="button primary" onClick={show}>Mənə göstər <ArrowRight weight="bold" /></button>
        {example && <button className="button" onClick={prepare}>Mənim üçün hazırla</button>}
      </footer>
    </article>
  )
}
