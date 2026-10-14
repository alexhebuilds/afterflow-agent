/// <reference types="node" />

import { expect, test, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

async function createService(page: Page, content: string, product = '') {
  await page.goto('/support/start')
  if (product) await page.getByLabel('产品', { exact: true }).selectOption(product)
  await page.getByLabel('设备遇到了什么情况？').fill(content)
  await page.getByRole('button', { name: '开始处理', exact: true }).click()
  await expect(page).toHaveURL(/\/support\/services\/[\w-]+$/)
  await expect(page.locator('h1')).toHaveText(content)
  return page.url().split('/').at(-1)!
}
async function login(page: Page, email: string, password: string) {
  await page.goto('/login')
  await page.getByLabel('邮箱', { exact: true }).fill(email)
  await page.getByLabel('密码', { exact: true }).fill(password)
  await page.getByRole('button', { name: '登录', exact: true }).last().click()
}
async function mockBrowserSpeech(page: Page) {
  await page.addInitScript(() => {
    class MockUtterance {
      text: string
      lang = ''
      rate = 1
      onstart: (() => void) | null = null
      onpause: (() => void) | null = null
      onresume: (() => void) | null = null
      onend: (() => void) | null = null
      onerror: (() => void) | null = null
      constructor(text: string) { this.text = text }
    }
    let current: MockUtterance | undefined
    const synthesis = {
      speaking: false,
      paused: false,
      speak(value: MockUtterance) {
        current = value
        this.speaking = true
        this.paused = false
        setTimeout(() => value.onstart?.(), 0)
      },
      pause() {
        if (!current) return
        this.paused = true
        current.onpause?.()
      },
      resume() {
        if (!current) return
        this.paused = false
        current.onresume?.()
      },
      cancel() {
        current = undefined
        this.speaking = false
        this.paused = false
      },
      getVoices: () => [],
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => true,
      pending: false,
      onvoiceschanged: null,
    }
    Object.defineProperty(window, 'SpeechSynthesisUtterance', {
      configurable: true,
      value: MockUtterance,
    })
    Object.defineProperty(window, 'speechSynthesis', {
      configurable: true,
      value: synthesis,
    })
  })
}

test('real guest services persist across reload, stay isolated, and attach real files', async ({ page, browser }) => {
  await mockBrowserSpeech(page)
  const ref = await createService(
    page,
    '验收：S1 Pro 清洁后无法重新连接',
    'eufy S1 Pro Robot Vacuum · T2080',
  )
  await expect(page.getByText('eufy S1 Pro 扫地机器人 · T2080 / 服务记录')).toBeVisible()
  await expect(page.getByText(/AI 回复暂不可用/)).toBeVisible()
  const unavailableReply = page.locator('.message.system').filter({ hasText: 'AI 回复暂不可用' })
  await unavailableReply.getByRole('button', { name: '朗读这条回复' }).click()
  await expect(page.locator('.speech-player')).toContainText('本机朗读')
  await expect(page.locator('.service-digital-human')).toHaveAttribute('data-avatar-state', 'speaking')
  await expect(page.getByText('当前未启用云端 TTS，正在使用本机朗读')).toBeVisible()
  await page.getByRole('button', { name: '暂停朗读' }).click()
  await expect(page.locator('.speech-player')).toContainText('朗读已暂停')
  await expect(page.locator('.service-digital-human')).toHaveClass(/is-paused/)
  await page.getByRole('button', { name: '继续朗读' }).click()
  await expect(page.locator('.speech-player')).toContainText('正在朗读回复')
  await page.getByRole('button', { name: '停止朗读' }).click()
  await expect(page.locator('.speech-player')).toHaveCount(0)
  await page.getByLabel('补充问题或反馈结果').fill('已试过重新绑定，问题依旧')
  await expect(page.locator('.service-digital-human')).toHaveAttribute('data-avatar-state', 'listening')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.locator('.messages')).toContainText('已试过重新绑定，问题依旧')
  await page.reload()
  await expect(page.locator('.messages')).toContainText('已试过重新绑定，问题依旧')
  await page.locator('input[type=file]').setInputFiles({
    name: 'fault.mp4', mimeType: 'video/mp4',
    buffer: Buffer.from('\u0000\u0000\u0000\u0018ftypisom\u0000\u0000\u0002\u0000isomiso2\u0000\u0000\u0000\bmdat', 'binary'),
  })
  await page.getByRole('button', { name: /材料 1/ }).click()
  await expect(page.getByRole('link', { name: /fault.mp4/ })).toBeVisible()
  const download = await page.getByRole('link', { name: /fault.mp4/ }).getAttribute('href')
  expect((await page.request.get(download!)).status()).toBe(200)
  await createService(page, '验收：另一项独立的问题')
  await page.goto('/support/services')
  await expect(page.locator('.service-row')).toHaveCount(2)
  const outsider = await browser.newContext()
  const hidden = await outsider.newPage()
  await hidden.goto(`/support/services/${ref}`)
  await expect(hidden.getByText('服务不存在或当前账号无权访问')).toBeVisible()
  expect((await hidden.request.get(download!)).status()).toBe(404)
  await outsider.close()
})

