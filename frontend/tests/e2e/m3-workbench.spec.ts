/// <reference types="node" />

import { expect, test, type Page } from '@playwright/test'

async function ensureBuyer(page: Page) {
  await page.goto('/support/start')
  const identity = await (await page.request.get('/api/v1/auth/me')).json()
  if (identity.role === 'buyer') return
  const registered = await page.request.post('/api/v1/auth/register', {
    headers: {
      'X-CSRF-Token': identity.csrf,
      'Idempotency-Key': `m3-register-${Date.now()}`,
    },
    data: {
      name: 'M3 验收买家',
      email: `m3-${Date.now()}@e2e.test`,
      password: 'e2e-buyer-password',
    },
  })
  expect(registered.status()).toBe(200)
  await page.reload()
}

async function loginStaff(page: Page) {
  await page.goto('/login')
  await page.getByLabel('邮箱', { exact: true }).fill('worker@e2e.test')
  await page.getByLabel('密码', { exact: true }).fill('e2e-only-password')
  await page.getByRole('button', { name: '登录', exact: true }).last().click()
  await expect(page).toHaveURL(/\/agent$/)
}

test('M3 workbench keeps drafts private and resolves with evidence', async ({ page, browser }) => {
  test.setTimeout(60_000)
  await ensureBuyer(page)
  const identity = await (await page.request.get('/api/v1/auth/me')).json()
  const createdResponse = await page.request.post('/api/v1/services', {
    headers: {
      'X-CSRF-Token': identity.csrf,
      'Idempotency-Key': `m3-create-${Date.now()}`,
    },
    data: { content: 'M3 人工接续验收', defer_analysis: true },
  })
  expect(createdResponse.status()).toBe(201)
  let service = await createdResponse.json()
  const handoffResponse = await page.request.post(
    `/api/v1/services/${service.service_ref}/actions`,
    {
      headers: {
        'X-CSRF-Token': identity.csrf,
        'Idempotency-Key': `m3-handoff-${Date.now()}`,
      },
      data: { action: 'handoff', expected_version: service.version },
    },
  )
  expect(handoffResponse.status()).toBe(200)
  service = await handoffResponse.json()
  const proof = await page.request.post(
    `/api/v1/services/${service.service_ref}/attachments`,
    {
      headers: {
        'X-CSRF-Token': identity.csrf,
        'Idempotency-Key': `m3-proof-${Date.now()}`,
      },
      multipart: {
        file: {
          name: 'm3-resolution-proof.png',
          mimeType: 'image/png',
          buffer: Buffer.from(
            'iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR4nGP8//8/AzbAhFV00EoAAFbUAw037MyjAAAAAElFTkSuQmCC',
            'base64',
          ),
        },
      },
    },
  )
  expect(proof.status(), await proof.text()).toBe(200)
  await page.goto(`/support/services/${service.service_ref}`)

  const context = await browser.newContext()
  const staff = await context.newPage()
  await loginStaff(staff)
  await staff.goto(`/agent?service=${service.service_ref}`)
  await staff.getByRole('button', { name: '接管服务', exact: true }).click()
  await staff.getByLabel('仅工作人员可见').fill('这是 M3 内部草稿，不应提前外发。')
  await staff.getByRole('button', { name: '保存内部草稿' }).click()
  expect(await page.locator('body').textContent()).not.toContain('这是 M3 内部草稿')
  await staff.getByRole('button', { name: '确认并发送已保存草稿' }).click()
  await expect(page.locator('.messages')).toContainText('这是 M3 内部草稿')

  await staff.getByLabel('办结摘要').fill('工作人员已核验证据并完成处理')
  await staff.getByRole('checkbox', { name: 'm3-resolution-proof.png', exact: true }).check()
  await staff.getByRole('button', { name: '提交结构化办结' }).click()
  await expect(staff.getByText('结构化办结', { exact: true })).toHaveCount(0)
  await expect(page.locator('.handoff-summary')).toHaveCount(0)
  await context.close()
})
