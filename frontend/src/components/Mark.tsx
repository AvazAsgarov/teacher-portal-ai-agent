/** The letter ə. While the agent works, its stroke draws itself. */
export function Mark({ size = 32, working = false }: { size?: number; working?: boolean }) {
  return (
    <span className={`mark${working ? ' working' : ''}`} style={{ width: size, height: size }} aria-hidden="true">
      <svg viewBox="0 0 32 32"><path pathLength={100} d="M22.5 16.4H9.5a6.5 6.5 0 0 0 13 0 6.5 6.5 0 0 0-11.2-4.5" /></svg>
    </span>
  )
}

/** A tick that draws itself. */
export const Tick = ({ size = 20 }: { size?: number }) => (
  <svg className="tick" width={size} height={size} viewBox="0 0 20 20" aria-hidden="true"><path pathLength={100} d="M4.5 10.6l3.7 3.7 7.3-8.4" /></svg>
)
