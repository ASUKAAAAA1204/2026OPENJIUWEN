import { expect, test } from '@playwright/test'
import { workbenchApi } from './helpers/workbenchApi'

test.beforeEach(async ({ page }) => workbenchApi(page))

test('桌面端侧栏固定在视口顶部，主内容独立滚动', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  const nav = page.locator('.workbench-nav')
  await expect(nav).toBeVisible()
  expect(Math.abs(await nav.evaluate(el => el.getBoundingClientRect().top))).toBeLessThan(1)

  await page.evaluate(() => {
    const body = document.querySelector('.workbench-body')
    const spacer = document.createElement('div')
    spacer.id = 'layout-scroll-spacer'
    spacer.style.height = '2400px'
    body?.append(spacer)
    window.scrollTo(0, 900)
  })
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0)
  expect(Math.abs(await nav.evaluate(el => el.getBoundingClientRect().top))).toBeLessThan(1)
})

test('移动端侧栏回到普通顶部导航', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  const nav = page.locator('.workbench-nav')
  await expect(nav).toBeVisible()
  await expect.poll(() => nav.evaluate(el => getComputedStyle(el).position)).toBe('static')
  expect(await nav.evaluate(el => el.getBoundingClientRect().height)).toBeLessThan(320)
})
