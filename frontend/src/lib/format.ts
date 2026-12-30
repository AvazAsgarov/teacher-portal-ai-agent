import type { Status } from './types'

export const STATUSES: Status[] = ['present', 'absent', 'late', 'excused']
export const STATUS_LABEL: Record<Status, string> = { present: 'İştirak edib', absent: 'Yoxdur', late: 'Gecikib', excused: 'Üzrlü' }
const MONTHS = ['yanvar', 'fevral', 'mart', 'aprel', 'may', 'iyun', 'iyul', 'avqust', 'sentyabr', 'oktyabr', 'noyabr', 'dekabr']
const WEEKDAYS = ['Bazar ertəsi', 'Çərşənbə axşamı', 'Çərşənbə', 'Cümə axşamı', 'Cümə', 'Şənbə', 'Bazar']
/** Bell times by period; the server sends them with the timetable, cards carry only the period. */
export const BELLS = ['', '08:40', '09:25', '10:15', '11:00', '11:45', '12:30', '13:15']

const parse = (iso: string) => {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d))
}
export const addDays = (iso: string, n: number) => new Date(parse(iso).getTime() + n * 86_400_000).toISOString().slice(0, 10)
export const monday = (iso: string) => addDays(iso, -((parse(iso).getUTCDay() + 6) % 7))
export const weekday = (iso: string) => WEEKDAYS[(parse(iso).getUTCDay() + 6) % 7]
export const day = (iso: string) => `${parse(iso).getUTCDate()} ${MONTHS[parse(iso).getUTCMonth()]}`

const baku = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Baku', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})
/** A UTC timestamp as Baku day and time. */
export const dayTime = (iso: string) => {
  const p = Object.fromEntries(baku.formatToParts(new Date(iso)).map((x) => [x.type, x.value]))
  return `${day(`${p.year}-${p.month}-${p.day}`)}, ${p.hour}:${p.minute}`
}

const UNITS = ['cu', 'ci', 'ci', 'cü', 'cü', 'ci', 'cı', 'ci', 'ci', 'cu']
export const ordinal = (n: number) => `${n}-${UNITS[n % 10]}`
export const period = (n: number) => `${ordinal(n)} dərs`
export const decimal = (n: number, digits: number) => n.toFixed(digits).replace('.', ',')
export const score = (n: number | null) => (n === null ? '' : String(n).replace('.', ','))
export const seconds = (ms: number) => decimal(ms / 1000, 1)

/** Blank is no score (null); undefined is text that is not a score. */
export function parseScore(text: string): number | null | undefined {
  const t = text.trim().replace(',', '.')
  if (t === '') return null
  if (!/^\d{1,3}(\.\d{1,2})?$/.test(t)) return undefined
  return Number(t) <= 100 ? Number(t) : undefined
}

const lower = (s: string) => s.toLocaleLowerCase('az')
/** Splits a sentence into plain and inked parts: words that begin with one of `stems` (case endings follow the stem). */
export function ink(text: string, stems: string[]): { text: string; inked: boolean }[] {
  const wanted = [...new Set(stems.map(lower))].filter((s) => s.length > 1).sort((a, b) => b.length - a.length)
  if (!wanted.length) return [{ text, inked: false }]
  const escaped = wanted.map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/^(\d+)([^\d])$/, '$1[\\s-]?$2'))
  const re = new RegExp(`(?<![\\p{L}\\p{N}])(?:${escaped.join('|')})[\\p{L}]*(?:-\\p{L}+)?`, 'gu')
  const parts: { text: string; inked: boolean }[] = []
  let at = 0
  for (const m of lower(text).matchAll(re)) {
    if (m.index > at) parts.push({ text: text.slice(at, m.index), inked: false })
    parts.push({ text: text.slice(m.index, m.index + m[0].length), inked: true })
    at = m.index + m[0].length
  }
  if (at < text.length) parts.push({ text: text.slice(at), inked: false })
  return parts
}
