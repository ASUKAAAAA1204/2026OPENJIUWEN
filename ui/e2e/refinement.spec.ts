import { test, expect } from '@playwright/test'
import { mkdir } from 'node:fs/promises'

test('正式工作台六板块在桌面和移动端保持导航、动效及故障态可用', async ({ page }) => {
  const directory = '../docs/reviews/ui/workbench-refinement'
  await mkdir(directory, { recursive: true })
  await page.route('**/api/v27/**', route => route.fulfill({ status: 503, json: { message: 'Service unavailable' } }))
  for (const width of [1440, 1024, 390, 320]) {
    await page.setViewportSize({ width, height: 900 })
    await page.emulateMedia({ reducedMotion: width < 640 ? 'reduce' : 'no-preference' })
    await page.goto('/')
    const content = page.locator('#workspace-content')
    const sections = ['工作台', '运行记录', '人工审批', '证据与债务', '版本评估', '设置']
    for (const [i, section] of sections.entries()) {
      const trigger = page.getByRole('button', { name: section, exact: section !== '设置' })
        .and(page.locator('.workbench-nav button'))
      await trigger.focus()
      await page.keyboard.press('Enter')
      await expect(trigger).toBeFocused()
      await expect(trigger).toHaveAttribute('aria-current', 'page')
      const main = content.getByRole('main')
      await expect(main.getByRole('heading', { level: 1, name: section })).toBeVisible()
      await expect(main.getByRole('alert').first()).toBeVisible()
      await expect(main).toHaveCSS('animation-name', width < 640 ? 'none' : 'workspace-arrive')
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      if (width === 1440 || width === 320) {
        await page.screenshot({ path: directory + '/section-' + (i + 1) + '-' + width + '.png', animations: 'disabled', fullPage: true })
      }
    }
  }
})
