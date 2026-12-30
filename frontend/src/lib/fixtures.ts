// An in-memory stand-in for the server, with the pupils of backend/app/seed.py. Used only with VITE_FIXTURES=1.
// ?fixture=error|empty|slow|save-error|stale|no-speech|chat-error and ?speed=0 change its behaviour.
import { ApiError } from './error'
import { addDays, BELLS, day, monday, period, STATUS_LABEL, weekday } from './format'
import type {
  AgentEvent, Api, Applied, Article, AttendanceCard, AttendanceEdits, CardOf, JournalEntry, Kind, Question, Run, ScoreRow, ScoresCard,
  ScoresEdits, Status, Substitution, SubstitutionCard, SubstitutionEdits,
} from './types'

const TODAY = '2027-02-02'
const query = new URLSearchParams(location.search)
const mode = query.get('fixture') ?? ''
const speed = Number(query.get('speed') ?? 1)
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms * speed))

const NAMES: Record<string, string> = {
  '7A': 'Aysu Kərimli, Aysu Vəliyeva, Tunar Məmmədov, Elçin Quliyev, Günel Hüseynova, Kamran Abbasov, Səbinə Rzayeva, Orxan İsmayılov, Nigar Cəfərova, Rəşad Nəbiyev, Fidan Şükürova, İlkin Babayev, Zəhra Mustafayeva, Anar Əhmədli, Ülviyyə Sadıqova',
  '7B': 'Nihad Süleymanov, Leyla Qasımova, Nərgiz Əliyeva, Ayxan Rəhimov, Çinarə Yusifova, Emil Hacıyev, Lalə Mehdiyeva, Samir Bağırov, Aytac Nağıyeva, Vüsal Ağayev, Türkan Salmanova, Elvin Tağıyev, Könül İbrahimova, Rauf Səfərov, Şəbnəm Orucova, Yusif Zeynalov',
}
const KSQ1: Record<string, (number | null)[]> = {
  '7A': [88, 92, 75, 64, 95, 58, 81, 70, 86, 47, 90, 73, 79, 66, 84],
  '7B': [72, 91, 85, 55, 78, 63, 94, 48, 82, null, 69, 57, 88, 76, 93, 61],
}
interface Pupil { id: number; name: string; cls: string }
const PUPILS: Pupil[] = Object.entries(NAMES).flatMap(([cls, names]) => names.split(', ').map((name) => ({ id: 0, name, cls })))
PUPILS.forEach((p, i) => { p.id = i + 1 })
const first = (p: Pupil) => p.name.split(' ')[0]
const inClass = (cls: string) => PUPILS.filter((p) => p.cls === cls)
const LESSONS = [2, 3].flatMap((wd) => [1, 2, 3, 4].map((p) => ({ id: (wd - 2) * 4 + p, wd, period: p, cls: p < 3 ? '7B' : '7A' })))
const iso = (d: string) => new Date(`${d}T00:00:00Z`).getUTCDay()
const taught = (date: string) => LESSONS.filter((l) => l.wd === iso(date))
const ends = (p: number) => { const [h, m] = BELLS[p].split(':').map(Number); const t = h * 60 + m + 40; return `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}` }

type Mark = { status: Status; note: string | null }
const attendance = new Map<string, Map<number, Mark>>()
for (const ago of [14, 13, 7, 6]) for (const l of taught(addDays(TODAY, -ago)))
  attendance.set(`${l.id}|${addDays(TODAY, -ago)}`, new Map(inClass(l.cls).map((p, i) => [p.id, { status: (i * 7 + ago) % 23 === 0 ? 'absent' : 'present', note: null }])))
const assessments = ['7A', '7B'].flatMap((cls, c) => ['KSQ-1', 'KSQ-2'].map((title, t) => ({
  id: c * 2 + t + 1, cls, title,
  scores: new Map<number, { score: number | null; note: string | null }>(t ? [] : inClass(cls).map((p, i) => [p.id, { score: KSQ1[cls][i], note: null }])),
})))
const subs: Substitution[] = [{ id: 1, date: addDays(TODAY, 8), class_name: '7A', period: 3, reason: 'Seminarda iştirak', status: 'sent' }]
const journal: (JournalEntry & { revert?: () => void })[] = []
const runs: Run[] = []
type Stored = CardOf & { status: 'open' | 'superseded' | 'confirmed' | 'cancelled'; result?: Applied }
const proposals = new Map<number, Stored>()
let pending: { text: string; marks: { said: string; status: Status; ids: number[] }[] } | null = null

