/// <reference types="node" />

import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

async function ensureBuyer(page: Page) {
  await page.goto('/support/start')
  await expect(page.locator('#new-question, .auth-form')).toBeVisible()
  if (await page.locator('#new-question').isVisible()) return
  await page.getByRole('button', { name: '注册', exact: true }).click()
  await page.getByLabel('如何称呼你').fill('验收买家')
  await page.getByLabel('邮箱', { exact: true }).fill(`buyer-${Date.now()}-${Math.random()}@e2e.test`)
  await page.getByLabel('密码', { exact: true }).fill('e2e-buyer-password')
  await page.getByLabel(/我已阅读并同意/).check()
  await page.getByRole('button', { name: '创建账号', exact: true }).click()
  await expect(page).toHaveURL(/\/support\/start$/)
  await expect(page.locator('#new-question')).toBeVisible()
}

async function createService(page: Page, content: string, productId = '') {
  await ensureBuyer(page)
  if (productId) await page.goto(`/support/start?product_id=${encodeURIComponent(productId)}`)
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
    const speechLog = window as Window & { __traceSpeechCount?: number }
    speechLog.__traceSpeechCount = 0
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
        speechLog.__traceSpeechCount = (speechLog.__traceSpeechCount ?? 0) + 1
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

async function mockVoiceInput(page: Page, autoSilence = false) {
  await page.addInitScript(({ autoSilence }: { autoSilence: boolean }) => {
    let analyserSession = 0
    class MockMediaRecorder {
      static isTypeSupported() { return true }
      state: 'inactive' | 'recording' | 'paused' = 'inactive'
      mimeType = 'audio/webm;codecs=opus'
      ondataavailable: ((event: BlobEvent) => void) | null = null
      onerror: ((event: Event) => void) | null = null
      onstop: (() => void) | null = null
      constructor(_stream: MediaStream, _options?: MediaRecorderOptions) {}
      start() {
        this.state = 'recording'
        setTimeout(() => this.ondataavailable?.({
          data: new Blob([new Uint8Array(640)], { type: this.mimeType }),
        } as BlobEvent), 0)
      }
      stop() {
        if (this.state === 'inactive') return
        this.state = 'inactive'
        this.ondataavailable?.({
          data: new Blob([new Uint8Array(640)], { type: this.mimeType }),
        } as BlobEvent)
        setTimeout(() => this.onstop?.(), 0)
      }
    }
    class MockAudioContext {
      createMediaStreamSource() { return { connect: () => undefined } }
      createAnalyser() {
        const session = analyserSession++
        let frames = 0
        return {
          fftSize: 128,
          smoothingTimeConstant: 0.6,
          frequencyBinCount: 64,
          getByteFrequencyData: (values: Uint8Array) => {
            frames++
            values.fill(!autoSilence || (session === 0 && frames <= 6) ? 20 : 0)
          },
          disconnect: () => undefined,
        }
      }
      close() { return Promise.resolve() }
    }
    Object.defineProperty(window, 'MediaRecorder', {
      configurable: true,
      value: MockMediaRecorder,
    })
    Object.defineProperty(window, 'AudioContext', {
      configurable: true,
      value: MockAudioContext,
    })
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: async () => ({
          getTracks: () => [{ stop: () => undefined }],
        }),
      },
    })
  }, { autoSilence })
  await page.route('**/api/v1/health', async route => {
    const response = await route.fetch()
    const body = await response.json()
    body.capabilities.asr = true
    body.capabilities.asr_mode = 'api'
    await route.fulfill({ response, json: body })
  })
}

async function mockCloudAudio(page: Page) {
  await page.addInitScript(() => {
    class MockAudio {
      src: string
      preload = ''
      ended = false
      onplaying: (() => void) | null = null
      onpause: (() => void) | null = null
      onended: (() => void) | null = null
      onerror: (() => void) | null = null
      private timer: number | undefined
      constructor(src = '') { this.src = src }
      play() {
        this.ended = false
        window.clearTimeout(this.timer)
        window.setTimeout(() => this.onplaying?.(), 10)
        this.timer = window.setTimeout(() => {
          this.ended = true
          this.onended?.()
        }, 450)
        return Promise.resolve()
      }
      pause() {
        window.clearTimeout(this.timer)
        if (!this.ended) this.onpause?.()
      }
      removeAttribute(name: string) { if (name === 'src') this.src = '' }
      load() {}
    }
    Object.defineProperty(window, 'Audio', {
      configurable: true,
      value: MockAudio,
    })
  })
  await page.route('**/api/v1/health', async route => {
    const response = await route.fetch()
    const body = await response.json()
    body.capabilities.ai = true
    body.capabilities.asr = true
    body.capabilities.asr_mode = 'api'
    body.capabilities.speech = true
    body.capabilities.speech_mode = 'api'
    await route.fulfill({ response, json: body })
  })
}

test('voice transcription stays editable and only sends after confirmation', async ({ page }) => {
  await ensureBuyer(page)
  await mockVoiceInput(page)
  const uploadedSizes: number[] = []
  let transcriptionCount = 0
  let createRequests = 0
  let messageRequests = 0
  const voiceContexts: unknown[] = []
  await page.route('**/api/v1/transcriptions', async route => {
    uploadedSizes.push(route.request().postDataBuffer()?.byteLength ?? 0)
    transcriptionCount++
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        draft_id: `draft-${transcriptionCount}`,
        text: transcriptionCount === 1 ? '首页语音草稿' : '服务详情语音草稿',
        status: 'ready',
        voice_acoustic: {
          schema_version: 'voice-acoustic.v1', quality: 'good',
          source: 'server_audio_aggregate', duration_ms: 1200,
          arousal_bps: 3200, decision_eligible: false,
        },
      }),
    })
  })
  page.on('request', request => {
    if (request.method() !== 'POST') return
    if (/\/api\/v1\/services$/.test(request.url())) {
      createRequests++
      voiceContexts.push(request.postDataJSON().voice_context)
    }
    if (/\/api\/v1\/services\/[^/]+\/messages$/.test(request.url())) {
      messageRequests++
      voiceContexts.push(request.postDataJSON().voice_context)
    }
  })

  await page.goto('/support/start')
  await page.getByRole('button', { name: '语音输入', exact: true }).click()
  await expect(page.locator('.digital-human-window:visible')).toHaveAttribute(
    'data-avatar-state',
    'listening',
  )
  await page.waitForTimeout(120)
  await page.getByRole('button', { name: /正在录音/ }).click()
  await expect(page.getByLabel('设备遇到了什么情况？')).toHaveValue('首页语音草稿')
  await expect(page.getByText('转写已填入输入框，请确认或修改后再开始处理。')).toBeVisible()
  expect(createRequests).toBe(0)
  expect(uploadedSizes[0]).toBeGreaterThan(1_000)

  await page.getByLabel('设备遇到了什么情况？').fill('首页语音草稿，已由用户确认')
  await page.getByRole('button', { name: '开始处理', exact: true }).click()
  await expect(page).toHaveURL(/\/support\/services\/[\w-]+$/)
  await expect(page.locator('.message.buyer').last()).toContainText('首页语音草稿，已由用户确认')
  expect(createRequests).toBe(1)
  expect(voiceContexts[0]).toMatchObject({
    schema_version: 'voice-acoustic.v1', decision_eligible: false,
  })

  await page.getByRole('button', { name: '语音输入', exact: true }).click()
  await page.waitForTimeout(120)
  await page.getByRole('button', { name: '停止录音', exact: true }).click()
  await expect(page.getByLabel('补充问题或反馈结果')).toHaveValue('服务详情语音草稿')
  await expect(page.getByText('转写已填入输入框，请确认或修改后发送')).toBeVisible()
  expect(messageRequests).toBe(0)
  expect(uploadedSizes[1]).toBeGreaterThan(1_000)

  await page.getByLabel('补充问题或反馈结果').fill('服务详情语音草稿，已由用户确认')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.locator('.message.buyer').last()).toContainText(
    '服务详情语音草稿，已由用户确认',
  )
  expect(messageRequests).toBeGreaterThanOrEqual(1)
  expect(voiceContexts.at(-1)).toMatchObject({
    schema_version: 'voice-acoustic.v1', decision_eligible: false,
  })
})

