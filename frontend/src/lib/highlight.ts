let stop = () => {}

/** Scrolls to a `data-help` element and rings it until a click or Esc. Waits a moment for the page to load it. */
export async function highlight(target: string, caption = 'Bura klikləyin') {
  stop()
  let cancelled = false
  stop = () => { cancelled = true }
  let element: HTMLElement | null = null
  for (let i = 0; i < 50 && !element; i++) {
    await new Promise((r) => setTimeout(r, 80))
    if (cancelled) return
    element = document.querySelector<HTMLElement>(`[data-help="${target}"]`)
  }
  if (!element) return
  const found = element
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches
  found.scrollIntoView({ block: 'center', behavior: calm ? 'auto' : 'smooth' })
  const ring = document.createElement('div')
  ring.className = 'help-ring'
  ring.dataset.testid = 'help-ring'
  ring.setAttribute('role', 'status')
  const label = document.createElement('span')
  label.textContent = caption
  ring.append(label)
  document.body.append(ring)
  let frame = 0
  const follow = () => {
    const r = found.getBoundingClientRect()
    if (!found.isConnected) return end()
    ring.style.cssText = `left:${r.left - 8}px;top:${r.top - 8}px;width:${r.width + 16}px;height:${r.height + 16}px;border-radius:${parseFloat(getComputedStyle(found).borderRadius) + 8 || 16}px`
    ring.classList.toggle('above', r.bottom + 70 > innerHeight)
    ring.classList.toggle('flip', r.left + 240 > innerWidth)
    frame = requestAnimationFrame(follow)
  }
  const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); end() } }
  const end = () => {
    cancelAnimationFrame(frame)
    ring.remove()
    removeEventListener('pointerdown', end, true)
    removeEventListener('keydown', onKey, true)
    stop = () => {}
  }
  stop = end
  addEventListener('pointerdown', end, true)
  addEventListener('keydown', onKey, true)
  follow()
  if (found.matches('button, a, input, textarea, select')) found.focus({ preventScroll: true })
}
