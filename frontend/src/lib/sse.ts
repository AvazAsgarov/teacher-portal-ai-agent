import { ApiError } from './error'
import type { AgentEvent } from './types'

/** Reads `data: <json>` blocks. A stream that stops before `done` is an error, never a silent half answer. */
export async function readEvents(body: ReadableStream<Uint8Array>, onEvent: (e: AgentEvent) => void) {
  const reader = body.pipeThrough(new TextDecoderStream() as unknown as ReadableWritablePair<string, Uint8Array>).getReader()
  let buffer = ''
  let done = false
  const flush = (block: string) => {
    const data = block.split(/\r?\n/).filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trimStart()).join('\n')
    if (!data) return
    const event = JSON.parse(data) as AgentEvent
    done ||= event.type === 'done'
    onEvent(event)
  }
  for (;;) {
    const { value, done: end } = await reader.read()
    if (value) buffer += value
    const blocks = buffer.split(/\r?\n\r?\n/)
    buffer = blocks.pop()!
    blocks.forEach(flush)
    if (end) break
  }
  flush(buffer)
  if (!done) throw new ApiError('Cavab yarımçıq qaldı. Yenidən cəhd edin.')
}