test.skip('continuous voice auto-sends and plays sentence-synchronized captions', async ({ page }) => {
  await mockVoiceInput(page, true)
  await mockCloudAudio(page)
  let messageRequests = 0
  const renderedSegments: number[] = []
  page.on('request', request => {
    if (
      request.method() === 'POST'
      && /\/api\/v1\/services\/[^/]+\/messages$/.test(request.url())
    ) messageRequests++
  })
  await page.route('**/api/v1/transcriptions', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        draft_id: 'continuous-voice-draft',
        text: '连续语音自动发送的问题',
        status: 'ready',
        voice_acoustic: {
          schema_version: 'voice-acoustic.v1', quality: 'limited',
          source: 'server_audio_aggregate', decision_eligible: false,
        },
      }),
    })
  })
  await page.route('**/api/v1/services/*/events', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'text/event-stream',
      body: ': isolated continuous-voice test\n\n',
    })
  })
  await page.route('**/api/v1/messages/*/speech-renders?segment=*', async route => {
    const segment = Number(new URL(route.request().url()).searchParams.get('segment') ?? 0)
    renderedSegments.push(segment)
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        media_id: String(segment).padStart(64, 'a'),
        url: `/mock-audio/${segment}.wav`,
        status: 'ready',
        source: 'api_tts',
        format: 'wav',
        cached: false,
        text: segment === 0
          ? 'AI 回复暂不可用。'
          : '你的问题已保存，可查看检索到的官方资料，或请求工作人员协助。',
        segment_index: segment,
        segment_count: 2,
      }),
    })
  })

  await createService(page, '验收：连续语音数字人')
  await page.getByLabel('连续语音').check()
  await expect(page.locator('.service-digital-human')).toHaveAttribute(
    'data-avatar-state',
    'listening',
  )
  await expect(page.locator('.message.buyer').last()).toContainText(
    '连续语音自动发送的问题',
    { timeout: 5000 },
  )
  expect(messageRequests).toBeGreaterThanOrEqual(1)

  const highlightedText = page.locator('.speech-synced-text > span.active')
  await expect(page.locator('.service-digital-human .digital-human-caption')).toHaveCount(0)
  await expect(highlightedText).toHaveText('AI 回复暂不可用。')
  await expect(highlightedText).toContainText('你的问题已保存', { timeout: 3000 })
  await expect.poll(() => renderedSegments).toEqual([0, 1])
  await expect(page.locator('.service-digital-human')).toHaveAttribute(
    'data-avatar-state',
    'listening',
    { timeout: 3000 },
  )
})

test('real buyer services persist across reload, stay isolated, and attach real files', async ({ page, browser }) => {
  await mockBrowserSpeech(page)
  await page.addInitScript(() => localStorage.setItem('traceweave:auto-speech', 'false'))
  const ref = await createService(
    page,
    '验收：S1 Pro 清洁后无法重新连接',
    'a085g00000GjKGLAA3',
  )
  await expect(page.getByText('eufy S1 Pro · T2080 / 服务记录')).toBeVisible()
  await expect(page.getByText(/AI 回复暂不可用/)).toBeVisible()
  const soundToggle = page.getByRole('button', { name: '开启新回复朗读' })
  await expect(soundToggle).toHaveAttribute('aria-pressed', 'false')
  await soundToggle.click()
  await expect(page.getByRole('button', { name: '关闭新回复朗读' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: '关闭新回复朗读' }).click()
  await expect(page.getByLabel('自动朗读新回复')).toHaveCount(0)
  await expect(page.getByLabel('连续语音')).toHaveCount(0)
  await expect(page.locator('.speech-player')).toHaveCount(0)
  await page.getByLabel('补充问题或反馈结果').fill('已试过重新绑定，问题依旧')
  await expect(page.locator('.service-digital-human')).toHaveAttribute('data-avatar-state', 'listening')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.locator('.messages')).toContainText('已试过重新绑定，问题依旧')
  await page.reload()
  await expect(page.locator('.messages')).toContainText('已试过重新绑定，问题依旧')
  await page.locator('input[type=file]').setInputFiles({
    name: 'fault.mp4', mimeType: 'video/mp4',
    buffer: readFileSync(new URL('../../public/digital-human/xiaoxu-idle.mp4', import.meta.url)),
  })
  await page.getByRole('tab', { name: /文件 1/ }).click()
  await expect(page.getByRole('link', { name: /fault.mp4/ })).toBeVisible()
  const download = await page.getByRole('link', { name: /fault.mp4/ }).getAttribute('href')
  expect((await page.request.get(download!)).status()).toBe(200)
  await createService(page, '验收：另一项独立的问题')
  await page.goto('/support/services')
  await expect(page.locator('.service-row')).toHaveCount(2)
  await expect(page.locator('.service-tools > .service-sort')).toHaveCount(1)
  expect(await page.locator('.service-tools > .service-sort').evaluate(
    element => element === element.parentElement?.firstElementChild,
  )).toBe(true)
  await expect(page.getByRole('navigation', { name: '服务列表分页' })).toContainText('第 1–2 条，共 2 条')
  await expect(page.getByRole('button', { name: '第 1 页' })).toHaveAttribute('aria-current', 'page')
  const outsider = await browser.newContext()
  const hidden = await outsider.newPage()
  await hidden.goto(`/support/services/${ref}`)
  await expect(hidden).toHaveURL(/\/login\?redirect=/)
  expect((await hidden.request.get(download!)).status()).toBe(401)
  await outsider.close()
})

