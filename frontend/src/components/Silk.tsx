import { useEffect, useRef } from 'react'
import { drape } from '../lib/silk'

export function Silk({ place, busy }: { place: 'home' | 'talk' | 'page'; busy: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => drape(ref.current!), [])
  return <div className="silk" data-place={place} data-busy={busy} aria-hidden="true"><canvas ref={ref} /></div>
}