test('real worker takeover, reply via SSE, buyer confirmation, closure and rating', async ({ page, browser }) => {
  const ref = await createService(page, '验收：需要工作人员指导清洁')
  await expect(page.locator('.next-action')).toContainText('等待工作人员接手')
  const context = await browser.newContext()
  const staff = await context.newPage()
  await login(staff, 'worker@e2e.test', 'e2e-only-password')
  await expect(staff).toHaveURL(/\/agent$/)
  await staff.goto(`/agent?service=${ref}`)
  await expect(staff.locator('.queue-item').filter({ hasText: ref })).toBeVisible()
  const archiveHref = await staff.getByRole('link', { name: '查看运行归档' }).getAttribute('href')
  const archive = await context.newPage()
  await archive.goto(archiveHref!)
  await expect(archive.getByText('RECORDED REPLAY')).toBeVisible()
  await expect(archive.getByText('审计链校验通过')).toBeVisible()
  await archive.close()
  await staff.getByRole('button', { name: '接管服务', exact: true }).click()
  await expect(staff.getByLabel('回复买家', { exact: true })).toBeEnabled()
  await staff.getByLabel('已确认事实').fill('买家报告清洁异常，尚未确认故障原因')
  await staff.getByRole('button', { name: '保存处理摘要' }).click()
  await staff.getByLabel('回复买家', { exact: true }).fill('请先停止运行，确认滤网已完全干燥。')
  await staff.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.locator('.messages')).toContainText('请先停止运行，确认滤网已完全干燥。')
  expect(await page.locator('body').textContent()).not.toContain('买家报告清洁异常，尚未确认故障原因')
  await staff.getByText('提出处理方案', { exact: true }).click()
  await staff.getByLabel('方案名称').fill('确认滤网安装情况')
  await staff.getByLabel('具体步骤与条件').fill('请根据说明书检查滤网是否装好，操作完成后反馈现象。')
  await staff.getByRole('button', { name: '发送方案给买家' }).click()
  await expect(page.getByRole('button', { name: '确认此方案' })).toBeVisible()
  await page.getByRole('button', { name: '确认此方案' }).click()
  await expect(staff.getByLabel('排障结果说明')).toBeVisible()
  await staff.getByLabel('排障结果说明').fill('买家确认重新安装后运行恢复，排障完成')
  await staff.getByRole('button', { name: '记录完成' }).click()
  await expect(page.locator('.task-stack .task-card')).toContainText('排障完成')
  await staff.getByRole('button', { name: '交回队列', exact: true }).click()
  await expect(page.getByText('已进入人工服务流程')).toHaveCount(0)
  await page.getByRole('button', { name: '确认问题已解决' }).click()
  await expect(page.locator('.next-action')).toContainText('服务已结束')
  await page.getByRole('button', { name: '5 分' }).click()
  await expect(page.getByText('你的评价：5 / 5')).toBeVisible()
  await page.reload()
  await expect(page.getByText('你的评价：5 / 5')).toBeVisible()
  await context.close()
})

test('register and bind guest services; orders use a protected flow without claiming verification', async ({ page }) => {
  const ref = await createService(page, '验收：绑定访客服务到买家账号')
  await page.goto('/login')
  await page.getByRole('button', { name: '注册', exact: true }).click()
  await page.getByLabel('如何称呼你').fill('验收买家')
  await page.getByLabel('邮箱', { exact: true }).fill(`buyer-${Date.now()}@e2e.test`)
  await page.getByLabel('密码', { exact: true }).fill('e2e-buyer-password')
  await page.getByLabel(/我已阅读并同意/).check()
  await page.getByRole('button', { name: '创建账号', exact: true }).click()
  await expect(page.getByRole('button', { name: '绑定我的服务' })).toBeVisible()
  await page.getByRole('button', { name: '绑定我的服务' }).click()
  await page.goto(`/support/services/${ref}`)
  await expect(page.locator('h1')).toHaveText('验收：绑定访客服务到买家账号')
  await page.goto('/support/orders')
  await expect(page.getByRole('heading', { name: '在同一项服务中完成核验' })).toBeVisible()
  await expect(page.getByText('归属验证已通过')).toHaveCount(0)
  await page.goto('/agent')
  await expect(page).toHaveURL(/\/login\?redirect=/)
})

