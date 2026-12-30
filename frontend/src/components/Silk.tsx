import { useEffect, useRef } from 'react'
import { drape } from '../lib/silk'

export function Silk({ place }: { place: 'home' | 'talk' | 'page' }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => drape(ref.current!), [])
  return <div className="silk" data-place={place} aria-hidden="true"><canvas ref={ref} /></div>
}