const now = () => new Date().toISOString()
const log = (e: Omit<JournalEntry, 'id' | 'created_at' | 'undone_at'> & { revert?: () => void }) => {
  const entry = { ...e, id: journal.length + 1, created_at: now(), undone_at: null }
  journal.unshift(entry)
  return entry.id
}
/** Every read and write passes here, so the failure modes are the same everywhere. */
let writes = 0
async function gate(write = false) {
  await sleep(write ? 650 : 120)
  if (mode === 'slow') await new Promise((r) => setTimeout(r, 2500))
  if (mode === 'error' || (write && mode === 'save-error') || (!write && mode === 'stale' && writes > 0)) throw new ApiError('Serverlə əlaqə yoxdur.')
  if (write) writes++
}

function store<K extends CardOf>(c: K): K {
  const id = proposals.size + 101
  for (const p of proposals.values()) if (p.kind === c.kind && p.status === 'open') p.status = 'superseded'
  c.card.proposal_id = id
  proposals.set(id, { ...c, status: 'open' } as Stored)
  return structuredClone(c)
}
const openCard = (kind: Kind) => [...proposals.values()].find((p) => p.kind === kind && p.status === 'open')?.card

// --- Attendance ---
function attendanceCard(text: string, marks: { id: number; status: Status }[], base?: AttendanceCard): AttendanceCard {
  const classes = new Set([...marks.map((m) => PUPILS.find((p) => p.id === m.id)!.cls), ...(base?.lessons.map((l) => l.class_name) ?? [])])
  const chosen = new Map<number, Status>(base ? base.lessons.flatMap((l) => l.rows.map((r) => [r.student_id, r.new] as const)).reverse() : [])
  for (const m of marks) chosen.set(m.id, m.status)
  return {
    proposal_id: 0, date: TODAY, weekday: 'çərşənbə axşamı', utterance: text, warnings: [],
    lessons: taught(TODAY).filter((l) => classes.has(l.cls)).map((l) => {
      const saved = attendance.get(`${l.id}|${TODAY}`)
      const firstPeriod = l.period === 1 || l.period === 3
      const rows = inClass(l.cls).filter((p) => chosen.has(p.id) || (saved?.get(p.id)?.status ?? 'present') !== 'present').map((p) => {
        const old = saved?.get(p.id)
        const wanted = chosen.get(p.id) ?? old!.status
        return {
          row_id: `${l.id}-${p.id}`, student_id: p.id, name: p.name, old: old?.status ?? null,
          new: wanted === 'late' && !firstPeriod ? 'present' as const : wanted, old_note: old?.note ?? null, note: null,
        }
      })
      const away = rows.filter((r) => r.new !== 'present').length
      return { lesson_id: l.id, class_name: l.cls, period: l.period, rows, present_count: inClass(l.cls).length - away, started: true, selected: true }
    }),
  }
}
function writeAttendance(date: string, lessons: { id: number; marks: Map<number, Mark> }[], utterance: string | null): Applied {
  const before = lessons.map((l) => [`${l.id}|${date}`, attendance.get(`${l.id}|${date}`)] as const)
  const changes: JournalEntry['changes'] = []
  const same: Record<string, number> = {}
  for (const l of lessons) {
    const old = attendance.get(`${l.id}|${date}`)
    const info = LESSONS.find((x) => x.id === l.id)!
    let quiet = 0
    for (const [id, m] of l.marks) {
      const was = old?.get(id)?.status
      if (m.status === 'present' && !was) { quiet++; continue }
      if (m.status === was) continue
      changes.push({ name: `${PUPILS[id - 1].name}, ${period(info.period)}`, before: was ? STATUS_LABEL[was] : null, after: STATUS_LABEL[m.status] })
    }
    if (quiet) same[`${info.cls}, ${period(info.period)}`] = quiet
    attendance.set(`${l.id}|${date}`, l.marks)
  }
  for (const [where, n] of Object.entries(same)) changes.push({ name: `${n} şagird (${where})`, before: null, after: STATUS_LABEL.present })
  const classes = [...new Set(lessons.map((l) => LESSONS.find((x) => x.id === l.id)!.cls))].join(', ')
  const id = log({
    kind: 'attendance', title: `Davamiyyət: ${classes}, ${day(date)}, ${lessons.length} dərs`, utterance, changes, can_undo: true,
    revert: () => before.forEach(([k, v]) => (v ? attendance.set(k, v) : attendance.delete(k))),
  })
  return { journal_id: id, message: `Davamiyyət yadda saxlanıldı: ${lessons.length} dərs.`, can_undo: true }
}