test('service home shows at most three active-first service records and an empty state', async ({ page }) => {
  await ensureBuyer(page)
  let services = [
    {
      service_ref: 'closed-new', title: '最近结束的工单', product: 'T2080',
      status: 'closed', next_action: '记录可随时查看', latest_reply: '问题已经处理完成。',
      version: 4, created_at: '2026-10-15T08:00:00Z', updated_at: '2026-10-17T08:00:00Z',
      handoff: false, handoff_status: 'none',
    },
    {
      service_ref: 'active-old', title: '较早进行中的工单', product: 'T2080',
      status: 'in_progress', next_action: '等待处理', latest_reply: '请检查设备电源连接。',
      version: 2, created_at: '2026-10-14T08:00:00Z', updated_at: '2026-10-16T08:00:00Z',
      handoff: false, handoff_status: 'none',
    },
    {
      service_ref: 'closed-old', title: '较早结束的工单', product: 'T2080',
      status: 'closed', next_action: '记录可随时查看', latest_reply: '服务已结束。',
      version: 3, created_at: '2026-10-13T08:00:00Z', updated_at: '2026-10-15T08:00:00Z',
      handoff: false, handoff_status: 'none',
    },
    {
      service_ref: 'active-new', title: '需要继续处理的工单', product: 'T2080',
      status: 'waiting_user', next_action: '请补充信息', latest_reply: '请告诉我指示灯的颜色。',
      version: 5, created_at: '2026-10-16T08:00:00Z', updated_at: '2026-10-17T07:00:00Z',
      handoff: false, handoff_status: 'none',
    },
  ]
  await page.route('**/api/v1/services', async route => {
    if (route.request().method() === 'GET') {
      await route.fulfill({ status: 200, contentType: 'application/json', json: services })
      return
    }
    await route.continue()
  })

  await page.goto('/')
  await expect(page.locator('.home-priority-service')).toHaveCount(0)
  const records = page.locator('.home-service-record')
  await expect(records).toHaveCount(3)
  await expect(records.nth(0)).toContainText('需要继续处理的工单')
  await expect(records.nth(1)).toContainText('较早进行中的工单')
  await expect(records.nth(2)).toContainText('最近结束的工单')
  await expect(records.nth(0)).toContainText('请告诉我指示灯的颜色。')
  await expect(records.nth(0)).toHaveAttribute('href', '/support/services/active-new')
  await expect(page.getByRole('link', { name: /查看更多/ })).toHaveAttribute(
    'href',
    '/support/services',
  )

  services = []
  await page.reload()
  await expect(page.locator('.home-service-record')).toHaveCount(0)
  await expect(page.getByText('当前暂无服务记录')).toBeVisible()
})

test('ambiguous product candidates render as catalog cards and continue after selection', async ({ page }) => {
  await createService(page, 'S1 Pro 坏了，查保修，我想退款')

  await expect(page.getByRole('heading', { name: '请选择与你设备一致的产品' }))
    .toBeVisible({ timeout: 20_000 })
  const choices = page.locator('.product-choice-card')
  await expect.poll(() => choices.count()).toBeGreaterThanOrEqual(2)
  const s1Pro = choices.filter({ hasText: 'T2080' })
  await expect(s1Pro).toContainText('eufy S1 Pro')
  await expect(s1Pro).toContainText('确认这是我的设备')
  await expect(s1Pro.locator('img')).toBeVisible()

  await s1Pro.click()
  await expect(page.getByText('eufy S1 Pro · T2080 / 服务记录')).toBeVisible()
  await expect(page.getByRole('heading', { name: '请选择与你设备一致的产品' })).toHaveCount(0)
})

