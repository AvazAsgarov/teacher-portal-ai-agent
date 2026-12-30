import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { message } from '../lib/hooks'
import { silk } from '../lib/silk'

const LIMIT = 60_000
export type MicState = 'idle' | 'asking' | 'listening' | 'writing'

/** Records, then hands over an editable transcript. It never sends anything itself. */
export function useMic(onText: (text: string) => void) {
  const [state, setState] = useState<MicState>('idle')
  const [error, setError] = useState('')
  const levels = useRef<number[]>([])
  const heardAt = useRef(0)
  const [since, setSince] = useState(0)
  const live = useRef<{ recorder: MediaRecorder; close: () => void; keep: boolean } | null>(null)

  const finish = useCallback((keep: boolean) => {
    if (!live.current || live.current.recorder.state === 'inactive') return
    live.current.keep = keep
    live.current.recorder.stop()
  }, [])
  useEffect(() => () => finish(false), [finish])

  const start = useCallback(async () => {
    setError('')
    setState('asking')
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } })
    } catch (e) {
      setState('idle')
      return setError((e as DOMException).name === 'NotAllowedError'
        ? 'Mikrofona icazə verilməyib. Brauzerin ünvan sətrindən icazə verin və ya cümləni yazın.'
        : 'Mikrofon tapılmadı. Cümləni yaza bilərsiniz.')
    }
    const audio = new AudioContext()
    const analyser = audio.createAnalyser()
    analyser.fftSize = 512
    audio.createMediaStreamSource(stream).connect(analyser)
    const wave = new Float32Array(analyser.fftSize)
    levels.current = []
    const meter = setInterval(() => {
      analyser.getFloatTimeDomainData(wave)
      const rms = Math.sqrt(wave.reduce((sum, v) => sum + v * v, 0) / wave.length)
      // Loudness is heard on a curve: a quiet voice must still move the line.
      silk.level = Math.min(1, Math.max(0, Math.sqrt(rms) * 2 - 0.1))
      levels.current.push(silk.level)
      heardAt.current = performance.now()
    }, 50)
    // Mono Opus at 32 kbit/s: the same transcript, back in about half the time.
    const opus = 'audio/webm;codecs=opus'
    const recorder = new MediaRecorder(stream, { audioBitsPerSecond: 32_000, ...(MediaRecorder.isTypeSupported(opus) && { mimeType: opus }) })
    const chunks: Blob[] = []
    const limit = setTimeout(() => finish(true), LIMIT)
    const close = () => {
      clearInterval(meter)
      clearTimeout(limit)
      stream.getTracks().forEach((t) => t.stop())
      void audio.close()
      silk.level = 0
      silk.mood = 'rest'
    }
    const session = { recorder, close, keep: false }
    live.current = session
    recorder.ondataavailable = (e) => chunks.push(e.data)
    recorder.onstop = async () => {
      close()
      live.current = null
      if (!session.keep) return setState('idle')
      setState('writing')
      try {
        const { text } = await api.transcribe(new Blob(chunks, { type: recorder.mimeType }))
        if (text.trim()) onText(text.trim())
        else setError('Səs eşidilmədi. Yenidən deyin və ya yazın.')
      } catch (e) {
        setError(`Səs mətnə çevrilmədi. ${message(e)}`)
      }
      setState('idle')
    }
    recorder.start()
    silk.mood = 'listen'
    setSince(performance.now())
    setState('listening')
  }, [finish, onText])

  return { state, error, clearError: () => setError(''), levels, heardAt, since, start, stop: () => finish(true), cancel: () => finish(false) }
}