test('public routes, worker knowledge, mobile layout, accessibility and runtime errors', async ({ page }) => {
  test.setTimeout(90000)
  await mockBrowserSpeech(page)
  const errors: string[] = []
  page.on('pageerror', e => errors.push(e.message))
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 950 })
    for (const path of ['/', '/support/start', '/support/services', '/support/search', '/support/products', '/support/products/t2080', '/support/manuals', '/support/orders', '/support/contact', '/legal/privacy', '/legal/terms', '/login']) {
      await page.goto(path)
      await expect(page.locator('.site-header')).toBeVisible()
      await expect(page.locator('#content h1')).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      if (path === '/support/search') {
        await expect(page.locator('.help-results-layout')).toBeVisible()
        const searchPanel = await page.locator('.help-search-panel').boundingBox()
        const searchResults = await page.locator('.help-results-layout').boundingBox()
        expect(searchPanel!.y).toBeLessThan(searchResults!.y)
      }
    }
    await page.goto('/')
    const audit = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa']).analyze()
    expect(audit.violations.map(v => ({ id: v.id, targets: v.nodes.map(n => n.target) }))).toEqual([])
    await page.screenshot({ path: `test-results/home-${width}.png`, fullPage: true })
  }
  await page.setViewportSize({ width: 1440, height: 950 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '让每一次售后求助，都有清晰的下一步。' })).toBeVisible()
  await expect(page.locator('.issue-previews')).toHaveCount(0)
  await expect(page.locator('.issue-upload input[type=file]')).toHaveCount(1)
  const digitalHuman = page.locator('.digital-human-window:visible')
  const digitalHumanImage = digitalHuman.locator('.digital-human-media > img')
  await expect(digitalHumanImage).toBeVisible()
  expect(await digitalHumanImage.evaluate(image => (image as HTMLImageElement).naturalWidth)).toBeGreaterThan(0)
  await expect(digitalHuman).toHaveAttribute('data-avatar-state', 'idle')
  const idleVideo = digitalHuman.locator('video[data-state="idle"]')
  await expect.poll(() => idleVideo.evaluate(video => (video as HTMLVideoElement).readyState)).toBeGreaterThanOrEqual(2)
  expect(await idleVideo.evaluate(video => (video as HTMLVideoElement).videoWidth)).toBe(1280)
  await page.getByRole('button', { name: '播放小序欢迎语' }).click()
  await expect(digitalHuman.locator('header small')).toHaveText('同步欢迎语')
  await expect(digitalHuman).toHaveAttribute('data-avatar-state', 'welcome')
  await expect(digitalHuman).toHaveClass(/is-speaking/)
  const welcomeVideo = digitalHuman.locator('video[data-state="welcome"]')
  await expect.poll(() => welcomeVideo.evaluate(video => (video as HTMLVideoElement).duration)).toBeGreaterThan(5)
  await page.getByRole('button', { name: '暂停小序欢迎语' }).click()
  await expect(digitalHuman.locator('header small')).toHaveText('已暂停')
  await page.getByRole('button', { name: '继续小序欢迎语' }).click()
  await expect(digitalHuman.locator('header small')).toHaveText('同步欢迎语')
  await page.getByRole('button', { name: '停止小序欢迎语' }).click()
  await expect(digitalHuman.locator('header small')).toHaveText('待命')
  await expect(digitalHuman).toHaveAttribute('data-avatar-state', 'idle')
  await page.getByLabel('设备遇到了什么情况？').fill('保留这段未提交草稿')
  await expect(digitalHuman).toHaveAttribute('data-avatar-state', 'listening')
  await page.reload()
  await expect(page.getByLabel('设备遇到了什么情况？')).toHaveValue('保留这段未提交草稿')
  await page.goto('/support/search')
  await page.getByLabel('搜索产品资料').fill('S1 Pro 充不上电')
  await page.getByRole('button', { name: '搜索', exact: true }).click()
  await expect(page).toHaveURL(/\/support\/search\?q=/)
  await expect(page.getByLabel('搜索产品资料')).toHaveValue('S1 Pro 充不上电')
  await page.goto('/prototype')
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('heading', { name: '让每一次售后求助，都有清晰的下一步。' })).toBeVisible()
  const catalogProductId = 'a085g000000MKDGAA4'
  await page.goto(`/support/products/${catalogProductId}`)
  await expect(page).toHaveURL(`/support/products/${catalogProductId}`)
  await expect(page.getByRole('heading', { name: 'Outdoor Cam Pro (Solo OutdoorCam C24)' })).toBeVisible()
  await expect(page.getByText(/型号 T8441/)).toBeVisible()
  const productImage = page.locator('.product-record-media img')
  await expect(productImage).toBeVisible()
  const productImageUrl = await productImage.getAttribute('src')
  expect((await page.request.get(productImageUrl!)).status()).toBe(200)
  expect(await productImage.evaluate(image => (image as HTMLImageElement).naturalWidth)).toBeGreaterThan(0)
  await login(page, 'worker@e2e.test', 'e2e-only-password')
  await expect(page).toHaveURL(/\/agent$/)
  await page.goto('/operations?view=sops')
  await expect(page.getByRole('heading', { name: '排障流程管理' })).toBeVisible()
  await page.goto('/operations')
  await page.getByRole('button', { name: '新建', exact: true }).click()
  await page.getByLabel('标题', { exact: true }).fill('验收：保留官方出处的维护说明')
  await page.getByLabel('适用条件').fill('S1 Pro T2080 的说明书适用范围')
  await page.getByLabel('解答与处理步骤').fill('请对照官方说明书核实具体维护步骤，无法确认的情况请转交工作人员。')
  const option = await page.locator('select[multiple] option').first().getAttribute('value')
  await page.getByLabel('参考来源').selectOption(option!)
  await page.getByRole('button', { name: '保存草稿' }).click()
  await expect(page.locator('.knowledge-editor h2')).toHaveText('验收：保留官方出处的维护说明')
  await page.reload()
  await expect(page.locator('.knowledge-row')).toContainText('验收：保留官方出处的维护说明')
  await page.getByRole('button', { name: '服务分析', exact: true }).click()
  await expect(page.locator('.metric-grid')).toContainText('累计服务')
  await page.getByRole('button', { name: '近 7 天', exact: true }).click()
  await expect(page.getByRole('button', { name: '近 7 天', exact: true })).toHaveClass(/active/)
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出', exact: true }).click()
  expect((await download).suggestedFilename()).toContain('traceweave-metrics-7d.csv')
  expect(errors).toEqual([])
})