test('new service navigates before uploading and starting first-turn image analysis', async ({ page }) => {
  const viewportWidth = Number(process.env.E2E_VIEWPORT_WIDTH ?? 0)
  if (viewportWidth) {
    await page.setViewportSize({
      width: viewportWidth,
      height: Number(process.env.E2E_VIEWPORT_HEIGHT ?? 844),
    })
  }
  await ensureBuyer(page)
  const requests: { kind: string; pagePath: string }[] = []
  const serviceRequestOrder: string[] = []
  const browserErrors: string[] = []
  const failedRequests: string[] = []
  let createPayload: { defer_analysis?: boolean } = {}
  let startPayload: { attachment_refs?: string[]; message_id?: string } = {}
  let delayedFirstRead = false
  let delayedWorkspaceModule = false
  page.on('pageerror', error => browserErrors.push(error.message))
  page.on('requestfailed', request => {
    const failure = request.failure()?.errorText ?? 'failed'
    // Route changes and digital-human state changes intentionally replace the
    // active video source, which Chromium reports as an aborted media request.
    if (request.resourceType() === 'media' && failure === 'net::ERR_ABORTED') return
    failedRequests.push(`${request.method()} ${request.url()}: ${failure}`)
  })
  await page.route(/\/src\/live\/ServicePage\.vue(?:\?.*)?$/, async route => {
    delayedWorkspaceModule = true
    await new Promise(resolve => setTimeout(resolve, 900))
    await route.continue()
  })
  await page.route(/\/api\/v1\/services\/[^/]+$/, async route => {
    if (route.request().method() === 'GET' && !delayedFirstRead) {
      delayedFirstRead = true
      await new Promise(resolve => setTimeout(resolve, 900))
    }
    await route.continue()
  })
  await page.route(/\/api\/v1\/services\/[^/]+\/attachments$/, async route => {
    await new Promise(resolve => setTimeout(resolve, 700))
    await route.continue()
  })
  page.on('request', request => {
    const path = new URL(request.url()).pathname
    if (/\/support\/services\/[\w-]+$/.test(new URL(page.url()).pathname) && path.endsWith('.mp4')) {
      serviceRequestOrder.push('video')
    }
    if (request.method() !== 'POST') return
    if (/\/api\/v1\/services$/.test(path)) {
      requests.push({ kind: 'create', pagePath: new URL(page.url()).pathname })
      createPayload = request.postDataJSON()
    }
    else if (/\/products\/identify$/.test(path)) requests.push({ kind: 'identify', pagePath: new URL(page.url()).pathname })
    else if (/\/attachments$/.test(path)) {
      requests.push({ kind: 'upload', pagePath: new URL(page.url()).pathname })
      serviceRequestOrder.push('upload')
    }
    else if (/\/start-analysis$/.test(path)) {
      requests.push({ kind: 'start', pagePath: new URL(page.url()).pathname })
      startPayload = request.postDataJSON()
    }
  })
  await ensureBuyer(page)
  await page.getByLabel('设备遇到了什么情况？').fill('T6010 图中产品外壳破损，请帮我核实')
  await page.locator('.issue-upload input[type=file]').setInputFiles({
    name: 'damage.png',
    mimeType: 'image/png',
    buffer: Buffer.from(
      'iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR4nGP8//8/AzbAhFV00EoAAFbUAw037MyjAAAAAElFTkSuQmCC',
      'base64',
    ),
  })
  const start = page.getByRole('button', { name: '开始处理', exact: true })
  await expect(start).toBeEnabled({ timeout: 20_000 })
  expect(requests).toEqual([])
  await start.click()
  await expect(page.getByRole('button', { name: '正在打开服务…', exact: true })).toBeVisible()
  await expect(page.locator('.issue-previews')).toContainText('damage.png')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true)
  await expect(page).toHaveURL(/\/support\/services\/[\w-]+$/, { timeout: 25_000 })
  await expect(page.getByRole('heading', { name: '正在打开服务记录' })).toBeVisible()
  await expect(page.locator('.service-loading-files')).toContainText('damage.png')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true)
  await expect(page.locator('.first-turn-transfer')).toContainText('正在上传 damage.png')
  await expect(page.locator('.next-action')).toHaveCount(0)
  await expect(page.locator('form.composer')).toHaveCount(0)
  await expect(page.locator('.toast')).toHaveCount(0)
  await expect(page.getByText('更正已提供的信息')).toHaveCount(0)
  const transferBox = await page.locator('.first-turn-transfer').boundingBox()
  const buyerMessageBox = await page.locator('.message.buyer').boundingBox()
  expect(transferBox).not.toBeNull()
  expect(buyerMessageBox).not.toBeNull()
  expect(transferBox!.y).toBeGreaterThanOrEqual(buyerMessageBox!.y + buyerMessageBox!.height)
  await expect(page.locator('.message.buyer .message-attachments')).toContainText('damage.png')
  await expect(page.getByRole('heading', { name: 'T6010 图中产品外壳破损，请帮我核实' })).toBeVisible()
  await expect(page.locator('.next-action')).toBeVisible()
  await expect(page.locator('form.composer')).toBeVisible()
  expect(requests.map(item => item.kind)).toEqual(['create', 'upload', 'start'])
  expect(createPayload.defer_analysis).toBe(true)
  expect(requests[0].pagePath).toBe('/support/start')
  expect(requests.slice(1).every(item => /\/support\/services\/[\w-]+$/.test(item.pagePath))).toBe(true)
  expect(startPayload.message_id).toBeTruthy()
  expect(startPayload.attachment_refs).toHaveLength(1)
  const uploadIndex = serviceRequestOrder.indexOf('upload')
  const videoIndex = serviceRequestOrder.indexOf('video')
  expect(uploadIndex).toBeGreaterThanOrEqual(0)
  expect(videoIndex === -1 || uploadIndex < videoIndex).toBe(true)
  expect(delayedWorkspaceModule).toBe(true)
  expect(browserErrors).toEqual([])
  expect(failedRequests).toEqual([])
})

test('image-only service keeps the selected file readable after navigation', async ({ page }) => {
  await ensureBuyer(page)
  await page.locator('.issue-upload input[type=file]').setInputFiles({
    name: 'image-only.webp',
    mimeType: 'image/webp',
    buffer: Buffer.from(
      'iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR4nGP8//8/AzbAhFV00EoAAFbUAw037MyjAAAAAElFTkSuQmCC',
      'base64',
    ),
  })
  await page.getByRole('button', { name: '开始处理', exact: true }).click()
  await expect(page).toHaveURL(/\/support\/services\/[\w-]+$/)
  await expect(page.locator('.message.buyer')).toContainText('我上传了图片，请帮我分析设备的问题。')
  await expect(page.locator('.message.buyer .message-attachments')).toContainText('image-only.webp')
  await expect(page.getByText('材料已上传，分析已启动')).toBeVisible()
})

test('text-only service starts analysis immediately without waiting for materials', async ({ page }) => {
  let createPayload: { defer_analysis?: boolean } = {}
  page.on('request', request => {
    if (request.method() === 'POST' && /\/api\/v1\/services$/.test(new URL(request.url()).pathname)) {
      createPayload = request.postDataJSON()
    }
  })
  await ensureBuyer(page)
  await page.getByLabel('设备遇到了什么情况？').fill('T2080 充不上电，指示灯持续闪烁')
  await page.getByRole('button', { name: '开始处理', exact: true }).click()
  await expect(page).toHaveURL(/\/support\/services\/[\w-]+$/)
  await expect(page.getByRole('heading', { name: '上传本轮材料后开始分析' })).toHaveCount(0)
  expect(createPayload.defer_analysis).toBe(false)
})

test('an interrupted deferred service can be started from its detail page', async ({ page }) => {
  await ensureBuyer(page)
  const identity = await (await page.request.get('/api/v1/auth/me')).json()
  const response = await page.request.post('/api/v1/services', {
    headers: {
      'X-CSRF-Token': identity.csrf,
      'Idempotency-Key': `e2e-deferred-${Date.now()}`,
    },
    data: { content: 'T2080 待恢复的首轮分析', product_id: null, defer_analysis: true },
  })
  expect(response.status()).toBe(201)
  const service = await response.json()
  await page.goto(`/support/services/${service.service_ref}`)
  await expect(page.getByRole('button', { name: '直接开始分析' })).toBeVisible()
  await page.getByRole('button', { name: '直接开始分析' }).click()
  await expect(page.getByRole('heading', { name: '上传本轮材料后开始分析' })).toHaveCount(0)
})

test('first-turn upload timeout stays retryable in the service workspace', async ({ page }) => {
  let uploadAttempts = 0
  await page.route(/\/api\/v1\/services\/[^/]+\/attachments$/, async route => {
    uploadAttempts++
    if (uploadAttempts === 1) {
      await route.fulfill({ status: 408, contentType: 'text/html', body: '<h1>408 Request Time-out</h1>' })
      return
    }
    await route.continue()
  })
  await ensureBuyer(page)
  await page.getByLabel('设备遇到了什么情况？').fill('T6010 图片显示设备外壳损坏')
  await page.locator('.issue-upload input[type=file]').setInputFiles({
    name: 'timeout.webp',
    mimeType: 'image/webp',
    buffer: Buffer.from(
      'iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR4nGP8//8/AzbAhFV00EoAAFbUAw037MyjAAAAAElFTkSuQmCC',
      'base64',
    ),
  })
  await page.getByRole('button', { name: '开始处理', exact: true }).click()
  await expect(page).toHaveURL(/\/support\/services\/[\w-]+$/)
  await expect(page.getByRole('alert')).toContainText('图片上传超时，请检查网络后重试。服务记录已保留。')
  await page.getByRole('button', { name: '重试上传并开始分析' }).click()
  await expect(page.locator('.message.buyer .message-attachments')).toContainText('timeout.webp')
  await expect(page.getByText('材料已上传，分析已启动')).toBeVisible()
  expect(uploadAttempts).toBe(2)
})

