import { useEffect, useRef } from 'react'
import { CaretDown, ChatCircle, NotePencil } from '@phosphor-icons/react'
import { NavLink, Outlet, useLocation } from 'react-router'
import { Command } from '../agent/Command'
import { useAgent } from '../agent/state'
import { Thread } from '../agent/Thread'
import { day } from '../lib/format'
import { Day } from './Day'
import { Silk } from './Silk'

export function Shell() {
  const { pathname } = useLocation()
  const { session, turns, busy } = useAgent()
  const home = pathname === '/'
  const cls = session?.classes.at(-1) ?? '7B'
  const nav = [
    ['/timetable', 'Cədvəl'], [`/attendance/${cls}`, 'Davamiyyət'], [`/scores/${cls}`, 'Ballar'],
    ['/substitutions', 'Əvəzetmə'], ['/journal', 'Jurnal'], ['/history', 'Tarixçə'],
  ]
  const first = useRef(true)
  useEffect(() => {
    if (first.current) { first.current = false; return }
    scrollTo(0, 0)
  }, [pathname])
  return (
    <div className="app" data-place={home ? (turns.length ? 'talk' : 'home') : 'page'}>
      <a className="skip" href="#main">Məzmuna keç</a>
      <Silk place={home ? (turns.length ? 'talk' : 'home') : 'page'} busy={busy} />
      <header className="topbar">
        <nav aria-label="Bölmələr">
          <NavLink to="/" end className="agent-link">AI agent</NavLink>
          {nav.map(([to, label]) => (
            <NavLink key={to} to={to} className={pathname.split('/')[1] === to.split('/')[1] ? 'active' : ''}>{label}</NavLink>
          ))}
        </nav>
        <div className="top-end">
          {session && <time dateTime={session.today}>{day(session.today)}</time>}
          {(!home || turns.length > 0) && <Day />}
        </div>
      </header>
      <main id="main" tabIndex={-1}><Outlet /></main>
      {!home && <Dock />}
    </div>
  )
}

/** On portal pages the agent waits at the foot of the screen and opens over the page. */
function Dock() {
  const { sheet, setSheet, turns, openCards, busy, reset } = useAgent()
  const ref = useRef<HTMLElement>(null)
  useEffect(() => { if (busy) setSheet(true) }, [busy, setSheet])
  useEffect(() => {
    if (!sheet) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setSheet(false) }
    const onDown = (e: PointerEvent) => { if (!ref.current?.contains(e.target as Node) && !(e.target as Element).closest('.help-ring')) setSheet(false) }
    addEventListener('keydown', onKey)
    addEventListener('pointerdown', onDown)
    return () => { removeEventListener('keydown', onKey); removeEventListener('pointerdown', onDown) }
  }, [sheet, setSheet])
  const open = sheet && turns.length > 0
  return (
    <aside className="dock" ref={ref} data-open={open} data-help="assistant-open" aria-label="AI agent">
      {open && (
        <div className="sheet">
          <header>
            <button className="tool" aria-label="Yeni söhbət" title="Yeni söhbət" onClick={reset}><NotePencil /></button>
            <button className="tool" aria-label="Yığ" title="Yığ" onClick={() => setSheet(false)}><CaretDown weight="bold" /></button>
          </header>
          <div className="sheet-body"><Thread /></div>
        </div>
      )}
      {!open && turns.length > 0 && (
        <button className="dock-status" data-waiting={openCards.length > 0 || undefined} aria-label={openCards.length ? undefined : 'Söhbəti aç'} title="Söhbəti aç" onClick={() => setSheet(true)}>
          {openCards.length ? 'Kart təsdiqinizi gözləyir' : <ChatCircle />}
        </button>
      )}
      <Command variant="bar" />
    </aside>
  )
}
