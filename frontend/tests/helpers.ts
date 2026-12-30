import { expect, type Page } from '@playwright/test'

export const ATTENDANCE = 'Bu gün 7B-də Nihad və Leyla, 7A-da Aysu yoxdur, qalanları buradadır.'
export const field = (page: Page) => page.getByLabel('Köməkçiyə tapşırıq')
export const cards = (page: Page) => page.getByTestId('card')
export const open = (page: Page, path = '/', fixture = '') => page.goto(`${path}${path.includes('?') ? '&' : '?'}speed=0.15${fixture && `&fixture=${fixture}`}`)
export const section = (page: Page, name: string) => page.getByRole('navigation', { name: 'Bölmələr' }).getByRole('link', { name }).click()
export async function say(page: Page, text: string) {
  await field(page).fill(text)
  await field(page).press('Enter')
}
export async function attendanceCard(page: Page) {
  await say(page, ATTENDANCE)
  await page.getByRole('button', { name: /Aysu Kərimli/ }).click()
  await expect(cards(page)).toHaveCount(1)
}
export const SCORES_FILE = { name: 'scores-mixed.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from('fixture') }
