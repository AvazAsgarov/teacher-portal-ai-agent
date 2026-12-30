import { useEffect, useRef } from 'react'
import { drops } from '../lib/silk'

/** The agent's presence: a drop cut from the living silk. It has no letter and no face, and it moves only with the cloth. */
export function Drop() {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const el = ref.current!
    drops.add(el)
    return () => { drops.delete(el) }
  }, [])
  return <span className="drop" aria-hidden="true"><canvas ref={ref} width={132} height={132} /></span>
}

/** A tick that draws itself. */
export const Tick = ({ size = 20 }: { size?: number }) => (
  <svg className="tick" width={size} height={size} viewBox="0 0 20 20" aria-hidden="true"><path pathLength={100} d="M4.5 10.6l3.7 3.7 7.3-8.4" /></svg>
)
