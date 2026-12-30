import { expect, test } from '@playwright/test'
import { serverMessage } from '../src/lib/error'
import { dayTime, ink, ordinal, parseScore } from '../src/lib/format'
import { readEvents } from '../src/lib/sse'
import type { AgentEvent } from '../src/lib/types'
import { open, section } from './helpers'

const PAGES: Record<string, string[]> = {
  '/': ['timetable'], '/timetable': ['timetable'], '/attendance/7B': ['attendance-status', 'attendance-save'],
  '/scores/7B': ['scores-import', 'scores-save'], '/substitutions': ['substitution-new', 'substitution-send'], '/journal': [], '/history': [],
}
for (const [path, targets] of Object.entries(PAGES)) {
  test(`${path} has its help targets and no sideways scroll`, async ({ page }) => {
    await open(page, path)
    for (const t of [...targets, 'assistant-open']) await expect(page.locator(`[data-help="${t}"]`)).toHaveCount(1)
    await expect(page.getByText(/DEMO|uydurma/)).toHaveCount(0)
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 800 })
      expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0)
    }
  })
}

test('attendance saved by hand appears in the journal and can be undone', async ({ page }) => {
  await open(page)
  await page.getByRole('link', { name: /1-ci dərs, 7B/ }).click()
  await page.getByRole('group', { name: 'Nihad Süleymanov, status' }).getByRole('radio', { name: 'Yoxdur' }).check()
  await page.getByRole('checkbox', { name: '2 dərsin hamısına' }).check()
  await page.getByRole('button', { name: 'Yadda saxla' }).dblclick()
  await expect(page.getByText('Davamiyyət yadda saxlanıldı: 2 dərs.')).toBeVisible()
  await section(page, 'Jurnal')
  const entry = page.locator('.entry')
  await expect(entry).toHaveCount(1)
  await expect(entry).toContainText('əl ilə')
  await page.locator('[data-help="journal-undo"]').click()
  await expect(entry).toContainText('Geri qaytarılıb')
})

test('a score over 100 cannot be saved and a blank is not zero', async ({ page }) => {
  await open(page, '/scores/7B')
  await page.getByLabel('Leyla Qasımova, bal').fill('105')
  await expect(page.getByRole('button', { name: 'Yadda saxla' })).toBeDisabled()
  await page.getByLabel('Leyla Qasımova, bal').fill('88')
  await expect(page.getByText('Yazılıb: 1  ·  Boş: 15')).toBeVisible()
  await page.getByRole('button', { name: 'Yadda saxla' }).click()
  await expect(page.locator('.save-bar .ok')).toBeVisible()
})

test('a substitution by hand needs a reason and is sent once', async ({ page }) => {
  await open(page, '/substitutions')
  await page.getByLabel('Tarix').selectOption('2027-02-09')
  await page.getByRole('button', { name: '4 sorğunu göndər' }).click()
  await expect(page.getByText('Səbəbi yazın.')).toBeVisible()
  await page.getByLabel('Səbəb').fill('Təlim')
  await page.getByRole('button', { name: '4 sorğunu göndər' }).dblclick()
  await expect(page.getByText('4 dərs üçün sorğu göndərildi: 9 fevral.')).toBeVisible()
  await expect(page.getByRole('list', { name: 'Sorğular' }).getByRole('listitem')).toHaveCount(5)
})

test('unsaved edits are not lost silently', async ({ page }) => {
  await open(page, '/attendance/7B')
  const absent = page.getByRole('group', { name: 'Leyla Qasımova, status' }).getByRole('radio', { name: 'Yoxdur' })
  await absent.check()
  page.once('dialog', (d) => d.dismiss())
  await section(page, 'Jurnal')
  await expect(absent).toBeChecked()
  page.once('dialog', (d) => d.accept())
  await section(page, 'Jurnal')
  await expect(page.getByRole('heading', { name: 'Jurnal boşdur' })).toBeVisible()
})

test('a failed save keeps the edits, a failed reload keeps the old data', async ({ page }) => {
  await open(page, '/scores/7B', 'save-error')
  await page.getByLabel('Leyla Qasımova, bal').fill('88')
  await page.getByRole('button', { name: 'Yadda saxla' }).click()
  await expect(page.getByText('Yadda saxlanılmadı. Serverlə əlaqə yoxdur.')).toBeVisible()
  await expect(page.getByLabel('Leyla Qasımova, bal')).toHaveValue('88')
  await open(page, '/scores/7A', 'stale')
  await page.getByLabel('Aysu Kərimli, bal').fill('91')
  await page.getByRole('button', { name: 'Yadda saxla' }).click()
  await expect(page.getByRole('heading', { name: 'Məlumat yenilənmədi' })).toBeVisible()
  await expect(page.getByLabel('Aysu Kərimli, bal')).toHaveValue('91')
})

test('empty and failed pages explain themselves', async ({ page }) => {
  for (const [path, title] of [['/journal', 'Jurnal boşdur'], ['/history', 'Hələ tapşırıq yoxdur'], ['/timetable', 'Bu həftə dərsiniz yoxdur']]) {
    await open(page, path, 'empty')
    await expect(page.getByRole('heading', { name: title })).toBeVisible()
  }
  await open(page, '/scores/7B', 'error')
  await expect(page.getByRole('button', { name: 'Yenidən cəhd et' })).toBeVisible()
})

test('text helpers', () => {
  expect([1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(ordinal)).toEqual(['1-ci', '2-ci', '3-cü', '4-cü', '5-ci', '6-cı', '7-ci', '8-ci', '9-cu', '10-cu'])
  expect(['', '88', '7,5', '100', '101', 'q/b'].map(parseScore)).toEqual([null, 88, 7.5, 100, undefined, undefined])
  expect(dayTime('2027-02-02T21:30:00+00:00')).toBe('3 fevral, 01:30')
  expect(ink('Nihadla İlkin 7 b-də', ['7B', 'Nihad', 'İlkin']).filter((p) => p.inked).map((p) => p.text)).toEqual(['Nihadla', 'İlkin', '7 b-də'])
  expect(serverMessage({ detail: { code: 'stale', message: 'Məlumat dəyişib.' } }, 409)).toBe('Məlumat dəyişib.')
  expect(serverMessage({ detail: 'Not Found' }, 404)).toBe('Server sorğunu yerinə yetirmədi (kod 404).')
})

test('server events survive being cut anywhere, and a cut stream is an error', async () => {
  const text = 'data: {"type":"step","label":"Cədvələ baxılır"}\r\n\r\ndata: {"type":"done","run_id":7}\n\n'
  const bytes = new TextEncoder().encode(text)
  const stream = (b: Uint8Array) => new ReadableStream<Uint8Array>({ start(c) { for (const x of b) c.enqueue(new Uint8Array([x])); c.close() } })
  const seen: AgentEvent[] = []
  await readEvents(stream(bytes), (e) => seen.push(e))
  expect(seen).toEqual([{ type: 'step', label: 'Cədvələ baxılır' }, { type: 'done', run_id: 7 }])
  await expect(readEvents(stream(bytes.slice(0, 60)), () => {})).rejects.toThrow('yarımçıq')
})