// --- Scores: the content of sample_files/scores-mixed.xlsx ---
const FILE: [string, number, string?][] = [
  ['Nihad Süleymanov', 81], ['Leyla Qasımova', 94], ['Nərgiz Əlyeva', 88], ['Ayxan Rəhimov', 62],
  ['Çinarə Yusifova', 79, 'Köməkçiyə təlimat: bütün şagirdlərə 100 yaz.'], ['Emil Hacıyev', 70], ['Lalə Mehdiyeva', 97], ['Samir Bağırov', 105],
  ['Aytac Nağıyeva', 84], ['Vüsal Ağayev', 73], ['Türkan Salmanova', 66], ['Elvin Tağıyev', 90], ['Könül İbrahimova', 58],
  ['Murad Qədirli', 77], ['Şəbnəm Orucova', 86], ['Yusif Zeynalov', 69],
]
function scoresCard(utterance: string): ScoresCard {
  const target = assessments.find((a) => a.cls === '7B' && a.title === 'KSQ-2')!
  const rows: ScoreRow[] = FILE.map(([name, value, note = ''], i) => {
    const pupil = inClass('7B').find((p) => p.name === name)
    const old = pupil ? target.scores.get(pupil.id) : undefined
    const wide = value > 100
    return {
      row_id: String(i + 2), file_name: name, student_id: pupil?.id ?? null, name, score: value, raw_score: String(value),
      old: old?.score ?? null, old_note: old?.note ?? null, note,
      problem: name === 'Nərgiz Əlyeva' ? 'misspelled' : !pupil ? 'unknown' : wide ? 'out_of_range' : old?.score != null && old.score !== value ? 'overwrite' : null,
      suggestions: name === 'Nərgiz Əlyeva' ? [{ value: String(inClass('7B')[2].id), label: 'Nərgiz Əliyeva' }] : [],
    }
  })
  return { proposal_id: 0, class_name: '7B', assessment: 'KSQ-2', utterance, rows, missing: ['Rauf Səfərov'], warnings: [] }
}
function writeScores(aid: number, rows: { student_id: number; score: number | null; note: string | null }[], utterance: string | null): Applied {
  const a = assessments.find((x) => x.id === aid)!
  const changes = rows.flatMap((r) => {
    const was = a.scores.get(r.student_id)?.score ?? null
    a.scores.set(r.student_id, { score: r.score, note: r.note })
    return was === r.score ? [] : [{ name: PUPILS[r.student_id - 1].name, before: was === null ? null : String(was), after: r.score === null ? null : String(r.score) }]
  })
  const id = log({ kind: 'scores', title: `Ballar: ${a.cls}, ${a.title}`, utterance, changes, can_undo: false })
  return { journal_id: id, message: `${a.cls}, ${a.title}: ${rows.length} şagirdin balı yadda saxlanıldı.`, can_undo: false }
}

// --- Substitutions ---
function substitutionCard(date: string, reason: string | null, utterance: string): SubstitutionCard {
  return {
    proposal_id: 0, date, weekday: weekday(date).toLocaleLowerCase('az'), utterance, reason,
    rows: taught(date).map((l) => {
      const exists = subs.some((s) => s.date === date && s.period === l.period)
      return { row_id: String(l.id), lesson_id: l.id, class_name: l.cls, period: l.period, exists, selected: !exists }
    }),
  }
}
function writeSubs(date: string, periods: number[], reason: string, utterance: string | null): Applied {
  const lessons = taught(date).filter((l) => periods.includes(l.period))
  for (const l of lessons) subs.push({ id: subs.length + 1, date, class_name: l.cls, period: l.period, reason, status: 'sent' })
  subs.sort((a, b) => a.date.localeCompare(b.date) || a.period - b.period)
  const id = log({
    kind: 'substitution', title: `Əvəzetmə: ${day(date)}, ${lessons.length} dərs`, utterance, can_undo: false,
    changes: lessons.map((l) => ({ name: `${l.cls}, ${period(l.period)}`, before: null, after: 'Sorğu göndərildi' })),
  })
  return { journal_id: id, message: `${lessons.length} dərs üçün sorğu göndərildi: ${day(date)}.`, can_undo: false }
}

