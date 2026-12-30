import type { ReactNode } from 'react'
import { ArrowClockwise } from '@phosphor-icons/react'
import { NavLink } from 'react-router'
import { STATUS_LABEL, STATUSES } from '../lib/format'
import type { Status } from '../lib/types'
import { Tick } from './Mark'

export function PageHead({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-head">
      <div><h1>{title}</h1>{sub && <p>{sub}</p>}</div>
      <div className="page-tools">{children}</div>
    </header>
  )
}

export const ClassTabs = ({ base, classes }: { base: string; classes: string[] }) => (
  <nav className="tabs" aria-label="Sinif">
    {classes.map((c) => <NavLink key={c} to={`${base}/${c}`}>{c}</NavLink>)}
  </nav>
)

export function Segmented<T extends string>({ label, name, value, options, disabled, onChange }: {
  label: string; name: string; value: T; options: { value: T; label: string }[]; disabled?: boolean; onChange: (v: T) => void
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <label key={o.value} data-value={o.value}>
          <input type="radio" name={name} value={o.value} checked={o.value === value} disabled={disabled} onChange={() => onChange(o.value)} />
          <span>{o.label}</span>
        </label>
      ))}
    </div>
  )
}

export const STATUS_OPTIONS = STATUSES.map((s) => ({ value: s, label: STATUS_LABEL[s] }))

export function StatusPicker({ label, value, disabled, onChange }: { label: string; value: Status; disabled?: boolean; onChange: (s: Status) => void }) {
  return (
    <select className="status" data-status={value} aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value as Status)}>
      {STATUS_OPTIONS.map((o) => <option key={o.value} value={o.value} data-status={o.value}>{o.label}</option>)}
    </select>
  )
}

export const Loading = ({ rows = 6 }: { rows?: number }) => (
  <div className="skeleton" role="status" aria-label="Yüklənir">{Array.from({ length: rows }, (_, i) => <i key={i} />)}</div>
)

export const Empty = ({ title, children }: { title: string; children: ReactNode }) => (
  <div className="empty"><h2>{title}</h2><p>{children}</p></div>
)

export const Failure = ({ text, retry, stale }: { text: string; retry: () => void; stale?: boolean }) => (
  <div className="notice bad" role="alert">
    <div><h2>{stale ? 'Məlumat yenilənmədi' : 'Səhifə açılmadı'}</h2><p>{text}{stale && ' Aşağıdakı məlumat köhnə ola bilər.'}</p></div>
    <button className="button" onClick={retry}><ArrowClockwise /> Yenidən cəhd et</button>
  </div>
)

export type SaveState = { kind: 'idle' | 'saving' } | { kind: 'saved' | 'error'; text: string }

export function SaveBar({ state, idle, children }: { state: SaveState; idle: ReactNode; children: ReactNode }) {
  return (
    <div className="save-bar" data-state={state.kind}>
      <div role="status">
        {state.kind === 'saving' ? 'Yadda saxlanılır…' : state.kind === 'saved' ? <span className="ok"><Tick /> {state.text}</span>
          : state.kind === 'error' ? <span className="error-text">{state.text}</span> : idle}
      </div>
      {children}
    </div>
  )
}
