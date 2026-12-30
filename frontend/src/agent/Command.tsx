import { useCallback, useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from 'react'
import { ArrowUp, FileXls, Microphone, Paperclip, Stop, X } from '@phosphor-icons/react'
import { EXAMPLES } from './examples'
import { useMic } from './mic'
import { useAgent } from './state'

/** The one place to talk to the agent. The same field, with the same text, on home, in the conversation and in the dock. */
export function Command({ variant, onFocus }: { variant: 'hero' | 'bar'; onFocus?: () => void }) {
  const a = useAgent()
  const { draft, setDraft, session } = a
  const field = useRef<HTMLTextAreaElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const [heard, setHeard] = useState(false)
  const [phrases, setPhrases] = useState(false)
  const [over, setOver] = useState(false)
  const onText = useCallback((text: string) => {
    setDraft(text)
    setHeard(true)
    requestAnimationFrame(() => { field.current?.focus(); field.current?.setSelectionRange(text.length, text.length) })
  }, [setDraft])
  const mic = useMic(onText)
  useEffect(() => { if (!draft) setHeard(false) }, [draft])
  useEffect(() => { if (variant === 'hero') field.current?.focus({ preventScroll: true }) }, [variant])

  const send = () => { mic.clearError(); a.clearFileError(); a.send() }
  const onKey = (e: KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); if (!a.busy) send() }
  }
  const drop = (e: DragEvent) => {
    e.preventDefault()
    setOver(false)
    const f = e.dataTransfer.files[0]
    if (f) void a.attach(f)
  }
  const talking = mic.state === 'listening' || mic.state === 'writing'
  const problem = mic.error || a.fileError
  return (
    <div className="command-wrap" data-variant={variant}>
      {problem && <p className="command-note bad" role="alert">{problem}</p>}
      {phrases && (
        <div className="phrases">
          <p>Səs tanıma bu kompüterdə qoşulmayıb. Nümunə cümlə seçə bilərsiniz:</p>
          {EXAMPLES.map((x) => <button key={x.text} type="button" onClick={() => { setDraft(x.text); setPhrases(false); field.current?.focus() }}>{x.text}</button>)}
        </div>
      )}
      <form className="command" data-help={variant === 'hero' ? 'assistant-open' : undefined} data-state={mic.state} data-over={over}
        onSubmit={(e) => { e.preventDefault(); if (!a.busy) send() }}
        onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={drop}>
        {talking ? <Listening mic={mic} /> : (
          <textarea ref={field} rows={1} aria-label="Köməkçiyə tapşırıq" value={draft} maxLength={1000}
            placeholder={variant === 'hero' ? 'Nə etmək lazımdır? Bir cümlə ilə yazın və ya deyin.' : 'Tapşırıq yazın və ya deyin'}
            onFocus={onFocus} onChange={(e) => setDraft(e.target.value)} onKeyDown={onKey} />
        )}
        <div className="command-tools">
          {talking ? (
            <>
              <button type="button" className="button quiet" onClick={mic.cancel} disabled={mic.state === 'writing'}>Ləğv et</button>
              <button type="button" className="button primary" onClick={mic.stop} disabled={mic.state === 'writing'}>
                {mic.state === 'writing' ? 'Mətnə çevrilir…' : 'Bitir'}
              </button>
            </>
          ) : (
            <>
              <input ref={picker} type="file" accept=".xlsx" hidden data-testid="command-file"
                onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void a.attach(f) }} />
              <button type="button" className="tool" aria-label="Excel faylı əlavə et" title="Excel faylı əlavə et" onClick={() => picker.current?.click()}><Paperclip /></button>
              {(a.file || a.uploading) && (
                <span className="file-chip" data-busy={!!a.uploading}>
                  <FileXls weight="fill" /> <span>{a.uploading ?? a.file!.name}</span>
                  {a.uploading ? <small>oxunur…</small> : <button type="button" aria-label="Faylı çıxar" onClick={a.detach}><X weight="bold" /></button>}
                </span>
              )}
              <span className="command-hint" role="status">{a.queued ? 'Fayl oxunan kimi göndəriləcək.' : heard && draft ? 'Səsdən yazıldı. Göndərməzdən əvvəl yoxlayın.' : ''}</span>
              <button type="button" className="tool mic" aria-label="Səslə de" title="Səslə de" disabled={mic.state === 'asking' || a.busy}
                aria-expanded={session?.speech === false ? phrases : undefined}
                onClick={() => (session?.speech === false ? setPhrases((v) => !v) : void mic.start())}>{variant === 'hero' && 'Səslə de'}<Microphone /></button>
              {a.busy
                ? <button type="button" className="send" aria-label="Dayandır" title="Dayandır" onClick={a.stop}><Stop weight="fill" /></button>
                : <button className="send" aria-label="Göndər" title="Göndər" disabled={!draft.trim() || a.queued}><ArrowUp weight="bold" /></button>}
            </>
          )}
        </div>
      </form>
    </div>
  )
}

function Listening({ mic }: { mic: ReturnType<typeof useMic> }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const clock = useRef<HTMLSpanElement>(null)
  const { levels, heardAt, since, state } = mic
  useEffect(() => {
    const el = canvas.current!
    const g = el.getContext('2d')!
    const scale = Math.min(2, devicePixelRatio)
    const calm = matchMedia('(prefers-reduced-motion: reduce)').matches
    const began = performance.now()
    let frame = 0
    const draw = () => {
      frame = requestAnimationFrame(draw)
      const w = el.clientWidth, h = el.clientHeight
      if (el.width !== w * scale) { el.width = w * scale; el.height = h * scale }
      g.setTransform(scale, 0, 0, scale, 0, 0)
      g.clearRect(0, 0, w, h)
      const n = Math.floor(w / 6)
      const recent = levels.current.slice(-n)
      // Between two readings the line keeps gliding, so the voice flows instead of jumping.
      const glide = state === 'writing' || calm ? 0 : Math.min(1, (performance.now() - heardAt.current) / 50)
      for (let i = 0; i < n; i++) {
        const v = recent[recent.length - n + i]
        // While it is being written down, the voice settles into a line and a slow light reads along it.
        const t = state === 'writing' ? (performance.now() - began) / 1000 : 0
        const settle = Math.exp(-t * 3)
        const read = calm ? 1 : Math.exp(-(((i / n - ((t * 0.55) % 1.3) + 0.15) * 7) ** 2))
        const bar = v === undefined ? 3 : Math.max(3, v * h * settle * (i === n - 1 && glide ? glide : 1))
        g.globalAlpha = (state === 'writing' ? 0.25 + 0.75 * Math.max(settle, read) : 1) * Math.min(1, (i + 1) / 24)
        g.fillStyle = v === undefined && state !== 'writing' ? '#c3cadd' : '#2742b8'
        g.beginPath()
        g.roundRect((i + 1 - glide) * 6 - 3, (h - bar) / 2, 3, bar, 1.5)
        g.fill()
      }
      if (clock.current && state === 'listening') {
        const s = Math.floor((performance.now() - since) / 1000)
        clock.current.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
      }
    }
    draw()
    return () => cancelAnimationFrame(frame)
  }, [levels, heardAt, since, state])
  return (
    <div className="listening">
      <span role="status">{state === 'writing' ? 'Yazıya çevrilir' : 'Dinləyirəm'}</span>
      <canvas ref={canvas} />
      <span ref={clock} className="clock">0:00</span>
    </div>
  )
}
