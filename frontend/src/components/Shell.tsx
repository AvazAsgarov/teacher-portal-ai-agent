import { useEffect, useRef } from 'react'
import { CaretDown, NotePencil } from '@phosphor-icons/react'
import { Link, NavLink, Outlet, useLocation } from 'react-router'
import { Command } from '../agent/Command'
import { useAgent } from '../agent/state'
import { Thread } from '../agent/Thread'
import { day } from '../lib/format'
import { Day } from './Day'
import { Mark } from './Mark'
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
        <Link to="/" className="brand" aria-label="Köməkçi, əsas səhifə"><Mark size={34} working={busy} /><span>Köməkçi</span></Link>
        <nav aria-label="Bölmələr">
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
    <aside className="dock" ref={ref} data-open={open} data-help="assistant-open" aria-label="Köməkçi">
      {open && (
        <div className="sheet">
          <header>
            <button className="button quiet" onClick={reset}><NotePencil /> Yeni söhbət</button>
            <button className="button quiet" onClick={() => setSheet(false)}>Yığ <CaretDown weight="bold" /></button>
          </header>
          <div className="sheet-body"><Thread /></div>
        </div>
      )}
      {!open && turns.length > 0 && (
        <button className="dock-status" data-waiting={openCards.length > 0 || undefined} onClick={() => setSheet(true)}>
          {openCards.length ? 'Kart təsdiqinizi gözləyir' : 'Söhbəti aç'}
        </button>
      )}
      <Command variant="bar" />
    </aside>
  )
}
