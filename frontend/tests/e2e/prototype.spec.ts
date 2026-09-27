import { expect, test, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

const prototypePaths = [
  '/prototype',
  '/prototype/products',
  '/prototype/products/a085g00000GjKGLAA3',
  '/prototype/search',
  '/prototype/services',
  '/prototype/services/TW-20260927-018',
  '/prototype/orders',
  '/prototype/contact',
  '/prototype/account',
  '/prototype/login',
  '/prototype/staff/services',
  '/prototype/staff/knowledge',
  '/prototype/staff/products',
  '/prototype/staff/analytics',
  '/prototype/guide',
]

async function resetPrototype(page: Page) {
  await page.goto('/prototype')
  await page.evaluate(() => {
    localStorage.removeItem('traceweave-prototype-v1')
    localStorage.removeItem('traceweave-prototype-v2')
  })
  await page.reload()
}

test.beforeEach(async ({ page }) => {
  await resetPrototype(page)
})

test('prototype boot stays independent from the live API', async ({ page }) => {
  const apiRequests: string[] = []
  page.on('request', request => {
    if (request.url().includes('/api/')) apiRequests.push(request.url())
  })
  await page.reload()
  await expect(page.locator('.pt-header')).toBeVisible()
  expect(apiRequests).toEqual([])
})

test('prototype routes render without backend and remain responsive', async ({ page }) => {
  test.setTimeout(120_000)
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))

  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 980 })
    for (const path of prototypePaths) {
      await page.goto(path)
      await expect(page.locator('.pt-header')).toBeVisible()
      await expect(page.locator('#prototype-content h1').first()).toBeVisible()
      await expect.poll(
        () => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
        { message: `${path} overflows at ${width}px` },
      ).toBeLessThanOrEqual(0)
    }
  }

  await page.goto('/prototype')
  await expect.poll(() => page.locator('img').first().evaluate(image => (image as HTMLImageElement).naturalWidth), { timeout: 20_000 }).toBeGreaterThan(0)
  const audit = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa']).analyze()
  expect(audit.violations.map(violation => ({
    id: violation.id,
    targets: violation.nodes.map(node => node.target),
  }))).toEqual([])
  expect(errors).toEqual([])
})

test('catalog exposes the full audited snapshot and real S1 Pro profile', async ({ page }) => {
  await page.goto('/prototype/products')
  await expect(page.getByText('241', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('5,456', { exact: true }).first()).toBeVisible()
  await page.getByPlaceholder('搜索产品名称、型号或品类').fill('T2080')
  await expect(page.getByRole('link', { name: /eufy S1 Pro/ })).toBeVisible()
  await page.getByRole('link', { name: /eufy S1 Pro/ }).click()
  await expect(page).toHaveURL(/a085g00000GjKGLAA3/)
  await expect(page.locator('h1')).toHaveText('eufy S1 Pro')
  await expect(page.getByText('官网当前未公开结构化产品介绍')).toBeVisible()
  await page.getByRole('button', { name: /全部资料/ }).click()
  await expect(page.getByText('eufy S1 Pro User Guide (T2080)')).toBeVisible()
  await page.locator('.pt-resource-toolbar select').selectOption('troubleshooting')
  await page.locator('.pt-resource-list article').first().getByRole('button', { name: '查看内容' }).click()
  await expect(page.locator('.pt-resource-copy p').first()).toBeVisible()
  await page.getByRole('button', { name: '关闭资料' }).click()

  const persistedKeys = await page.evaluate(() => Object.keys(
    JSON.parse(localStorage.getItem('traceweave-prototype-v2') || '{}'),
  ))
  expect(persistedKeys).not.toContain('products')
  expect(persistedKeys).not.toContain('resources')
})

test('buyer creates an explicit service and keeps resource reading separate from task completion', async ({ page }) => {
  await page.goto('/prototype')
  await page.getByLabel('问题描述').fill('验收：滚筒清洁后仍有持续异响')
  await page.getByRole('button', { name: '继续确认' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.getByRole('button', { name: /确认发起/ }).click()
  await expect(page).toHaveURL(/\/prototype\/services\/TW-/)
  await expect(page.locator('h1')).toContainText('验收：滚筒清洁后仍有持续异响')

  await page.goto('/prototype/services/TW-20260927-018')
  await page.getByRole('button', { name: /打开资料/ }).first().click()
  await expect(page.getByRole('dialog', { name: /S1 Pro Cleaning and Maintenance/ })).toBeVisible()
  await page.getByRole('button', { name: '关闭资料' }).click()
  await expect(page.getByText('故障排查', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '未解决' }).click()
  await expect(page.locator('.pt-next-action')).toContainText('正在生成下一步排查建议')
})

test('staff takeover, resource push and proposal stay on the same service', async ({ page }) => {
  await page.goto('/prototype/staff/services?service=TW-20260927-018')
  await page.getByRole('button', { name: '接管服务' }).click()
  await expect(page.getByLabel('回复买家')).toBeEnabled()
  await page.getByLabel('回复买家').fill('请先停止运行并确认滚筒已经完全晾干。')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.locator('.pt-thread-events')).toContainText('请先停止运行并确认滚筒已经完全晾干。')

  await page.getByRole('button', { name: /推送并记录版本/ }).click()
  await expect(page.locator('.pt-thread-events')).toContainText('已发送')
  await page.getByRole('button', { name: '提出处理方案' }).click()
  await page.getByRole('button', { name: '发送方案给买家' }).click()

  await page.goto('/prototype/services/TW-20260927-018')
  await expect(page.getByRole('button', { name: '确认此方案' })).toBeVisible()
  await expect(page.locator('.pt-timeline')).toContainText('已发送')
  await page.getByRole('button', { name: '确认此方案' }).click()
  await expect(page.locator('.pt-next-action')).toContainText('等待业务系统登记回执')
})

test('captures desktop and mobile reference screens', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 980 })
  await page.goto('/prototype')
  await page.screenshot({ path: '../_shots/prototype-home-desktop.png', fullPage: true })
  await page.goto('/prototype/services/TW-20260927-018')
  await page.screenshot({ path: '../_shots/prototype-service-desktop.png', fullPage: true })
  await page.goto('/prototype/staff/services?service=TW-20260927-018')
  await page.screenshot({ path: '../_shots/prototype-workbench-desktop.png', fullPage: true })

  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/prototype')
  await page.screenshot({ path: '../_shots/prototype-home-mobile.png', fullPage: true })
  await page.goto('/prototype/services/TW-20260927-018')
  await page.screenshot({ path: '../_shots/prototype-service-mobile.png', fullPage: true })
})