test('published SOP issues one step, persists feedback and closes resolved task', async ({ page, browser }) => {
  const context = await browser.newContext()
  const staff = await context.newPage()
  await login(staff, 'worker@e2e.test', 'e2e-only-password')
  await expect(staff).toHaveURL(/\/agent$/)
  await staff.goto('/operations')
  await staff.getByRole('button', { name: '排障流程', exact: true }).click()
  await staff.getByLabel('流程名称').fill('隔离验收滤网排障')
  await staff.getByLabel('适用故障关键词').fill('滤网')
  await staff.getByLabel('核验的官方来源').selectOption('e2e-official-fixture')
  await staff.getByLabel('操作说明').fill('等待滤网完全干燥后再安装。')
  await staff.getByLabel('预期观察').fill('滤网完全干燥')
  await staff.getByLabel('停止条件').fill('无法安全操作时停止')
  await staff.getByRole('button', { name: '提交审核草稿' }).click()
  const draft = staff.locator('article.knowledge-row').filter({ hasText: '隔离验收滤网排障' })
  await expect(draft).toContainText('草稿')

  const reviewerContext = await browser.newContext()
  const reviewer = await reviewerContext.newPage()
  await login(reviewer, 'reviewer@e2e.test', 'e2e-reviewer-password')
  await expect(reviewer).toHaveURL(/\/agent$/)
  await reviewer.goto('/operations')
  await reviewer.getByRole('button', { name: '排障流程', exact: true }).click()
  const reviewRow = reviewer.locator('article.knowledge-row').filter({ hasText: '隔离验收滤网排障' })
  await reviewRow.getByRole('button', { name: '审核发布', exact: true }).click()
  await expect(reviewRow).toContainText('已发布')

  await createService(page, 'T2080 滤网故障')
  await expect(page.getByRole('heading', { name: '当前排障步骤' })).toBeVisible()
  await page.getByRole('button', { name: '已恢复', exact: true }).click()
  await expect(page.locator('.task-stack')).toContainText('买家明确反馈排障后恢复')
  await expect(page.locator('.action-satisfaction')).toHaveCount(1)
  await expect(page.getByRole('button', { name: '确认登记信息' })).toHaveCount(0)
  await page.reload()
  await expect(page.locator('.task-stack')).toContainText('买家明确反馈排障后恢复')
  await page.getByRole('button', { name: '非常满意', exact: true }).click()
  await expect(page.locator('.next-action')).toContainText('服务已结束')
  await reviewerContext.close()
  await context.close()
})