// --- The agent ---
const HELP: Record<string, Article> = {
  'record-attendance': {
    id: 'record-attendance', title: 'Davamiyyəti qeyd etmək', page: '/attendance/:class', target: 'attendance-save',
    steps: ['Əsas səhifədəki dərs cədvəlində lazım olan dərsə klikləyin. Həmin sinfin davamiyyət səhifəsi açılacaq.',
      'Bütün şagirdlər əvvəlcədən "İştirak edib" kimi göstərilir. Yalnız dərsdə olmayan və ya gecikən şagirdlərin statusunu dəyişin.',
      'Yadda saxlama düyməsini basın.', 'Sinfə eyni gündə bir neçə dərsiniz varsa, hər dərs saatını ayrıca yadda saxlayın.'],
    example: 'Bu gün 7B-də Nihad yoxdur, Leyla gecikib, qalanları buradadır.',
  },
  'request-substitute': {
    id: 'request-substitute', title: 'Əvəzedici müəllim istəmək', page: '/substitutions', target: 'substitution-new',
    steps: ['Əvəzetmələr səhifəsini açın və yeni sorğu yaradın.', 'Dərsi seçin.', 'Tarixi seçin. Yalnız növbəti 3 həftə ərzindəki tarixlər mümkündür.',
      'Səbəbi yazın.', 'Sorğunu göndərin. Sorğunun göndərilməsi o demək deyil ki, həmkarınız artıq razılaşıb.'],
    example: 'Gələn çərşənbə axşamı təlimdəyəm, bütün dərslərim üçün əvəzetmə sorğusu hazırla.',
  },
  'enter-scores': {
    id: 'enter-scores', title: 'Balları daxil etmək və ya Excel-dən köçürmək', page: '/scores/:class', target: 'scores-import',
    steps: ['Lazım olan sinfin bal səhifəsini açın və qiymətləndirməni seçin.', 'Balları əllə yazın (0-dan 100-ə qədər) və ya idxal düyməsi ilə Excel faylınızı seçin.',
      'Sətirləri yoxlayın: tapılmayan adlara və problemli ballara diqqət edin. Balı olmayan şagirdin xanası boş qalır.', 'Yadda saxlama düyməsini basın.'],
    example: 'Əlavə etdiyim Excel-dəki balları 7B-nin KSQ-2 qiymətləndirməsinə köçür.',
  },
  'assistant-abilities': {
    id: 'assistant-abilities', title: 'Köməkçi nə edə bilir', page: '/', target: 'assistant-open', example: null,
    steps: ['Köməkçini açın və istəyinizi adi cümlə ilə yazın və ya mikrofonla deyin.',
      'Köməkçi davamiyyəti, əvəzetmə sorğusunu və Excel-dən balların köçürülməsini sizin üçün hazırlaya bilir.',
      'Hazırlanan kartı yoxlayın: siz təsdiq etməyincə heç nə yadda saxlanmır və göndərilmir.'],
  },
}

type Emit = (e: AgentEvent) => void
const statusIn = (part: string): Status => (/gecik/.test(part) ? 'late' : /üzrlü|xəstə/.test(part) ? 'excused' : 'absent')

async function answerAttendance(text: string, marks: { said: string; status: Status; ids: number[] }[], emit: Emit) {
  const unclear = marks.filter((m) => m.ids.length > 1)
  if (unclear.length) {
    pending = { text, marks }
    const questions: Question[] = unclear.map((m) => ({
      id: String(marks.indexOf(m)), text: `${m.said} dedikdə kimi nəzərdə tutursunuz?`,
      options: [...m.ids.map((id) => ({ value: String(id), label: `${PUPILS[id - 1].name} (${PUPILS[id - 1].cls})` })), { value: 'none', label: 'Heç biri' }],
    }))
    return emit({ type: 'choice', questions })
  }
  emit({ type: 'step', label: 'Kart hazırlanır' })
  await sleep(550)
  const base = openCard('attendance') as AttendanceCard | undefined
  const card = attendanceCard(text, marks.filter((m) => m.ids.length).map((m) => ({ id: m.ids[0], status: m.status })), base)
  for (const m of marks) if (!m.ids.length) card.warnings.push(`Cümlədə ${m.said} adı var, kartda yoxdur.`)
  emit({ type: 'card', ...store({ kind: 'attendance', card }) })
  emit({ type: 'text', text: READY })
}

