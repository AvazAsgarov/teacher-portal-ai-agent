// Separate module: api.ts loads the fixtures while it is still initialising.

/** An error whose message is written for the teacher, in Azerbaijani. */
export class ApiError extends Error {}

/** Only `detail.message` is written for the teacher; a plain string or list is framework English. */
export function serverMessage(body: unknown, status: number): string {
  const detail = (body as { detail?: { message?: unknown } } | null)?.detail
  return typeof detail?.message === 'string' ? detail.message : `Server sorğunu yerinə yetirmədi (kod ${status}).`
}