test('real worker takeover, reply via SSE, buyer confirmation, closure and rating', async ({ page, browser }) => {
  const ref = await createService(page, '验收：需要工作人员指导清洁')
  await expect(page.getByText('已平滑交接给工作人员')).toBeVisible()
  const buyerIdentity = await (await page.request.get('/api/v1/auth/me')).json()
  const proof = await page.request.post(`/api/v1/services/${ref}/attachments`, {
    headers: {
      'X-CSRF-Token': buyerIdentity.csrf,
      'Idempotency-Key': `e2e-resolution-proof-${Date.now()}`,
    },
    multipart: {
      file: {
        name: 'resolution-proof.png',
        mimeType: 'image/png',
        buffer: Buffer.from(
          'iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR4nGP8//8/AzbAhFV00EoAAFbUAw037MyjAAAAAElFTkSuQmCC',
          'base64',
        ),
      },
    },
  })
  expect(proof.status()).toBe(200)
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
  await staff.getByLabel('仅工作人员可见').fill('请先停止运行，确认滤网已完全干燥。')
  await staff.getByRole('button', { name: '保存内部草稿' }).click()
  expect(await page.locator('body').textContent()).not.toContain('请先停止运行，确认滤网已完全干燥。')
  await staff.getByRole('button', { name: '确认并发送已保存草稿' }).click()
  await expect(page.locator('.messages')).toContainText('请先停止运行，确认滤网已完全干燥。')
  expect(await page.locator('body').textContent()).not.toContain('买家报告清洁异常，尚未确认故障原因')
  await staff.getByText('提出处理方案', { exact: true }).click()
  await staff.getByLabel('方案名称').fill('确认滤网安装情况')
  await staff.getByLabel('具体步骤与条件').fill('请根据说明书检查滤网是否装好，操作完成后反馈现象。')
  await staff.getByRole('button', { name: '发送方案给买家' }).click()
  await expect(page.getByRole('button', { name: '确认此方案' })).toBeVisible()
  await page.getByRole('button', { name: '确认此方案' }).click()
  await expect(staff.getByLabel('办结摘要')).toBeVisible()
  await staff.getByLabel('办结摘要').fill('买家确认重新安装后运行恢复，排障完成')
  await staff.getByRole('checkbox', { name: 'resolution-proof.png', exact: true }).check()
  await staff.getByRole('button', { name: '提交结构化办结' }).click()
  await expect(page.locator('.buyer-context-panel .context-task')).toContainText('排障完成')
  await expect(page.locator('.handoff-summary')).toHaveCount(0)
  await page.getByRole('button', { name: '确认问题已解决' }).click()
  await expect(page.locator('.next-action')).toContainText('服务已结束')
  await page.getByRole('button', { name: '5 分' }).click()
  await expect(page.getByText('你的评价：5 / 5')).toBeVisible()
  await page.reload()
  await expect(page.getByText('你的评价：5 / 5')).toBeVisible()
  await context.close()
})

test('visitor must sign in before starting service; buyer orders stay protected', async ({ page }) => {
  await page.goto('/support/services')
  await expect(page).toHaveURL('/support/services')
  await expect(page.getByRole('heading', { name: '我的服务' })).toBeVisible()
  await page.getByRole('button', { name: '进行中', exact: true }).click()
  const loginDialog = page.getByRole('dialog', { name: '您暂时还没有登录系统' })
  await expect(loginDialog).toBeVisible()
  await loginDialog.getByRole('button', { name: '取消' }).click()
  await expect(loginDialog).toHaveCount(0)
  await expect(page).toHaveURL('/support/services')
  await page.getByRole('button', { name: '进行中', exact: true }).click()
  await loginDialog.getByRole('button', { name: '去登录' }).click()
  await expect(page).toHaveURL(/\/login\?redirect=(?:%2F|\/)support(?:%2F|\/)services$/)

  await page.goto('/')
  await page.getByLabel('设备遇到了什么情况？').fill('验收：访客不能直接建单')
  await expect(page.getByRole('button', { name: '登录后开始处理' })).toBeVisible()
  await page.getByRole('button', { name: '登录后开始处理' }).click()
  await expect(page).toHaveURL(/\/login\?redirect=(?:%2F|\/)support(?:%2F|\/)start$/)
  await ensureBuyer(page)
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
    for (const path of ['/', '/support', '/support/start', '/support/services', '/support/search', '/support/products', '/support/products/t2080', '/support/manuals', '/support/orders', '/support/contact', '/legal/privacy', '/legal/terms', '/login']) {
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
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('heading', { name: '让每一次售后求助，都有清晰的下一步。' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'eufy 产品支持中心' })).toHaveCount(0)
  await page.getByRole('link', { name: '产品支持', exact: true }).first().click()
  await expect(page).toHaveURL('/support')
  await expect(page.getByRole('heading', { name: 'eufy 产品支持中心' })).toBeVisible()
  await page.goto('/')
  await expect(page.locator('.issue-previews')).toHaveCount(0)
  await expect(page.locator('.issue-upload input[type=file]')).toHaveCount(1)
  const digitalHuman = page.locator('.digital-human-window:visible')
  const digitalHumanImage = digitalHuman.locator('.digital-human-media > img')
  await expect(digitalHumanImage).toBeVisible()
  expect(await digitalHumanImage.evaluate(image => (image as HTMLImageElement).naturalWidth)).toBeGreaterThan(0)
  await expect(digitalHuman).toHaveAttribute('data-avatar-state', 'idle')
  await expect(digitalHuman.locator('video')).toHaveCount(1)
  const idleVideo = digitalHuman.locator('video[data-state="idle"]')
  await expect.poll(() => idleVideo.evaluate(video => (video as HTMLVideoElement).readyState)).toBeGreaterThanOrEqual(2)
  expect(await idleVideo.evaluate(video => (video as HTMLVideoElement).videoWidth)).toBe(1280)
  await page.getByRole('button', { name: '播放小序欢迎语' }).click()
  await expect(digitalHuman.locator('header small')).toHaveText('同步欢迎语')
  await expect(digitalHuman).toHaveAttribute('data-avatar-state', 'welcome')
  await expect(digitalHuman.locator('video')).toHaveCount(1)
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
  const catalogProductId = 'a085g00000GjKGLAA3'
  await page.goto(`/support/products/${catalogProductId}`)
  await expect(page).toHaveURL(`/support/products/${catalogProductId}`)
  await expect(page.getByRole('heading', { name: 'eufy S1 Pro', exact: true })).toBeVisible()
  await expect(page.getByText(/型号 T2080/)).toBeVisible()
  const productImage = page.locator('.product-record-media img')
  await expect(productImage).toBeVisible()
  const productImageUrl = await productImage.getAttribute('src')
  expect((await page.request.get(productImageUrl!)).status()).toBe(200)
  expect(await productImage.evaluate(image => (image as HTMLImageElement).naturalWidth)).toBeGreaterThan(0)
  await expect(page.locator('.resource-document-card.video')).toHaveCount(8)
  await expect(page.getByRole('link', { name: /查看官方页面/ }).first()).toBeVisible()
  await expect(page.getByRole('link', { name: /播放官方视频/ }).first()).toBeVisible()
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
  await expect(page.locator('.service-main').getByText('更正已提供的信息')).toHaveCount(0)
  const correction = page.locator('.context-correction')
  await correction.getByText('更正已提供的信息').click()
  await expect(correction.getByLabel('需要更正的信息')).toBeVisible()
  await page.getByRole('button', { name: '已恢复', exact: true }).click()
  await expect(page.locator('.buyer-context-panel .context-task')).toContainText('买家明确反馈排障后恢复')
  await expect(page.locator('.action-satisfaction')).toHaveCount(1)
  await expect(page.getByRole('button', { name: '确认登记信息' })).toHaveCount(0)
  await page.reload()
  await expect(page.locator('.buyer-context-panel .context-task')).toContainText('买家明确反馈排障后恢复')
  await page.getByRole('button', { name: '非常满意', exact: true }).click()
  await expect(page.locator('.next-action')).toContainText('服务已结束')
  await reviewerContext.close()
  await context.close()
})