test('authorized replenishment confirms materials and creates assisted human registration', async ({ page, browser }) => {
  const ref = await createService(page, 'T2080 包裹物流需要补发')
  await expect(page.getByRole('heading', { name: '补充当前所需信息' })).toBeVisible()
  await page.locator('input[type=file]').setInputFiles({
    name: 'purchase-proof.png', mimeType: 'image/png',
    buffer: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR4nGP8//8/AzbAhFV00EoAAFbUAw037MyjAAAAAElFTkSuQmCC', 'base64'),
  })
  await expect(page.getByRole('button', { name: /材料 1/ })).toBeVisible()
  const context = await browser.newContext()
  const staff = await context.newPage()
  await login(staff, 'worker@e2e.test', 'e2e-only-password')
  await expect(staff).toHaveURL(/\/agent$/)
  await staff.goto(`/agent?service=${ref}`)
  await staff.getByRole('button', { name: '接管服务', exact: true }).click()
  await staff.getByLabel('核验订单编号').fill('E2E-ORDER-ONLY')
  await staff.getByLabel('归属核验凭证').selectOption({ label: 'purchase-proof.png' })
  await staff.getByLabel('核验与办理说明').fill('已核对隔离夹具的订单与主体归属')
  await staff.getByRole('button', { name: '确认归属并签发查询授权' }).click()
  await expect(staff.locator('.staff-inspector')).toContainText('order_ref')
  await staff.getByRole('button', { name: '明确交还 AI 继续' }).click()
  await expect(page.getByRole('button', { name: '尚未收到', exact: true })).toBeVisible()
  await page.getByRole('button', { name: '尚未收到', exact: true }).click()
  await expect(page.locator('.next-action')).toContainText('脱敏摘要')
  await page.getByLabel('当前所需信息', { exact: true }).fill('上海市 ***')
  await page.getByRole('button', { name: '确认并继续', exact: true }).click()
  await expect(page.locator('.next-action')).toContainText('相关照片')
  await page.getByLabel('当前所需信息', { exact: true }).selectOption({ label: 'purchase-proof.png' })
  await page.getByRole('button', { name: '确认并继续', exact: true }).click()
  await expect(page.getByRole('button', { name: '确认登记信息' })).toBeVisible()
  await expect(page.locator('.proposal-review')).toContainText('E2E-ORDER-ONLY')
  await expect(page.locator('.proposal-review')).toContainText('上海市 ***')
  await expect(page.locator('.proposal-review')).toContainText('purchase-proof.png')
  await page.getByRole('button', { name: '确认登记信息' }).click()
  await expect(page.locator('.service-panel')).toContainText('LOCAL-CASE-')
  await expect(page.locator('.service-panel')).toContainText('已登记待办理')
  await expect(page.locator('.next-action')).toContainText('信息已登记')
  await staff.reload()
  await staff.getByRole('button', { name: '领取办理任务' }).click()
  await expect(page.locator('.service-panel')).toContainText('工作人员审核中')
  await staff.getByLabel('核验与办理说明').fill('请补充包裹信息的购买凭证')
  await staff.getByRole('button', { name: '要求补充材料' }).click()
  await expect(page.getByText('工作人员办理反馈：请补充包裹信息的购买凭证', { exact: true })).toBeVisible()
  await context.close()
})

test('greeting continues into a contextual problem and updates the service title', async ({ page }) => {
  await createService(page, '你好', 'eufy S1 Pro Robot Vacuum · T2080')
  await expect(page.locator('.messages')).toContainText('你好，我是小序', { timeout: 10000 })

  const issue = 'T2080 充不上电，指示灯一直闪红灯'
  await page.getByLabel('补充问题或反馈结果').fill(issue)
  await page.getByRole('button', { name: '发送', exact: true }).click()

  await expect(page.locator('.detail-title h1')).toHaveText(issue, { timeout: 10000 })
  await expect(page.locator('.message.buyer')).toHaveCount(2)
  await expect(page.locator('.message.buyer').last()).toContainText(issue)
})