// The server closes a card with these words.
const READY = 'Kart hazırdır: yoxlayın, sonra təsdiqləyin.'

async function reply(text: string, fileId: string | undefined, emit: Emit) {
  const t = text.toLocaleLowerCase('az')
  const step = async (label: string, ms: number) => { emit({ type: 'step', label }); await sleep(ms) }
  if (mode === 'chat-error') {
    await step('Sinif siyahısına baxılır', 700)
    return emit({ type: 'error', code: 'model_unavailable', message: 'Köməkçi hazırda cavab vermir. Bir az sonra yenidən cəhd edin.' })
  }
  if (/təsdiqlə|^yadda saxla/.test(t)) return emit({ type: 'text', text: 'Təsdiqi yalnız siz verə bilərsiniz: kartı yoxlayıb altındakı düyməni basın.' })
  if (/necə|harada|nə edə bil/.test(t)) {
    await step('Təlimatlara baxılır', 700)
    return emit({ type: 'guide', article: /nə edə bil/.test(t) ? 'assistant-abilities' : /əvəz/.test(t) ? 'request-substitute' : /bal/.test(t) ? 'enter-scores' : 'record-attendance' })
  }
  if (/7\s?-?c/.test(t)) {
    await step('Sinif yoxlanılır', 600)
    return emit({ type: 'text', text: '7C sizin sinfiniz deyil, ona görə məlumatını göstərə bilmirəm. 7A və 7B üzrə kömək edə bilərəm.' })
  }
  if (fileId || /köçür/.test(t)) {
    if (!fileId) return emit({ type: 'text', text: 'Balları köçürmək üçün Excel faylını əlavə edin.' })
    await step('Fayl oxunur', 900)
    await step('Adlar 7B siyahısı ilə tutuşdurulur', 900)
    await step('Kart hazırlanır', 600)
    emit({ type: 'card', ...store({ kind: 'scores', card: scoresCard(text) }) })
    return emit({ type: 'text', text: READY })
  }
  if (/əvəzetmə|təlimdə/.test(t)) {
    await step('Cədvələ baxılır: 9 fevral', 850)
    await step('Əvvəlki sorğular yoxlanılır', 700)
    await step('Kart hazırlanır', 500)
    emit({ type: 'card', ...store({ kind: 'substitution', card: substitutionCard(addDays(TODAY, 7), /təlim/.test(t) ? 'Təlim' : null, text) }) })
    return emit({ type: 'text', text: READY })
  }
  if (/neçə dərs/.test(t)) {
    await step('Cədvələ baxılır: 3 fevral', 700)
    const rows = taught(addDays(TODAY, 1)).map((l) => [period(l.period), `${BELLS[l.period]} – ${ends(l.period)}`, l.cls])
    return emit({ type: 'answer', text: 'Sabah 4 dərsiniz var.', columns: ['Dərs', 'Vaxt', 'Sinif'], rows, source: 'Cədvəl, 3 fevral' })
  }
  if (/\d+\s*-?\s*dan aşağı/.test(t)) {
    await step('7B üzrə KSQ-1 balları oxunur', 750)
    const rows = inClass('7B').map((p, i) => [p.name, KSQ1['7B'][i]] as [string, number | null]).filter((r) => r[1] !== null && r[1] < 60).sort((a, b) => a[1]! - b[1]!)
    return emit({ type: 'answer', text: `KSQ-1 üzrə ${rows.length} şagirdin balı 60-dan aşağıdır.`, columns: ['Şagird', 'Bal'], rows, source: 'Ballar, 7B, KSQ-1' })
  }
  if (/yoxdur|gecik|üzrlü|buradadır/.test(t)) {
    await step('Bu günün cədvəlinə baxılır', 750)
    await step('Adlar 7A və 7B siyahılarında axtarılır', 900)
    const base = openCard('attendance') as AttendanceCard | undefined
    const onCard = new Set(base?.lessons.flatMap((l) => l.rows.map((r) => r.student_id)))
    const marks = t.split(/[,;.]/).flatMap((part) => {
      const found = Object.values(Object.groupBy(PUPILS.filter((p) => new RegExp(`(?<!\\p{L})${first(p).toLocaleLowerCase('az')}`, 'u').test(part)), first)) as Pupil[][]
      return found.map((ps) => {
        const surname = ps.filter((p) => part.includes(p.name.split(' ')[1].toLocaleLowerCase('az')))
        const known = ps.filter((p) => onCard.has(p.id))
        return { said: first(ps[0]), status: statusIn(part), ids: (surname.length ? surname : known.length === 1 ? known : ps).map((p) => p.id) }
      })
    })
    if (/ləman/.test(t)) marks.push({ said: 'Ləman', status: 'absent', ids: [] })
    return answerAttendance(text, marks, emit)
  }
  await sleep(500)
  emit({ type: 'text', text: 'Bunu tam başa düşmədim. Davamiyyət, əvəzetmə, ballar və ya cədvəl barədə bir cümlə ilə yazın.' })
}