test('authorized replenishment reaches a verified competition sandbox completion', async ({ page, browser }) => {
  const ref = await createService(page, 'T2080 包裹物流需要补发')
  await expect(page.getByRole('heading', { name: '补充当前所需信息' })).toBeVisible({ timeout: 20_000 })
  await page.locator('input[type=file]').setInputFiles({
    name: 'purchase-proof.png', mimeType: 'image/png',
    buffer: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFUlEQVR4nGP8//8/AzbAhFV00EoAAFbUAw037MyjAAAAAElFTkSuQmCC', 'base64'),
  })
  await expect(page.getByRole('tab', { name: /文件 1/ })).toBeVisible()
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
  await expect(page.getByLabel('当前所需信息', { exact: true })).toBeVisible()
  await page.getByLabel('当前所需信息', { exact: true }).fill('上海市 ***')
  await page.getByRole('button', { name: '确认并继续', exact: true }).click()
  const proofMaterial = page.locator('select[id^="material-"]')
  await expect(proofMaterial).toBeVisible()
  await proofMaterial.selectOption({ label: 'purchase-proof.png' })
  await page.getByRole('button', { name: '确认并继续', exact: true }).click()
  await expect(page.getByRole('button', { name: '确认登记信息' })).toBeVisible()
  await expect(page.locator('.proposal-review')).toContainText('E2E-ORDER-ONLY')
  await expect(page.locator('.proposal-review')).toContainText('上海市 ***')
  await expect(page.locator('.proposal-review')).toContainText('purchase-proof.png')
  await page.getByRole('button', { name: '确认登记信息' }).click()
  await expect(page.locator('.service-panel')).toContainText('SANDBOX-CASE-')
  await expect(page.locator('.service-panel')).toContainText('赛事沙箱')
  await expect(page.locator('.next-action')).toContainText('赛事沙箱已受理')
  await staff.reload()
  await staff.getByRole('button', { name: '领取办理任务' }).click()
  await staff.getByRole('button', { name: '开始沙箱履约' }).click()
  await expect(page.locator('.next-action')).toContainText('正在履约')
  await staff.getByRole('button', { name: '确认沙箱完成' }).click()
  await expect(page.locator('.service-panel')).toContainText('已完成')
  await expect(page.locator('.next-action')).toContainText('沙箱已完成')
  await context.close()
})

test('official resource cards degrade safely when optional URLs and thumbnails are missing', async ({ page }) => {
  await page.route('**/api/v1/products/fallback-product', async route => {
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({
        product_id: 'fallback-product',
        product_name: 'Fallback Product',
        model_number: 'T2080',
        brand: 'eufy',
        first_category: 'Clean',
        second_category: 'Robot',
        category_path: ['Clean', 'Robot'],
        description: null,
        support_counts: { downloads: 1, articles: 0, videos: 1 },
        field_availability: {},
        source_product_url: 'https://service.eufy.com/product',
        detail_page_url: null,
        image_url: null,
        resources: [
          {
            id: 'manual-fallback',
            title: 'Fallback Manual',
            kind: 'manual',
            url: 'https://service.eufy.com/manual',
            source_url: 'https://service.eufy.com/manual',
            download_url: null,
            video_url: null,
            thumbnail_url: null,
            language: 'en_US',
            product_ids: ['fallback-product'],
            official: true,
            indexed: false,
            sha256: '',
            product_numbers: ['T2080'],
            visibility: 'public',
          },
          {
            id: 'video-fallback',
            title: 'Fallback Installation Video',
            kind: 'video',
            url: 'https://service.eufy.com/video',
            source_url: 'https://service.eufy.com/video',
            download_url: null,
            video_url: null,
            thumbnail_url: null,
            language: 'en_US',
            product_ids: ['fallback-product'],
            official: true,
            indexed: false,
            sha256: '',
            product_numbers: ['T2080'],
            visibility: 'public',
          },
        ],
      }),
    })
  })

  await page.goto('/support/products/fallback-product')
  const manual = page.locator('.resource-document-card', { hasText: 'Fallback Manual' })
  const video = page.locator('.resource-document-card', { hasText: 'Fallback Installation Video' })
  await expect(manual.getByRole('link', { name: '查看官方文档' })).toBeVisible()
  await expect(manual.getByRole('link', { name: '下载原文' })).toHaveCount(0)
  await expect(video.getByText('官方视频', { exact: true }).first()).toBeVisible()
  await expect(video.locator('img')).toHaveCount(0)
  await expect(video.getByRole('link', { name: '查看官方页面' })).toBeVisible()
  await expect(video.getByRole('link', { name: '播放官方视频' })).toHaveCount(0)
})

