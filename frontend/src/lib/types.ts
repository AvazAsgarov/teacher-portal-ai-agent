// Mirrors backend/app/contracts.py and the replies of backend/app/routes.
export type Status = 'present' | 'absent' | 'late' | 'excused'
export type Kind = 'attendance' | 'substitution' | 'scores'
export interface Option { value: string; label: string }
export interface Question { id: string; text: string; options: Option[] }

export interface AttendanceRow {
  row_id: string; student_id: number; name: string; old: Status | null; new: Status
  old_note?: string | null; note?: string | null
}
export interface LessonBlock {
  lesson_id: number; class_name: string; period: number; rows: AttendanceRow[]
  present_count: number; started: boolean; selected: boolean
}
export interface AttendanceCard {
  proposal_id: number; date: string; weekday: string; utterance: string; warnings: string[]; lessons: LessonBlock[]
}
export interface AttendanceEdits { selected_lessons: number[]; statuses: Record<string, Status> }

export interface SubstitutionRow {
  row_id: string; lesson_id: number; class_name: string; period: number; exists: boolean; selected: boolean
}
export interface SubstitutionCard {
  proposal_id: number; date: string; weekday: string; utterance: string; reason: string | null; rows: SubstitutionRow[]
}
export interface SubstitutionEdits { selected: string[]; reason: string }

export type Problem = 'misspelled' | 'unknown' | 'out_of_range' | 'duplicate' | 'formula' | 'overwrite'
export interface ScoreRow {
  row_id: string; file_name: string; student_id: number | null; name: string; score: number | null; old: number | null
  /** What the file cell said, before any reading of it. */
  raw_score: string
  note: string; old_note: string | null; problem: Problem | null; suggestions: Option[]
}
export interface ScoresCard {
  proposal_id: number; class_name: string; assessment: string; utterance: string; rows: ScoreRow[]; missing: string[]; warnings: string[]
}
export interface RowDecision { row_id: string; action: 'accept' | 'skip'; student_id: number | null; score: number | null }
export interface ScoresEdits { decisions: RowDecision[] }

export type CardOf =
  | { kind: 'attendance'; card: AttendanceCard }
  | { kind: 'substitution'; card: SubstitutionCard }
  | { kind: 'scores'; card: ScoresCard }
export type Cell = string | number | null
export interface Answer { text: string; columns: string[]; rows: Cell[][]; source: string }
export type AgentEvent =
  | { type: 'step'; label: string }
  | { type: 'text'; text: string }
  | ({ type: 'answer' } & Answer)
  | { type: 'choice'; questions: Question[] }
  | ({ type: 'card' } & CardOf)
  | { type: 'guide'; article: string }
  | { type: 'error'; code: string; message: string }
  | { type: 'done'; run_id: number }

export interface Session { teacher: { name: string; /** How the teacher is spoken to, such as "Əvəz müəllim". */ address: string }; today: string; classes: string[]; mode: 'live' | 'replay' | 'offline'; speech: boolean }
export interface Lesson {
  lesson_id: number; class_name: string; period: number; date: string; starts_at: string; ends_at: string; attendance_saved: boolean
}
export interface Timetable { today: string; week_start: string; lessons: Lesson[] }
export interface PupilStatus { student_id: number; name: string; status: Status; note: string | null }
export interface AttendanceSheet {
  class_name: string; date: string; lessons: { lesson_id: number; period: number; saved: boolean; rows: PupilStatus[] }[]
}
export interface ManualAttendance {
  date: string; class_name: string; periods: number[]
  /** `note`: null keeps the saved note, "" clears it. */
  rows: { student_id: number; status: Status; note: string | null }[]
}
export interface PupilScore { student_id: number; name: string; score: number | null; note: string | null }
export interface Assessment { id: number; title: string; average: number | null; rows: PupilScore[] }
export interface ScoreSheet { class_name: string; assessments: Assessment[] }
export interface ManualScores {
  class_name: string; assessment_id: number; rows: { student_id: number; score: number | null; note: string | null }[]
}
export interface Substitution { id: number; date: string; class_name: string; period: number; reason: string; status: string }
export interface ManualSubstitution { date: string; periods: number[]; reason: string }
export interface JournalEntry {
  id: number; kind: Kind; title: string; utterance: string | null
  changes: { name: string; before: string | null; after: string | null }[]
  created_at: string; undone_at: string | null; can_undo: boolean
}
/** A save that changed nothing has no journal entry and cannot be undone. */
export interface Applied { journal_id: number | null; message: string; can_undo?: boolean; status?: string; kind?: Kind }
export interface UploadedFile { file_id: string; name: string; sheet: string; other_sheets: string[]; rows: number }
export interface Article { id: string; title: string; steps: string[]; page: string; target: string; example: string | null }
export interface Run {
  id: number; created_at: string; utterance: string; heard: string | null; steps: string[]; result: string
  seconds: number; cost: number | null; mode: string; rating: 'good' | 'bad' | null; comment: string | null
}
export interface ChatBody { conversation_id: string; text?: string; choices?: Record<string, string>; file_id?: string }

export interface Api {
  session(): Promise<Session>
  timetable(week?: string): Promise<Timetable>
  attendance(name: string, date?: string): Promise<AttendanceSheet>
  saveAttendance(body: ManualAttendance): Promise<Applied>
  scores(name: string): Promise<ScoreSheet>
  saveScores(body: ManualScores): Promise<Applied>
  substitutions(): Promise<Substitution[]>
  sendSubstitutions(body: ManualSubstitution): Promise<Applied>
  journal(): Promise<JournalEntry[]>
  undo(id: number): Promise<Applied>
  confirm(id: number, edits: AttendanceEdits | SubstitutionEdits | ScoresEdits): Promise<Applied>
  cancel(id: number): Promise<{ status: string }>
  newConversation(): Promise<{ conversation_id: string }>
  chat(body: ChatBody, onEvent: (e: AgentEvent) => void, signal: AbortSignal): Promise<void>
  upload(file: File): Promise<UploadedFile>
  transcribe(audio: Blob): Promise<{ text: string }>
  help(id: string): Promise<Article>
  runs(): Promise<Run[]>
  rate(id: number, rating: 'good' | 'bad', comment: string): Promise<Run>
}