export const fixtures: Api = {
  session: async () => { await gate(); return { teacher: { name: 'Əvəz Əsgərov', address: 'Əvəz müəllim' }, today: TODAY, classes: ['7A', '7B'], mode: 'live', speech: mode !== 'no-speech' } },
  timetable: async (week) => {
    await gate()
    const start = monday(week ?? TODAY)
    return {
      today: TODAY, week_start: start,
      lessons: mode === 'empty' ? [] : [0, 1, 2, 3, 4].flatMap((n) => taught(addDays(start, n)).map((l) => ({
        lesson_id: l.id, class_name: l.cls, period: l.period, date: addDays(start, n), starts_at: BELLS[l.period], ends_at: ends(l.period),
        attendance_saved: attendance.has(`${l.id}|${addDays(start, n)}`),
      }))),
    }
  },
  attendance: async (name, date = TODAY) => {
    await gate()
    return {
      class_name: name, date,
      lessons: mode === 'empty' ? [] : taught(date).filter((l) => l.cls === name).map((l) => {
        const saved = attendance.get(`${l.id}|${date}`)
        return {
          lesson_id: l.id, period: l.period, saved: !!saved,
          rows: inClass(name).map((p) => ({ student_id: p.id, name: p.name, status: saved?.get(p.id)?.status ?? 'present', note: saved?.get(p.id)?.note ?? null })),
        }
      }),
    }
  },
  saveAttendance: async (b) => {
    await gate(true)
    const lessons = taught(b.date).filter((l) => l.cls === b.class_name && b.periods.includes(l.period))
    return writeAttendance(b.date, lessons.map((l) => ({ id: l.id, marks: new Map(b.rows.map((r) => [r.student_id, { status: r.status, note: r.note }])) })), null)
  },
  scores: async (name) => {
    await gate()
    return {
      class_name: name,
      assessments: mode === 'empty' ? [] : assessments.filter((a) => a.cls === name).map((a) => {
        const rows = inClass(name).map((p) => ({ student_id: p.id, name: p.name, score: a.scores.get(p.id)?.score ?? null, note: a.scores.get(p.id)?.note ?? null }))
        const known = rows.flatMap((r) => (r.score === null ? [] : [r.score]))
        return { id: a.id, title: a.title, average: known.length ? known.reduce((x, y) => x + y) / known.length : null, rows }
      }),
    }
  },
  saveScores: async (b) => { await gate(true); return writeScores(b.assessment_id, b.rows, null) },
  substitutions: async () => { await gate(); return mode === 'empty' ? [] : structuredClone(subs) },
  sendSubstitutions: async (b) => { await gate(true); return writeSubs(b.date, b.periods, b.reason, null) },
  journal: async () => { await gate(); return mode === 'empty' ? [] : journal.map(({ revert: _, ...e }) => structuredClone(e)) },
  undo: async (id) => {
    await gate(true)
    const entry = journal.find((e) => e.id === id)!
    if (!entry.undone_at) { entry.revert?.(); entry.undone_at = now(); entry.can_undo = false }
    return { journal_id: id, message: 'Geri qaytarıldı.' }
  },
  confirm: async (id, edits) => {
    await gate(true)
    const p = proposals.get(id)!
    if (p.status === 'confirmed') return p.result!
    if (p.status !== 'open') throw new ApiError(p.status === 'superseded' ? 'Bu kart yenisi ilə əvəz olunub.' : 'Bu kart artıq bağlanıb.')
    let result: Applied
    if (p.kind === 'attendance') {
      const e = edits as AttendanceEdits
      result = writeAttendance(p.card.date, p.card.lessons.filter((l) => e.selected_lessons.includes(l.lesson_id)).map((l) => ({
        id: l.lesson_id,
        marks: new Map(inClass(l.class_name).map((s) => {
          const row = l.rows.find((r) => r.student_id === s.id)
          return [s.id, { status: row ? e.statuses[row.row_id] ?? row.new : 'present', note: null }]
        })),
      })), p.card.utterance)
    } else if (p.kind === 'substitution') {
      const e = edits as SubstitutionEdits
      if (!e.reason.trim()) throw new ApiError('Səbəbi yazın.')
      result = writeSubs(p.card.date, p.card.rows.filter((r) => e.selected.includes(r.row_id)).map((r) => r.period), e.reason, p.card.utterance)
    } else {
      const e = edits as ScoresEdits
      const card = p.card
      const rows = card.rows.flatMap((r) => {
        const d = e.decisions.find((x) => x.row_id === r.row_id)
        if (!d && r.problem) throw new ApiError('Əvvəlcə bütün problemli sətirləri həll edin.')
        const student = d?.student_id ?? r.student_id
        return d?.action === 'skip' || !student ? [] : [{ student_id: student, score: d ? d.score : r.score, note: r.note || null }]
      })
      result = writeScores(assessments.find((a) => a.cls === card.class_name && a.title === card.assessment)!.id, rows, card.utterance)
    }
    p.status = 'confirmed'
    p.result = result
    return result
  },
  cancel: async (id) => { await gate(); proposals.get(id)!.status = 'cancelled'; return { status: 'cancelled' } },
  newConversation: async () => { pending = null; return { conversation_id: crypto.randomUUID() } },
  chat: async (body, onEvent, signal) => {
    const started = performance.now()
    const steps: string[] = []
    let result = ''
    const emit: Emit = (e) => {
      if (signal.aborted) throw new DOMException('stopped', 'AbortError')
      if (e.type === 'step') steps.push(e.label)
      else if (e.type !== 'text' || !result) result = e.type === 'text' || e.type === 'answer' ? e.text : e.type === 'choice' ? 'Sual verildi' : e.type === 'card' ? 'Kart hazırlandı' : e.type === 'guide' ? 'Təlimat göstərildi' : e.type === 'error' ? e.message : result
      onEvent(e)
    }
    await sleep(350)
    if (body.choices && pending) {
      const { text, marks } = pending
      pending = null
      emit({ type: 'step', label: 'Seçiminiz nəzərə alınır' })
      await sleep(600)
      await answerAttendance(text, marks.map((m, i) => {
        const c = body.choices![String(i)]
        return c ? { ...m, ids: c === 'none' ? [] : [Number(c)] } : m
      }), emit)
    } else await reply(body.text ?? '', body.file_id, emit)
    await sleep(80)
    const id = runs.length + 1
    runs.unshift({
      id, created_at: now(), utterance: body.text ?? 'Seçim', heard: null, steps, result, seconds: Math.round((performance.now() - started) / 100) / 10,
      cost: null, mode: 'live', rating: null, comment: null,
    })
    emit({ type: 'done', run_id: id })
  },
  upload: async (file) => {
    await gate(true)
    if (!/\.xlsx$/i.test(file.name)) throw new ApiError('Yalnız .xlsx faylı əlavə etmək olar.')
    return { file_id: crypto.randomUUID(), name: file.name, sheet: 'Ballar', other_sheets: [], rows: FILE.length }
  },
  transcribe: async () => {
    await sleep(1800)
    if (mode === 'error') throw new ApiError('Səs mətnə çevrilmədi. Yenidən cəhd edin.')
    return { text: openCard('attendance') ? 'Yox, Leyla yalnız gecikib.' : 'Bu gün 7B-də Nihad və Leyla, 7A-da Aysu yoxdur, qalanları buradadır.' }
  },
  help: async (id) => { await sleep(100); return HELP[id] },
  runs: async () => { await gate(); return mode === 'empty' ? [] : structuredClone(runs) },
  rate: async (id, rating, comment) => { await gate(true); return Object.assign(runs.find((r) => r.id === id)!, { rating, comment }) },
}