test('greeting continues into a contextual problem and updates the service title', async ({ page }) => {
  await mockBrowserSpeech(page)
  await createService(page, '你好', 'a085g00000GjKGLAA3')
  await expect(page.locator('.messages')).toContainText('你好，我是小序', { timeout: 10000 })
  await page.reload()
  await expect(page.locator('.messages')).toContainText('你好，我是小序', { timeout: 10000 })
  expect(await page.evaluate(() =>
    (window as Window & { __traceSpeechCount?: number }).__traceSpeechCount)).toBe(0)

  const issue = 'T2080 充不上电，指示灯一直闪红灯'
  await page.getByLabel('补充问题或反馈结果').fill(issue)
  await page.getByRole('button', { name: '发送', exact: true }).click()

  await expect(page.locator('.detail-title h1')).toHaveText(issue, { timeout: 10000 })
  await expect(page.locator('.message.buyer')).toHaveCount(2)
  await expect(page.locator('.message.buyer').last()).toContainText(issue)
  await expect(page.locator('.service-digital-human .digital-human-caption')).toHaveCount(0)
  expect(await page.evaluate(() =>
    (window as Window & { __traceSpeechCount?: number }).__traceSpeechCount)).toBe(0)
  await page.reload()
  await page.waitForTimeout(200)
  expect(await page.evaluate(() =>
    (window as Window & { __traceSpeechCount?: number }).__traceSpeechCount)).toBe(0)
  await page.getByLabel('自动朗读新回复').uncheck()
  await expect(page.locator('.speech-player')).toHaveCount(0)
})

test('conversation shows public processing stages before progressively revealing the final reply', async ({ page }) => {
  const ref = await createService(page, '你好', 'a085g00000GjKGLAA3')
  const response = await page.request.get(`/api/v1/services/${ref}`)
  const settled = await response.json()
  const buyerMessage = settled.messages.find((message: { role: string }) => message.role === 'buyer')
  const createdAt = new Date().toISOString()
  let snapshot = {
    ...settled,
    version: settled.version + 100,
    status: 'in_progress',
    next_action: '正在理解问题并核验下一步',
    handoff: false,
    messages: [buyerMessage],
    run: {
      run_id: 'run-controlled-stream',
      run_version: 1,
      run_attempt_id: null,
      run_status: 'running',
      public_stage: 'understanding',
    },
    events: [
      { id: 90_002, kind: 'public_stage_changed', detail: '正在理解问题', created_at: createdAt },
      { id: 90_001, kind: 'run_status_changed', detail: '开始处理', created_at: createdAt },
    ],
  }

  await page.addInitScript(() => {
    localStorage.setItem('traceweave:auto-speech', 'false')
    const nativeMatchMedia = window.matchMedia.bind(window)
    window.matchMedia = query => {
      const result = nativeMatchMedia(query)
      if (query !== '(prefers-reduced-motion: reduce)') return result
      return new Proxy(result, {
        get(target, property) {
          if (property === 'matches') return false
          const value = Reflect.get(target, property, target)
          return typeof value === 'function' ? value.bind(target) : value
        },
      })
    }
    type StreamListener = (event: MessageEvent<string>) => void
    let current: ControlledEventSource | undefined
    class ControlledEventSource {
      listeners = new Map<string, StreamListener[]>()
      constructor(_url: string | URL) { current = this }
      addEventListener(type: string, listener: EventListenerOrEventListenerObject) {
        const callback: StreamListener = typeof listener === 'function'
          ? listener as StreamListener
          : event => listener.handleEvent(event)
        this.listeners.set(type, [...(this.listeners.get(type) ?? []), callback])
      }
      emit(type: string, data: unknown) {
        const event = new MessageEvent(type, { data: JSON.stringify(data) })
        this.listeners.get(type)?.forEach(listener => listener(event))
      }
      close() {}
    }
    Object.defineProperty(window, 'EventSource', {
      configurable: true,
      value: ControlledEventSource,
    })
    ;(window as Window & { __traceEmitServiceEvent?: (data: unknown) => void })
      .__traceEmitServiceEvent = data => current?.emit('changed', data)
  })
  await page.route(`**/api/v1/services/${ref}`, async route => {
    if (route.request().method() !== 'GET') {
      await route.fallback()
      return
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(snapshot),
    })
  })
  await page.goto(`/support/services/${ref}`)

  const processing = page.locator('.assistant-processing')
  await expect(processing).toBeVisible()
  await expect(processing).toContainText('正在理解问题')
  await expect(page.locator('.recommendation-panel')).toHaveCount(0)
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(processing).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  await page.setViewportSize({ width: 1440, height: 1000 })

  snapshot = {
    ...snapshot,
    version: snapshot.version + 1,
    run: { ...snapshot.run, public_stage: 'searching_guidance' },
    events: [
      { id: 90_003, kind: 'public_stage_changed', detail: '正在查阅官方资料', created_at: new Date().toISOString() },
      ...snapshot.events,
    ],
  }
  await page.evaluate(event => {
    (window as Window & { __traceEmitServiceEvent?: (data: unknown) => void })
      .__traceEmitServiceEvent?.(event)
  }, {
    schema_version: '1.0',
    event_id: 90_003,
    session_ref: ref,
    event_type: 'public_stage_changed',
    audience: 'buyer',
    created_at: new Date().toISOString(),
    payload: {
      state_version: snapshot.version,
      description: '正在查阅官方资料',
      run_id: 'run-controlled-stream',
      run_version: 1,
      public_stage: 'searching_guidance',
    },
  })
  await expect(processing.locator('li.done')).toContainText('正在理解问题')
  await expect(processing.locator('li.active')).toContainText('正在查阅官方资料')

  const finalReply = '我已经核对了当前问题和官方资料。请先确认基站电源连接稳定，再观察设备指示灯是否恢复为常亮；完成后把结果告诉我，我会继续跟进。'
  snapshot = {
    ...snapshot,
    version: snapshot.version + 1,
    status: 'waiting_user',
    next_action: finalReply,
    messages: [
      buyerMessage,
      {
        id: 'message-controlled-stream',
        role: 'ai',
        content: finalReply,
        citations: [],
        attachment_refs: [],
        created_at: new Date().toISOString(),
      },
    ],
    run: {
      ...snapshot.run,
      run_status: 'completed',
      public_stage: 'waiting_user',
    },
  }
  await page.evaluate(event => {
    (window as Window & { __traceEmitServiceEvent?: (data: unknown) => void })
      .__traceEmitServiceEvent?.(event)
  }, {
    schema_version: '1.0',
    event_id: 90_004,
    session_ref: ref,
    event_type: 'run_status_changed',
    audience: 'buyer',
    created_at: new Date().toISOString(),
    payload: {
      state_version: snapshot.version,
      description: '本轮处理已结束',
      run_id: 'run-controlled-stream',
      run_version: 1,
      run_status: 'completed',
    },
  })

  const streamingReply = page.locator('.message.ai.streaming')
  await expect(streamingReply).toBeVisible()
  const partialReply = await streamingReply.locator('p').innerText()
  expect(partialReply.length).toBeLessThan(finalReply.length)
  await expect(page.locator('.message.ai').last()).toContainText(finalReply, { timeout: 4_000 })
  await expect(streamingReply).toHaveCount(0)
  await expect(processing).toHaveCount(0)
})

test('service conversation uses solo layout, one sound toggle and materials drawer', async ({ page }) => {
  await createService(page, '你好', 'a085g00000GjKGLAA3')

  await expect(page.locator('.detail-tab-current')).toHaveCount(1)
  await expect(page.locator('.detail-tabs')).toContainText('沟通记录')
  await expect(page.locator('.detail-tabs')).not.toContainText('处理进度')
  await expect(page.locator('.detail-tabs')).not.toContainText('材料')
  await expect(page.locator('.live-status')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '更多服务操作' })).toHaveCount(0)

  const processing = page.locator('.assistant-processing')
  if (await processing.isVisible()) {
    await processing.getByRole('button', { name: '停止本轮处理' }).click()
    await expect(processing).toHaveCount(0)
  }
  await expect(page.locator('.recommendation-panel')).toHaveCount(0)
  await expect(page.getByLabel('自动朗读新回复')).toHaveCount(0)
  await expect(page.getByLabel('连续语音')).toHaveCount(0)
  await expect(page.locator('.speech-player')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /新回复朗读/ })).toHaveCount(1)
  await expect(page.locator('.message.ai').first()).toHaveCSS('box-shadow', 'none')

  await page.getByRole('button', { name: /查看材料.*0 份/ }).click()
  const drawer = page.getByRole('complementary', { name: '工单材料' })
  await expect(drawer).toBeVisible()
  await expect(drawer).toContainText('暂无材料')
  await expect(page.locator('.buyer-context-panel')).toHaveCount(0)
  await drawer.getByRole('button', { name: '关闭材料侧栏' }).click()
  await expect(drawer).toHaveCount(0)
  await expect(page.locator('.buyer-context-panel')).not.toContainText('你好，我是小序')
  await expect(page.locator('.context-ticket-status')).toHaveCount(0)
  await expect(page.locator('.context-product-card')).toHaveCount(0)
  const progress = page.locator('.context-progress')
  await expect(progress.getByRole('heading', { name: '查看进度' })).toBeVisible()
  await expect(progress).toHaveCSS('height', '264px')
  await expect(progress.locator('.context-progress-scroll')).toHaveCSS('overflow-y', 'auto')
  await expect(progress.locator('li.done').first()).toBeVisible()
  await expect(progress.locator('li.active')).toHaveCount(1)
  await expect(progress.locator('li.pending')).toHaveCount(1)
})

test('service detail exposes grounded manuals and buyer-safe red lines', async ({ page }) => {
  await createService(page, 'T2080 怎么清洁滤网')
  await expect(page.locator('.messages')).toContainText('官方资料', { timeout: 10000 })
  const desktopStandards = page.locator('.buyer-context-panel .service-standards')
  await expect(desktopStandards.getByText('服务标准与红线')).toBeVisible()
  await desktopStandards.getByText('服务标准与红线').click()
  await expect(desktopStandards.getByText('排障必须有手册依据')).toBeVisible()
  await expect(page.locator('.citations summary')).toContainText('官方文档与视频')
  const filesTab = page.getByRole('tab', { name: /文件/ })
  await filesTab.click()
  await expect(filesTab).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('tabpanel', { name: /文件/ })).toContainText('官方资料')
  await filesTab.press('ArrowLeft')
  await expect(page.getByRole('tab', { name: '处理情况' })).toHaveAttribute('aria-selected', 'true')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.locator('.buyer-context-panel')).toBeVisible()
  await expect(page.locator('.service-digital-human')).toBeVisible()
})

test('confirmed S1 Pro service shows official Wi-Fi video without treating it as steps', async ({ page }) => {
  await createService(
    page,
    'S1 Pro 怎么连接 Wi-Fi？',
    'a085g00000GjKGLAA3',
  )
  const citations = page.locator('.citations').last()
  await citations.locator('summary').click()
  const video = citations.locator('.citation-card.video', {
    hasText: 'How to Connect eufy Robot Vacuum Omni S1 Pro to Wi-Fi',
  }).last()
  await expect(video).toBeVisible()
  await expect(video).toContainText('视频仅作操作演示')
  await expect(video.getByRole('link', { name: '查看官方页面' })).toBeVisible()
  await expect(video.getByRole('link', { name: '播放官方视频' })).toBeVisible()
})

test('confirmed S1 Pro service shows official Wi-Fi video without treating it as steps', async ({ page }) => {
  await createService(
    page,
    'S1 Pro 怎么连接 Wi-Fi？',
    'a085g00000GjKGLAA3',
  )
  const citations = page.locator('.citations').last()
  await citations.locator('summary').click()
  const video = citations.locator('.citation-card.video', {
    hasText: 'How to Connect eufy Robot Vacuum Omni S1 Pro to Wi-Fi',
  }).last()
  await expect(video).toBeVisible()
  await expect(video).toContainText('视频仅作操作演示')
  await expect(video.getByRole('link', { name: '查看官方页面' })).toBeVisible()
  await expect(video.getByRole('link', { name: '播放官方视频' })).toBeVisible()
})

test('recorded replay exposes verified snapshots without re-execution controls', async ({ page, browser }) => {
  const ref = await createService(page, 'T2080 怎么清洁滤网')
  await expect(page.locator('.messages')).toContainText('官方资料', { timeout: 10000 })
  await expect.poll(async () => {
    const response = await page.request.get(`/api/v1/services/${ref}`)
    return (await response.json()).run?.run_status
  }).toBe('completed')
  const context = await browser.newContext()
  const staff = await context.newPage()
  await login(staff, 'worker@e2e.test', 'e2e-only-password')
  await expect(staff).toHaveURL(/\/agent$/)
  await staff.goto(`/agent?service=${ref}`)
  const archiveHref = await staff.getByRole('link', { name: '查看运行归档' }).getAttribute('href')
  await staff.goto(archiveHref!)
  await expect(staff.getByText('RECORDED STATE')).toBeVisible()
  await expect(staff.getByText('哈希一致')).toBeVisible()
  await expect(staff.getByText('规范输入')).toBeVisible()
  await expect(staff.getByRole('button', { name: /重新执行/ })).toHaveCount(0)
  await staff.screenshot({ path: '/tmp/traceweave-run-archive-desktop.png', fullPage: true })
  await staff.setViewportSize({ width: 390, height: 844 })
  await staff.reload()
  await expect(staff.getByText('RECORDED STATE')).toBeVisible()
  expect(await staff.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await staff.screenshot({ path: '/tmp/traceweave-run-archive-mobile.png', fullPage: true })
  await context.close()
})
