<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowLeft, ArrowRight, ArrowUpRight, BookOpen, Check, Clock, Copy, Download, FileUp, Headphones, Languages, LoaderCircle, Mic, Package, Play, Quote, RefreshCw, Send, ShieldCheck, ThumbsDown, ThumbsUp, Video, Volume2, VolumeX, X } from '@lucide/vue'
import DigitalHuman from './DigitalHuman.vue'
import type { DigitalHumanState } from './digital-human'
import { prepareImage } from './image-upload'
import { useSpeech } from './speech'
import { api, apiUrl, ApiError, usePortal, type ApiRequestOptions, type PendingFirstTurn } from './store'
import { date, label, type ProductSummary, type ServiceDetail, type ServiceStandards } from './types'
import { useVoice } from './voice'
import type { EventEnvelope, RunView } from '../../../docs/contracts/generated/typescript/agent'
const props = defineProps<{ serviceRef: string; staff?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const portal = usePortal()
const speech = useSpeech()
const voice = useVoice()
const service = ref<ServiceDetail>()
const standards = ref<ServiceStandards>()
const draft = ref('')
const sideTab = ref<'progress' | 'files'>('progress')
const inspectorTab = ref<'progress' | 'proof' | 'files'>('progress')
const busy = ref(false)
const confirming = ref(false)
const error = ref('')
const useImages = ref(false)
const pendingAttachmentRefs = ref<string[]>([])
const uploadStatus = ref('')
const failedUpload = ref<File>()
const firstTurnFailed = ref(false)
const firstTurnTask = ref<PendingFirstTurn>()
const firstTurnTransferActive = ref(false)
const messageLimit = ref(30)
const messageQuery = ref('')
const autoSpeechKey = 'traceweave:auto-speech'
const autoSpeechEnabled = ref(localStorage.getItem(autoSpeechKey) === 'true')
const materialsOpen = ref(false)
type PublicStage = RunView['public_stage']
type ProcessingStage = { stage: PublicStage; label: string; createdAt: string }
const publicStageLabels: Record<PublicStage, string> = {
  accepted: '已接收问题',
  understanding: '正在理解问题',
  confirming_product: '正在确认产品',
  searching_guidance: '正在查阅官方资料',
  checking_order: '正在查询订单',
  checking_policy: '正在核验服务条件',
  preparing_next_step: '正在整理回复',
  waiting_user: '等待补充信息',
  waiting_human: '等待工作人员',
  finished: '本轮处理结束',
}
const processingPublicStages = new Set<PublicStage>([
  'accepted',
  'understanding',
  'confirming_product',
  'searching_guidance',
  'checking_order',
  'checking_policy',
  'preparing_next_step',
])
const processingRunId = ref('')
const processingStages = ref<ProcessingStage[]>([])
const streamingReplyMessageId = ref('')
const streamingReplyText = ref('')
const note = ref('')
const internalDraft = ref('')
const resolution = ref({
  code: 'resolved_guidance',
  summary: '',
  evidenceRefs: [] as string[],
})
const facts = ref('')
const tried = ref('')
const promises = ref('')
const composerFocused = ref(false)
const summaryDirty = ref(false)
const proposal = ref({ kind: 'troubleshoot', title: '', detail: '' })
const transferTo = ref('')
const members = ref<{ id: string; name: string }[]>([])
const materialValue = ref('')
const productChoices = ref<Record<string, ProductSummary | null>>({})
const failedProductImages = ref<string[]>([])
const failedCitationImages = ref<string[]>([])
const orderRef = ref('')
const proofId = ref('')
const reviewNote = ref('')
const purchase = ref({ product: '', country: '', seller_name: '', purchase_date: '',
  warranty_end_date: '', policy_source_id: '' })
const dealerCardId = ref('')
const dealerForm = ref({
  country: '',
  seller_name: '',
  purchase_date: '',
  proof_id: '',
  remember_region: false,
  remember_product: false,
})
const correctionField = ref('product')
const correctionValue = ref('')
const copiedMessageId = ref('')
const messageReactions = ref<Record<string, 'up' | 'down'>>({})
const otherMaterialOpen = ref(false)
const ended = computed(() => service.value?.status === 'closed')
const purchaseReview = computed(() => service.value?.staff?.purchase_review)
const pendingPurchaseReview = computed(() => purchaseReview.value?.status === 'pending')
const serviceProduct = ref<ProductSummary | null>(null)
const serviceProductRequests = new Map<string, Promise<ProductSummary | null>>()
// service.product 形如「eufy S1 Pro 扫地机器人 · T2080」，取最后一个 · 之后的 PN
function pnFromProductTitle(title: string) {
  const trimmed = title.trim()
  const idx = trimmed.lastIndexOf('·')
  return (idx >= 0 ? trimmed.slice(idx + 1) : trimmed).trim()
}
function requestServiceProduct(title: string) {
  const key = pnFromProductTitle(title).toUpperCase()
  if (!key) return Promise.resolve(null)
  const existing = serviceProductRequests.get(key)
  if (existing) return existing
  const request = api<ProductSummary>(`/products/${encodeURIComponent(key)}`)
    .then(product => {
      // 仅当返回产品与当前服务的 PN 一致时才更新，避免切换服务后旧请求覆盖
      const currentPn = pnFromProductTitle(service.value?.product ?? '').toUpperCase()
      if (product.model_number?.toUpperCase() === currentPn) serviceProduct.value = product
      return product
    })
    .catch(() => {
      serviceProductRequests.delete(key)
      return null
    })
  serviceProductRequests.set(key, request)
  return request
}
const serviceProductImage = computed(() =>
  serviceProduct.value?.image_url && !failedProductImages.value.includes(serviceProduct.value.product_id)
    ? serviceProduct.value.image_url : null)
const awaitingFirstAnalysis = computed(() =>
  !props.staff
  && !service.value?.run
  && service.value?.next_action === '上传本轮材料后开始分析')
const firstTurnProgressStage = computed(() =>
  uploadStatus.value.includes('启动分析') || uploadStatus.value.includes('分析已启动')
    ? 'analysis'
    : 'upload')
const loadingTitle = computed(() => firstTurnTask.value
  ? '正在打开服务记录'
  : '正在读取服务记录')
const loadingDescription = computed(() => firstTurnTask.value
  ? `问题已安全保存。服务记录读取完成后，将上传 ${firstTurnTask.value.files.length} 份材料并自动开始分析。`
  : '正在同步沟通记录、材料和最新处理进度，请稍候。')
const messageDraftKey = computed(() => `traceweave:service-draft:${props.serviceRef}`)
const visibleMessages = computed(() => {
  const messages = service.value?.messages ?? []
  const term = messageQuery.value.trim().toLocaleLowerCase()
  const filtered = term
    ? messages.filter(message =>
        message.content.toLocaleLowerCase().includes(term)
        || (props.staff && !!message.translation
          && (message.translation.original.toLocaleLowerCase().includes(term)
            || message.translation.translated.toLocaleLowerCase().includes(term))))
    : messages
  return filtered.slice(-messageLimit.value)
})
const hasEarlierMessages = computed(() =>
  visibleMessages.value.length < (service.value?.messages.length ?? 0) && !messageQuery.value.trim())
const terminalStates = new Set(['completed', 'rejected', 'cancelled'])
const canCloseService = computed(() => {
  if (!service.value || props.staff || ended.value || service.value.handoff) return false
  if (['pending', 'running'].includes(service.value.run?.run_status ?? '')) return false
  if (service.value.tasks.some(item => !terminalStates.has(item.status))) return false
  if (service.value.cases.some(item => !terminalStates.has(item.status))) return false
  return service.value.tasks.some(item => item.status === 'completed')
    || service.value.cases.some(item => item.status === 'completed')
    || service.value.action_card?.kind === 'satisfaction'
    || /确认.*问题.*解决|问题是否解决|可以结束/.test(service.value.next_action)
})
const latestAssistantMessageId = computed(() =>
  [...(service.value?.messages ?? [])].reverse()
    .find(message => message.role === 'ai')?.id ?? '')
const pendingAttachments = computed(() => {
  const refs = new Set(pendingAttachmentRefs.value)
  return service.value?.attachments.filter(item => refs.has(item.id)) ?? []
})
const pendingVisualAttachments = computed(() =>
  pendingAttachments.value.filter(item =>
    item.mime.startsWith('image/') || item.mime.startsWith('video/')))
const voiceBlocksComposer = computed(() => voice.isRecording || voice.isProcessing)
const suspendDigitalHumanMedia = computed(() =>
  busy.value && !!portal.pendingFirstTurn(props.serviceRef))
const assistantProcessing = computed(() =>
  !props.staff
  && !ended.value
  && !service.value?.handoff
  && ['pending', 'running'].includes(service.value?.run?.run_status ?? ''))
const processingStageItems = computed(() => processingStages.value.map((item, index, all) => ({
  ...item,
  state: index === all.length - 1 ? 'active' as const : 'done' as const,
})))
const progressTimeline = computed(() => {
  if (!service.value) return []
  const completed = [...service.value.events].reverse().map(event => ({
    id: String(event.id),
    detail: event.detail,
    createdAt: event.created_at,
    state: 'done' as const,
    stateLabel: '已完成',
  }))
  if (ended.value) {
    return completed.length
      ? completed
      : [{
          id: 'closed',
          detail: '服务已结束',
          createdAt: service.value.updated_at,
          state: 'done' as const,
          stateLabel: '已完成',
        }]
  }
  const activeDetail = service.value.handoff
    ? '工作人员正在继续处理'
    : service.value.run
      ? label(service.value.run.public_stage)
      : '正在整理下一步'
  return [
    ...completed,
    {
      id: 'active',
      detail: activeDetail,
      createdAt: service.value.updated_at,
      state: 'active' as const,
      stateLabel: '进行中',
    },
    {
      id: 'pending',
      detail: '等待后续处理节点',
      createdAt: '',
      state: 'pending' as const,
      stateLabel: '待处理',
    },
  ]
})
const voiceHint = computed(() => {
  const endpoint = Number.isInteger(voice.endpointSeconds)
    ? String(voice.endpointSeconds)
    : voice.endpointSeconds.toFixed(1)
  if (voice.status === 'recording') {
    return voice.silenceRemaining
      ? `检测到停顿，约 ${voice.silenceRemaining} 秒后自动结束`
      : `正在录音 ${voice.recordingSeconds}s；说完后静音 ${endpoint} 秒自动结束`
  }
  if (voice.status === 'silence_detected') return '录音已结束，正在准备转写'
  if (voice.status === 'transcribing') return '正在转写，完成后可在输入框修改'
  if (voice.status === 'reviewing') return '转写已填入输入框，请确认或修改后发送'
  if (voice.status === 'submitting') return '正在发送已确认的语音草稿'
  return voice.error
})
const digitalHumanState = computed<Exclude<DigitalHumanState, 'welcome'>>(() => {
  if (ended.value) return 'success'
  if (voice.isRecording) return 'listening'
  if (voice.isProcessing || busy.value
    || ['pending', 'running'].includes(service.value?.run?.run_status ?? '')) {
    return 'thinking'
  }
  if (composerFocused.value) return 'listening'
  if (service.value?.digital_human_state === 'comforting') return 'comforting'
  if (service.value?.handoff || service.value?.status === 'waiting_external') return 'comforting'
  return 'idle'
})
let stream: EventSource | undefined
let generation = 0
let refreshing = false
let needsRefresh = false
let messageBaselineReady = false
let pendingAutoSpeech: ServiceDetail['messages'][number] | undefined
let replyStreamTimer: ReturnType<typeof setInterval> | undefined
const knownMessageIds = new Set<string>()
const productChoiceRequests = new Map<string, Promise<ProductSummary | null>>()

function stageFromDetail(detail: string): PublicStage | undefined {
  return (Object.entries(publicStageLabels) as [PublicStage, string][])
    .find(([stage, stageLabel]) => detail === stage || detail === stageLabel)?.[0]
}

function appendProcessingStage(stage: PublicStage, createdAt: string) {
  if (!processingPublicStages.has(stage)) return
  const current = processingStages.value
  if (current.at(-1)?.stage === stage || current.some(item => item.stage === stage)) return
  processingStages.value = [
    ...current,
    { stage, label: publicStageLabels[stage], createdAt },
  ].slice(-6)
}

function syncProcessingStages(value: ServiceDetail) {
  const run = value.run
  if (
    !run
    || value.handoff
    || !['pending', 'running'].includes(run.run_status)
  ) {
    processingRunId.value = ''
    processingStages.value = []
    return
  }
  if (processingRunId.value !== run.run_id) {
    processingRunId.value = run.run_id
    processingStages.value = []
    const orderedEvents = [...value.events].reverse()
    let latestStartIndex = -1
    orderedEvents.forEach((event, index) => {
      if (event.kind === 'run_status_changed' && event.detail === '开始处理') {
        latestStartIndex = index
      }
    })
    if (latestStartIndex >= 0) {
      orderedEvents.slice(latestStartIndex + 1).forEach(event => {
        if (event.kind !== 'public_stage_changed') return
        const stage = stageFromDetail(event.detail)
        if (stage) appendProcessingStage(stage, event.created_at)
      })
    }
  }
  appendProcessingStage(run.public_stage, value.updated_at)
}

function applyStreamEvent(raw: string) {
  try {
    const envelope = JSON.parse(raw) as EventEnvelope
    const payload = envelope.payload
    const run = service.value?.run
    if (payload.run_id && run && payload.run_id !== run.run_id) return
    if (
      payload.run_version != null
      && run
      && payload.run_version < run.run_version
    ) return
    if (
      envelope.event_type === 'public_stage_changed'
      && payload.public_stage
      && processingPublicStages.has(payload.public_stage)
    ) {
      if (payload.run_id && processingRunId.value !== payload.run_id) {
        processingRunId.value = payload.run_id
        processingStages.value = []
      }
      appendProcessingStage(payload.public_stage, envelope.created_at)
    }
  } catch {
    // Invalid or newer event envelopes are ignored; the snapshot refresh remains authoritative.
  }
}

function stopReplyStream() {
  clearInterval(replyStreamTimer)
  replyStreamTimer = undefined
  streamingReplyMessageId.value = ''
  streamingReplyText.value = ''
}

function startReplyStream(
  message: ServiceDetail['messages'][number],
  current: number,
) {
  stopReplyStream()
  if (
    props.staff
    || window.matchMedia('(prefers-reduced-motion: reduce)').matches
    || message.content.length < 2
  ) {
    speakNewReply(message, current)
    return
  }
  streamingReplyMessageId.value = message.id
  streamingReplyText.value = message.content.slice(0, 1)
  const durationMs = Math.min(2_400, Math.max(700, message.content.length * 22))
  const tickMs = 32
  const charactersPerTick = Math.max(
    1,
    Math.ceil(message.content.length / Math.ceil(durationMs / tickMs)),
  )
  replyStreamTimer = setInterval(() => {
    if (
      current !== generation
      || !service.value?.messages.some(item => item.id === message.id)
    ) {
      stopReplyStream()
      return
    }
    const nextLength = Math.min(
      message.content.length,
      streamingReplyText.value.length + charactersPerTick,
    )
    streamingReplyText.value = message.content.slice(0, nextLength)
    if (nextLength < message.content.length) return
    stopReplyStream()
    speakNewReply(message, current)
  }, tickMs)
}

function isStreamingMessage(message: ServiceDetail['messages'][number]) {
  return streamingReplyMessageId.value === message.id
}

async function loadServiceStandards() {
  if (standards.value) return
  try {
    standards.value = await api<ServiceStandards>('/service-standards')
  } catch {
    // The support workflow remains usable if the explanatory projection is unavailable.
  }
}

function productChoice(value: string | number) {
  return productChoices.value[String(value)]
}

function productChoiceCategory(value: string | number) {
  const choice = productChoice(value)
  return choice?.second_category || choice?.first_category || '产品支持'
}

function productChoiceImageAvailable(value: string | number) {
  const choice = productChoice(value)
  return Boolean(choice?.image_url && !failedProductImages.value.includes(String(value)))
}

function markProductChoiceImageUnavailable(value: string | number) {
  const key = String(value)
  if (!failedProductImages.value.includes(key)) {
    failedProductImages.value = [...failedProductImages.value, key]
  }
}

type Citation = ServiceDetail['messages'][number]['citations'][number]

function citationPageUrl(source: Citation) {
  return source.source_url || source.url
}

function citationImageAvailable(source: Citation) {
  return Boolean(
    source.kind === 'video'
    && source.thumbnail_url
    && !failedCitationImages.value.includes(source.id),
  )
}

function markCitationImageUnavailable(source: Citation) {
  if (!failedCitationImages.value.includes(source.id)) {
    failedCitationImages.value = [...failedCitationImages.value, source.id]
  }
}

function normalizedResourceUrl(value?: string | null) {
  if (!value) return ''
  try {
    const url = new URL(value)
    url.hash = ''
    url.hostname = url.hostname.toLowerCase()
    url.pathname = url.pathname.replace(/\/+$/, '') || '/'
    return url.toString()
  } catch {
    return value.trim().replace(/\/+$/, '')
  }
}

const conversationResources = computed(() => {
  const seen = new Set<string>()
  const result: Citation[] = []
  for (const message of service.value?.messages ?? []) {
    for (const source of message.citations ?? []) {
      if (!source.official && !['manual', 'article', 'video'].includes(source.kind ?? '')) continue
      const url = citationPageUrl(source) || source.download_url || source.video_url
      const key = source.id
        ? `id:${source.id}`
        : normalizedResourceUrl(url)
          ? `url:${normalizedResourceUrl(url)}`
          : ''
      if (!key || seen.has(key)) continue
      seen.add(key)
      result.push(source)
    }
  }
  return result
})

const currentFileCount = computed(() =>
  (service.value?.attachments.length ?? 0) + conversationResources.value.length)

function resourceKindLabel(source: Citation) {
  if (source.kind === 'video') return '官方支持视频'
  if (/quick start|快速入门|入门指南/i.test(source.title)) return '快速入门指南'
  if (source.kind === 'manual') return '说明书'
  return '支持文章'
}

function publicReasoningSummary(message: ServiceDetail['messages'][number]) {
  const chinese = /[\u3400-\u9fff]/.test(message.content)
  if (message.citations.length) {
    return chinese
      ? `已结合当前会话中确认的产品信息，并核对 ${message.citations.length} 项官方资料后整理回复。`
      : `Checked the confirmed product context and ${message.citations.length} official source${message.citations.length > 1 ? 's' : ''} before preparing this answer.`
  }
  return chinese
    ? '已根据当前会话中确认的信息和服务状态整理回复。'
    : 'Prepared this answer from the confirmed conversation context and service status.'
}

function suggestedQuestions(message: ServiceDetail['messages'][number]) {
  if (
    props.staff
    || ended.value
    || service.value?.action_card
    || message.id !== latestAssistantMessageId.value
  ) return []
  return /[\u3400-\u9fff]/.test(message.content)
    ? ['请给出下一步具体操作', message.citations.length ? '查看这次回答引用的官方资料' : '我还需要补充哪些信息？', '如果仍未解决，下一步怎么办？']
    : ['Show me the next step', message.citations.length ? 'Show the official sources for this answer' : 'What information should I provide?', 'What should I do if this does not resolve the issue?']
}

function useSuggestedQuestion(text: string) {
  draft.value = text
  requestAnimationFrame(() => {
    const input = document.querySelector<HTMLTextAreaElement>(`#reply-${props.serviceRef}`)
    input?.focus()
    input?.setSelectionRange(input.value.length, input.value.length)
  })
}

async function copyMessage(message: ServiceDetail['messages'][number]) {
  try {
    await navigator.clipboard.writeText(message.content)
  } catch {
    const textarea = document.createElement('textarea')
    textarea.value = message.content
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    document.execCommand('copy')
    textarea.remove()
  }
  copiedMessageId.value = message.id
  window.setTimeout(() => {
    if (copiedMessageId.value === message.id) copiedMessageId.value = ''
  }, 1600)
}

function setMessageReaction(messageId: string, reaction: 'up' | 'down') {
  const next = { ...messageReactions.value }
  if (next[messageId] === reaction) delete next[messageId]
  else next[messageId] = reaction
  messageReactions.value = next
}

function revealCitations(messageId: string) {
  const details = document.getElementById(`message-citations-${messageId}`) as HTMLDetailsElement | null
  if (!details) return
  details.open = true
  details.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
}

function activateSideTab(tab: 'progress' | 'files', event?: KeyboardEvent) {
  sideTab.value = tab
  if (!event) return
  const tabs = Array.from(
    (event.currentTarget as HTMLElement).parentElement?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [],
  )
  const index = tabs.indexOf(event.currentTarget as HTMLElement)
  const next = event.key === 'ArrowRight' || event.key === 'ArrowDown'
    ? (index + 1) % tabs.length
    : (index - 1 + tabs.length) % tabs.length
  tabs[next]?.focus()
}

function requestProductChoice(value: string | number) {
  const key = String(value)
  const existing = productChoiceRequests.get(key)
  if (existing) return existing
  const request = api<ProductSummary>(`/products/${encodeURIComponent(key)}`)
    .catch(() => {
      productChoiceRequests.delete(key)
      return null
    })
  productChoiceRequests.set(key, request)
  return request
}

async function hydrateProductChoices(value: ServiceDetail, current: number) {
  const card = value.action_card
  if (card?.kind !== 'field' || card.field !== 'product' || !card.options?.length) return
  const entries = await Promise.all(card.options.map(async option => [
    String(option.value),
    await requestProductChoice(option.value),
  ] as const))
  if (current !== generation || service.value?.service_ref !== value.service_ref) return
  productChoices.value = { ...productChoices.value, ...Object.fromEntries(entries) }
}

function dealerCardField(name: string) {
  return service.value?.action_card?.fields?.find(item => item.name === name)
}

function dealerFieldValue(name: string) {
  return dealerCardField(name)?.value || ''
}

function dealerFieldStatus(name: string) {
  const field = dealerCardField(name)
  if (!field) return ''
  if (field.status === 'confirmed') return '本服务已确认'
  if (field.source === 'saved_preference') return '来自已授权偏好，请核对'
  if (field.status === 'suggested') return '从本轮材料或描述提取，请核对'
  return '待补充'
}

function hydrateDealerCard(value: ServiceDetail) {
  const card = value.action_card
  if (card?.kind !== 'dealer' || dealerCardId.value === card.id) return
  const fieldValue = (name: string) => card.fields?.find(item => item.name === name)?.value || ''
  dealerCardId.value = card.id
  dealerForm.value = {
    country: fieldValue('country'),
    seller_name: fieldValue('seller'),
    purchase_date: fieldValue('purchase_date'),
    proof_id: fieldValue('purchase_proof'),
    remember_region: false,
    remember_product: false,
  }
}

function speakNewReply(
  message: ServiceDetail['messages'][number],
  current: number,
) {
  if (
    current !== generation
    || props.staff
    || !autoSpeechEnabled.value
    || document.visibilityState !== 'visible'
    || !service.value?.messages.some(item => item.id === message.id)
  ) return
  if (voice.status === 'submitting') {
    pendingAutoSpeech = message
    return
  }
  if (voice.status !== 'idle') return
  void speech.speakMessage(
    message.id,
    message.content,
    !!portal.capabilities?.speech,
    { allowBrowserFallback: false },
  )
}

function acceptService(value: ServiceDetail, current: number) {
  const newReplies = messageBaselineReady
    ? value.messages.filter(message =>
        !knownMessageIds.has(message.id) && ['ai', 'human', 'system'].includes(message.role))
    : []
  value.messages.forEach(message => knownMessageIds.add(message.id))
  messageBaselineReady = true
  service.value = value
  const reviewProofId = value.staff?.purchase_review?.proof_id
  if (reviewProofId && !proofId.value) proofId.value = reviewProofId
  if (props.staff && !internalDraft.value) {
    internalDraft.value = value.staff?.internal_drafts?.[0]?.content ?? ''
  }
  syncProcessingStages(value)
  if (value.product) {
    void requestServiceProduct(value.product).then(product => {
      // 核验表单预填真实 PN；产品未识别（如「待识别产品」）时留空由工作人员填写
      if (product?.model_number && !purchase.value.product) {
        purchase.value.product = product.model_number
      }
    })
  }
  void hydrateProductChoices(value, current)
  hydrateDealerCard(value)
  const latestReply = newReplies.at(-1)
  if (latestReply) {
    if (['ai', 'system'].includes(latestReply.role)) startReplyStream(latestReply, current)
    else speakNewReply(latestReply, current)
  }
}

function flushPendingSpeech(current: number) {
  const message = pendingAutoSpeech
  pendingAutoSpeech = undefined
  if (message) speakNewReply(message, current)
}

async function refresh() {
  if (refreshing) { needsRefresh = true; return }
  const current = generation
  refreshing = true
  try {
    const value = await api<ServiceDetail>(`/services/${props.serviceRef}`)
    if (current !== generation || (service.value && service.value.version > value.version)) return
    acceptService(value, current)
    if (!summaryDirty.value) {
      facts.value = value.staff?.summary.facts ?? ''
      tried.value = value.staff?.summary.tried ?? ''
      promises.value = value.staff?.summary.promises ?? ''
    }
  } catch (e) {
    if (current === generation) {
      error.value = (e as Error).message
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        service.value = undefined; stream?.close(); draft.value = ''
      }
    }
  }
  finally {
    refreshing = false
    if (needsRefresh) { needsRefresh = false; void refresh() }
  }
}
watch(() => props.serviceRef, async () => {
  sideTab.value = 'progress'
  otherMaterialOpen.value = false
  messageReactions.value = {}
  speech.stop()
  voice.cancel()
  generation++; stream?.close(); service.value = undefined; error.value = ''; draft.value = ''
  summaryDirty.value = false; note.value = ''; proofId.value = ''; reviewNote.value = ''; orderRef.value = ''; messageLimit.value = 30; messageQuery.value = ''
  pendingAttachmentRefs.value = []; useImages.value = false; uploadStatus.value = ''
  productChoices.value = {}; failedProductImages.value = []; failedCitationImages.value = []
  firstTurnFailed.value = false
  firstTurnTask.value = portal.pendingFirstTurn(props.serviceRef)
  firstTurnTransferActive.value = false
  processingRunId.value = ''; processingStages.value = []; stopReplyStream()
  knownMessageIds.clear(); messageBaselineReady = false; pendingAutoSpeech = undefined
  void loadServiceStandards()
  if (!props.staff) {
    try {
      const saved = JSON.parse(localStorage.getItem(messageDraftKey.value) || 'null')
      if (saved?.at > Date.now() - 24 * 60 * 60 * 1000) draft.value = saved.text ?? ''
      else localStorage.removeItem(messageDraftKey.value)
    } catch { localStorage.removeItem(messageDraftKey.value) }
  }
  const current = generation
  await refresh()
  if (current !== generation || !service.value) return
  emit('changed')
  if (!props.staff && portal.pendingFirstTurn(props.serviceRef)) {
    await processPendingFirstTurn()
    if (current !== generation || !service.value) return
  }
  stream = new EventSource(apiUrl(`/services/${props.serviceRef}/events`))
  stream.addEventListener('changed', event => {
    applyStreamEvent((event as MessageEvent<string>).data)
    void refresh()
    emit('changed')
  })
  stream.addEventListener('expired', () => {
    stream?.close(); service.value = undefined; draft.value = ''
    error.value = '登录已过期，请重新登录后继续'
  })
  if (props.staff) members.value = await api('/staff/members')
}, { immediate: true })
watch(draft, value => {
  if (props.staff) return
  if (value) localStorage.setItem(messageDraftKey.value, JSON.stringify({ text: value, at: Date.now() }))
  else localStorage.removeItem(messageDraftKey.value)
})
watch(autoSpeechEnabled, enabled => {
  localStorage.setItem(autoSpeechKey, String(enabled))
  if (!enabled) speech.stop()
})
watch(() => voice.status, async status => {
  if (props.staff || status !== 'reviewing' || !voice.draftText.trim()) return
  draft.value = voice.draftText.trim()
  document.querySelector<HTMLTextAreaElement>(`#reply-${props.serviceRef}`)?.focus()
})
onBeforeUnmount(() => {
  generation++
  stream?.close()
  speech.stop()
  voice.cancel()
  stopReplyStream()
})

async function processPendingFirstTurn() {
  const task = firstTurnTask.value ?? portal.pendingFirstTurn(props.serviceRef)
  if (!task || busy.value || !service.value) return
  firstTurnTask.value = task
  const current = generation
  busy.value = true
  firstTurnTransferActive.value = true
  firstTurnFailed.value = false
  error.value = ''
  try {
    while (task.nextFileIndex < task.files.length) {
      const file = task.files[task.nextFileIndex]
      uploadStatus.value = `正在上传 ${file.name}（${Math.max(1, Math.ceil(file.size / 1024))} KB）`
      const known = new Set(service.value.attachments.map(item => item.id))
      const form = new FormData()
      form.set('file', file)
      const result = await api<ServiceDetail>(
        `/services/${props.serviceRef}/attachments`,
        'POST',
        form,
        { timeoutMs: 90_000 },
      )
      task.version = result.version
      const uploaded = result.attachments.find(item => !known.has(item.id))
      if (uploaded) task.attachmentRefs.push(uploaded.id)
      task.nextFileIndex++
      if (current !== generation) return
      acceptService(result, current)
    }
    uploadStatus.value = '材料已上传，正在启动分析'
    const result = await api<ServiceDetail>(
      `/services/${props.serviceRef}/start-analysis`,
      'POST',
      {
        expected_version: task.version,
        message_id: task.messageId,
        attachment_refs: task.attachmentRefs,
        use_images: !!portal.capabilities?.vision && task.attachmentRefs.length > 0,
      },
    )
    portal.clearFirstTurn(props.serviceRef)
    if (current !== generation) return
    acceptService(result, current)
    uploadStatus.value = task.files.length ? '材料已上传，分析已启动' : '分析已启动'
    emit('changed')
  } catch (e) {
    if (current !== generation) return
    const file = task.files[task.nextFileIndex]
    error.value = file
      ? `${file.name} 上传失败，分析尚未开始：${(e as Error).message}`
      : `分析启动失败：${(e as Error).message}`
    uploadStatus.value = file ? `${file.name} 上传失败` : '分析启动失败'
    firstTurnFailed.value = true
  } finally {
    if (current === generation) {
      busy.value = false
      firstTurnTransferActive.value = false
      if (!portal.pendingFirstTurn(props.serviceRef)) firstTurnTask.value = undefined
    }
  }
}

async function startDeferredAnalysis() {
  if (!service.value || !awaitingFirstAnalysis.value) return
  const firstBuyerMessage = service.value.messages.find(item => item.role === 'buyer')
  if (!firstBuyerMessage) return
  const attachmentRefs = pendingAttachmentRefs.value.length
    ? [...pendingAttachmentRefs.value]
    : service.value.attachments.map(item => item.id)
  const visualRefs = new Set(service.value.attachments
    .filter(item => item.mime.startsWith('image/') || item.mime.startsWith('video/'))
    .map(item => item.id))
  if (await run('start-analysis', {
    expected_version: service.value.version,
    message_id: firstBuyerMessage.id,
    attachment_refs: attachmentRefs,
    use_images: !!portal.capabilities?.vision && attachmentRefs.some(ref => visualRefs.has(ref)),
  })) {
    pendingAttachmentRefs.value = []
    useImages.value = false
    uploadStatus.value = attachmentRefs.length ? '材料已上传，分析已启动' : '分析已启动'
  }
}

async function run(
  path: string,
  body: unknown,
  options: ApiRequestOptions = {},
): Promise<boolean> {
  if (busy.value) return false
  const current = generation
  busy.value = true; error.value = ''
  try {
    const result = await api<ServiceDetail>(
      `/services/${props.serviceRef}/${path}`,
      'POST',
      body,
      options,
    )
    if (current !== generation) return false
    if (!service.value || result.version >= service.value.version) acceptService(result, current)
    emit('changed')
    return true
  } catch (e) {
    if (current !== generation) return false
    error.value = (e as Error).message
    if (e instanceof ApiError && e.status === 409) {
      // Appending a message is safe to retry while the workflow advances through short-lived stages.
      if (path === 'messages') {
        for (const delay of [100, 200, 400, 800, 1200]) {
          await new Promise(resolve => setTimeout(resolve, delay))
          await refresh()
          if (current !== generation || !service.value || ended.value) return false
          try {
            const retry = await api<ServiceDetail>(`/services/${props.serviceRef}/messages`, 'POST',
              { ...(body as Record<string, unknown>), expected_version: service.value.version })
            if (current !== generation) return false
            if (retry.version >= service.value.version) acceptService(retry, current)
            error.value = ''; emit('changed'); return true
          } catch (retryError) {
            error.value = (retryError as Error).message
            if (!(retryError instanceof ApiError) || retryError.status !== 409) break
          }
        }
      } else {
        await refresh()
      }
    }
    return false
  } finally { busy.value = false }
}
async function action(action: string, values: Record<string, unknown> = {}) {
  return run('actions', { action, expected_version: service.value!.version, ...values })
}
async function saveInternalDraft() {
  const item = service.value?.staff?.work_item
  if (!item || !internalDraft.value.trim()) return
  await run('internal-drafts', {
    expected_version: service.value!.version,
    expected_work_item_version: item.version,
    content: internalDraft.value.trim(),
  })
}
async function sendInternalDraft() {
  const item = service.value?.staff?.work_item
  const saved = service.value?.staff?.internal_drafts?.[0]
  if (!item || !saved) return
  if (await run(`internal-drafts/${saved.id}/send`, {
    expected_version: service.value!.version,
    expected_work_item_version: item.version,
    expected_draft_version: saved.version,
  })) internalDraft.value = ''
}
async function executeWorkOption(actionId: string) {
  const item = service.value?.staff?.work_item
  if (!item) return
  await run('work-item-actions', {
    expected_version: service.value!.version,
    expected_work_item_version: item.version,
    action_id: actionId,
  })
}
async function resolveWorkItem() {
  const item = service.value?.staff?.work_item
  if (!item) return
  await run('work-item-resolution', {
    expected_version: service.value!.version,
    expected_work_item_version: item.version,
    resolution_code: resolution.value.code,
    resolution_summary: resolution.value.summary,
    evidence_refs: resolution.value.evidenceRefs,
    resolved_task_ids: service.value!.tasks
      .filter(task => !terminalStates.has(task.status))
      .map(task => task.id),
  })
}
const languageNames: Record<string, string> = {
  'zh-cn': '中文', en: 'English', es: 'Español', ar: 'العربية', ja: '日本語',
  de: 'Deutsch', fr: 'Français', pt: 'Português', nl: 'Nederlands', ko: '한국어',
}
const languageOptions = ['zh-CN', 'en', 'es', 'ar', 'ja', 'de', 'fr', 'pt', 'nl', 'ko']
const languageDraft = ref('')
watch(() => service.value?.buyer_language,
  lang => { languageDraft.value = lang || 'zh-CN' }, { immediate: true })
const languageChoices = computed(() => {
  const current = service.value?.buyer_language
  return current && !languageOptions.includes(current)
    ? [current, ...languageOptions]
    : languageOptions
})
function languageName(code?: string) {
  if (!code) return '未知'
  return languageNames[code.toLowerCase()] ?? code
}
async function changeBuyerLanguage() {
  if (!languageDraft.value || languageDraft.value === service.value?.buyer_language) return
  await action('set_language', { text: languageDraft.value })
}
async function runControl(operation: string) {
  const current = service.value?.run
  if (!current) return
  await run(operation, { expected_version: service.value!.version, run_id: current.run_id,
    expected_run_version: current.run_version })
}
async function submitMaterial(value = materialValue.value) {
  const field = service.value?.action_card?.field
  if (!field || !value.trim()) return
  const submit = () => run('materials', {
    expected_version: service.value!.version,
    field,
    value,
    redacted: field === 'address',
  })
  let submitted = await submit()
  if (
    !submitted
    && error.value.includes('服务已更新')
    && service.value?.action_card?.field === field
  ) {
    error.value = ''
    submitted = await submit()
  }
  if (submitted) {
    materialValue.value = ''
    otherMaterialOpen.value = false
  }
}
async function submitDealerIntake() {
  const card = service.value?.action_card
  if (!card || card.kind !== 'dealer') return
  await run('dealer-intake', {
    expected_version: service.value!.version,
    card_id: card.id,
    ...dealerForm.value,
  })
}
async function feedback(result: string) {
  const card = service.value!.action_card!
  const submit = () => run('step-feedback', { expected_version: service.value!.version,
    task_id: card.task_id, step_id: card.step_id, result })
  const submitted = await submit()
  if (
    !submitted
    && error.value.includes('服务已更新')
    && service.value?.action_card?.task_id === card.task_id
    && service.value?.action_card?.step_id === card.step_id
  ) {
    error.value = ''
    await submit()
  }
}
async function confirmCase() {
  if (busy.value || confirming.value) return
  confirming.value = true
  const current = generation
  const card = service.value!.action_card!
  const confirm = async () => {
    const activeCard = service.value?.action_card
    if (
      !service.value
      || activeCard?.kind !== 'proposal'
      || activeCard.id !== card.id
      || activeCard.hash !== card.hash
    ) return false
    const version = service.value.version
    const challenge = await api<{ token: string }>(`/services/${props.serviceRef}/confirmation-challenge`,
      'POST', { expected_version: version, proposal_id: card.id, proposal_hash: card.hash })
    if (current !== generation) return false
    return run('confirm-case', { expected_version: version, proposal_id: card.id,
      proposal_hash: card.hash, confirmation_token: challenge.token, confirmed: true })
  }
  try {
    let confirmed = await confirm()
    if (
      !confirmed
      && error.value.includes('服务已更新')
      && service.value?.action_card?.id === card.id
      && service.value.action_card.hash === card.hash
    ) {
      error.value = ''
      confirmed = await confirm()
    }
  } catch (e) {
    if (current !== generation) return
    error.value = (e as Error).message
    if (e instanceof ApiError && e.status === 409) {
      await refresh()
      if (
        service.value?.action_card?.id === card.id
        && service.value.action_card.hash === card.hash
      ) {
        error.value = ''
        await confirm()
      }
    }
  } finally { confirming.value = false }
}
async function submitSatisfaction(score: number) {
  if (busy.value) return
  await run('satisfaction', {
    expected_version: service.value!.version,
    invitation_id: service.value!.action_card!.id,
    score,
    nps_score: score >= 4 ? 'promoter' : score <= 2 ? 'detractor' : 'passive' })
}
async function grantOrder() {
  await run('order-grants', { expected_version: service.value!.version, order_ref: orderRef.value,
    proof_id: proofId.value, verification_note: reviewNote.value })
}
async function verifyPurchase() {
  await run('verify-purchase', { expected_version: service.value!.version,
    ...purchase.value, proof_id: proofId.value, verification_note: reviewNote.value,
    warranty_end_date: purchase.value.warranty_end_date || null,
    policy_source_id: purchase.value.policy_source_id || null })
}
async function decidePurchaseReview(action: 'reject' | 'request_material') {
  if (!proofId.value || reviewNote.value.trim().length < 5) return
  await run('purchase-review', {
    expected_version: service.value!.version, proof_id: proofId.value,
    action, note: reviewNote.value.trim(),
  })
}
async function correctMaterial() {
  if (await run('materials', { expected_version: service.value!.version,
    field: correctionField.value, value: correctionValue.value,
    redacted: correctionField.value === 'address' })) correctionValue.value = ''
}
async function reviewCase(id: string, version: number, action: string) {
  await run('case-review', { expected_version: service.value!.version, case_id: id,
    case_version: version, action, note: reviewNote.value || '工作人员领取并核验办理材料' })
}
async function externalCase(id: string, version: number, operation: 'submit' | 'sync') {
  await run(`cases/${id}/${operation}`, { expected_version: service.value!.version,
    case_id: id, case_version: version })
}
async function sandboxCase(id: string, version: number,
  transition: 'start_fulfillment' | 'complete' | 'reject') {
  await run(`cases/${id}/sandbox-transition`, { expected_version: service.value!.version,
    case_id: id, case_version: version, transition,
    note: reviewNote.value || (transition === 'complete'
      ? '赛事沙箱已核验履约完成回执'
      : '赛事沙箱已核验当前办理状态') })
}
async function send() {
  if (!draft.value.trim() || voiceBlocksComposer.value) return
  const current = generation
  const voiceDraft = voice.status === 'reviewing'
  if (voiceDraft) voice.confirm()
  const ok = await run('messages', {
    content: draft.value.trim(), expected_version: service.value!.version, use_images: useImages.value,
    attachment_refs: pendingAttachmentRefs.value,
    voice_context: voiceDraft ? voice.voiceAcoustic : null,
  })
  if (ok) {
    draft.value = ''
    localStorage.removeItem(messageDraftKey.value)
    useImages.value = false
    pendingAttachmentRefs.value = []
    if (voiceDraft) voice.cancel()
    flushPendingSpeech(current)
  } else if (voiceDraft) {
    pendingAutoSpeech = undefined
    voice.submissionFailed()
  }
}
async function uploadFiles(files: File[]) {
  let prepared: File[]
  try {
    prepared = await Promise.all(files.slice(0, 4).map(prepareImage))
  } catch {
    error.value = '材料读取失败，请重新选择后再试'
    return
  }
  for (const file of prepared) {
    uploadStatus.value = `正在上传 ${file.name}（${Math.max(1, Math.ceil(file.size / 1024))} KB）`
    const known = new Set(service.value?.attachments.map(item => item.id) ?? [])
    const form = new FormData(); form.set('file', file)
    if (!await run('attachments', form, { timeoutMs: 90_000 })) {
      failedUpload.value = file
      uploadStatus.value = `${file.name} 上传失败`
      return
    }
    const uploaded = service.value?.attachments.find(item => !known.has(item.id))
    if (uploaded && !pendingAttachmentRefs.value.includes(uploaded.id)) {
      pendingAttachmentRefs.value.push(uploaded.id)
      if (
        portal.capabilities?.vision
        && (uploaded.mime.startsWith('image/') || uploaded.mime.startsWith('video/'))
      ) useImages.value = true
    }
  }
  failedUpload.value = undefined
  uploadStatus.value = prepared.length ? `已上传 ${prepared.length} 个材料` : ''
}
function messageAttachments(message: ServiceDetail['messages'][number]) {
  const refs = new Set(message.attachment_refs)
  return service.value?.attachments.filter(item => refs.has(item.id)) ?? []
}
async function upload(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  if (!files.length) return
  await uploadFiles(files)
  input.value = ''
}
async function pasteFiles(event: ClipboardEvent) {
  const files = Array.from(event.clipboardData?.files ?? [])
  if (!files.length) return
  event.preventDefault()
  await uploadFiles(files)
}
async function dropFiles(event: DragEvent) {
  const files = Array.from(event.dataTransfer?.files ?? [])
  if (files.length) await uploadFiles(files)
}
async function retryUpload() {
  if (failedUpload.value) await uploadFiles([failedUpload.value])
}
function composerKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  void send()
}
function toggleVoice() {
  if (voice.isRecording) {
    voice.stopRecording()
    return
  }
  if (voice.isProcessing) return
  speech.stop()
  void voice.startRecording({ endpointSilenceMs: 3_000 })
}
function scrollToLatest() {
  document.querySelector('.composer')?.scrollIntoView({ behavior: 'smooth', block: 'end' })
}
async function saveNote() {
  if (await action('note', { text: note.value })) note.value = ''
}
async function saveSummary() {
  if (await action('summary', { summary: { facts: facts.value, tried: tried.value, promises: promises.value } })) {
    summaryDirty.value = false; portal.notify('处理摘要已保存')
  }
}
async function propose() {
  if (await run('proposals', { ...proposal.value, expected_version: service.value!.version })) {
    proposal.value = { kind: 'troubleshoot', title: '', detail: '' }
  }
}
</script>

<template>
  <section v-if="service" class="service-panel" :class="{ 'staff-panel': staff }">
    <div class="service-main">
      <div v-if="staff" class="detail-heading">
        <div class="detail-title"><div class="eyebrow">{{ service.product }} / 服务记录</div><h1>{{ service.title }}</h1><p class="quiet">{{ date(service.created_at) }} 发起 · {{ date(service.updated_at) }} 更新</p></div>
        <span class="badge" :class="service.status">{{ label(service.status) }}</span>
      </div>
      <header v-else class="conversation-heading">
        <RouterLink :to="staff ? '/agent' : '/support/services'" class="detail-back" :aria-label="staff ? '返回服务队列' : '返回我的服务'"><ArrowLeft :size="17" /></RouterLink>
        <div><span>eufy 服务助手</span><h1>你好</h1></div>
        <div class="conversation-heading-actions">
          <button
            type="button"
            class="icon-button conversation-sound-toggle"
            :class="{ active: autoSpeechEnabled }"
            :aria-label="autoSpeechEnabled ? '关闭新回复朗读' : '开启新回复朗读'"
            :aria-pressed="autoSpeechEnabled"
            :title="autoSpeechEnabled ? '关闭新回复朗读' : '开启新回复朗读'"
            @click="autoSpeechEnabled = !autoSpeechEnabled"
          >
            <Volume2 v-if="autoSpeechEnabled" :size="18" />
            <VolumeX v-else :size="18" />
          </button>
        </div>
      </header>
      <article v-if="firstTurnTransferActive" class="first-turn-transfer" aria-live="polite" aria-busy="true">
        <span class="first-turn-transfer-icon" aria-hidden="true"><LoaderCircle class="spin" :size="22" /></span>
        <div class="first-turn-transfer-copy">
          <div class="eyebrow">服务记录已建立</div>
          <h2>{{ uploadStatus || '正在准备本轮材料' }}</h2>
          <p>请保留此页面。材料上传完成后会自动开始分析，无需再次提交。</p>
          <ol class="first-turn-transfer-steps" aria-label="本轮处理进度">
            <li class="done"><Check :size="13" /> 已建立服务</li>
            <li :class="firstTurnProgressStage === 'analysis' ? 'done' : 'active'">
              <Check v-if="firstTurnProgressStage === 'analysis'" :size="13" />
              <LoaderCircle v-else class="spin" :size="13" />
              上传材料
            </li>
            <li :class="firstTurnProgressStage === 'analysis' ? 'active' : 'pending'">
              <LoaderCircle v-if="firstTurnProgressStage === 'analysis'" class="spin" :size="13" />
              <i v-else aria-hidden="true" />
              启动分析
            </li>
          </ol>
        </div>
      </article>
      <div v-if="staff" class="control-bar">
        <span>{{ service.staff?.lease_active ? `${service.staff.assignee} 正在处理` : '当前无人持有接管权' }}<small v-if="service.staff?.lease_active"> · 接管至 {{ date(service.staff.lease_until!) }}</small></span>
        <template v-if="!ended">
          <button v-if="!service.can_reply" class="button primary small" :disabled="busy || !!service.staff?.lease_active" @click="action('takeover')">接管服务</button>
          <template v-else><button class="button small" :disabled="busy" @click="action('renew')">续期</button><button class="button small" :disabled="busy" @click="action('release')">交回队列</button></template>
        </template>
      </div>
      <div v-if="error" class="error" role="alert">
        {{ error }}
        <button v-if="firstTurnFailed" type="button" class="text-link" :disabled="busy" @click="processPendingFirstTurn">重试上传并开始分析</button>
      </div>
      <div v-if="service.run && !ended && (staff || ['failed', 'cancelled'].includes(service.run.run_status))" class="run-progress" aria-live="polite">
        <span>{{ service.handoff ? '等待工作人员' : label(service.run.public_stage) }}</span>
        <span v-if="staff && service.emotion_tone && service.emotion_tone !== 'neutral'" class="badge emotion" :class="service.emotion_tone">{{ ({ at_risk: '投诉风险', angry: '暴怒', frustrated: '不满' } as Record<string, string>)[service.emotion_tone] }}</span>
        <span v-if="staff && ['high', 'critical'].includes(service.staff?.emotion.urgency ?? '')" class="badge urgency">{{ service.staff?.emotion.urgency === 'critical' ? '高危紧急' : '紧急' }}</span>
        <span v-if="service.handoff" class="badge handoff-queued">{{ ({ queued: '排队中', active: '处理中', completed: '已完成' } as Record<string, string>)[service.handoff_status] || service.handoff_status }}</span>
        <div class="button-row">
          <button v-if="!staff && ['pending', 'running'].includes(service.run.run_status)" class="text-link" :disabled="busy" @click="runControl('cancel-run')">停止本轮处理</button>
          <button v-if="!staff && !service.handoff && ['failed', 'cancelled'].includes(service.run.run_status)" class="button small" :disabled="busy" @click="runControl('retry-run')">重试此轮处理</button>
          <button v-if="staff && service.can_reply" class="text-link" :disabled="busy" @click="runControl('resume-ai')">明确交还 AI 继续</button>
          <RouterLink v-if="staff" :to="{ name: 'run-archive', params: { run_id: service.run.run_id } }" class="text-link">查看运行归档</RouterLink>
        </div>
      </div>
      <article v-if="!staff && service.handoff && !ended" class="handoff-summary">
        <div><Headphones :size="18" /><span><strong>已平滑交接给工作人员</strong><small>已有消息和材料已同步交接</small></span></div>
        <dl><div><dt>已交接消息</dt><dd>{{ service.messages.length }} 条</dd></div><div><dt>已交接材料</dt><dd>{{ service.attachments.length }} 份</dd></div><div><dt>当前状态</dt><dd>{{ label(service.handoff_status) }}</dd></div></dl>
        <p>你可以继续补充信息，工作人员会在同一服务中回复。当前没有可信等待时长，因此不显示预计接入时间。</p>
      </article>
      <article v-if="!staff && service.action_card && service.action_card.kind !== 'satisfaction' && !ended" class="task-card action-card completion-card" :class="[`action-${service.action_card.kind}`, { 'required-action-card': service.action_card.kind === 'field', 'compact-completion-card': service.action_card.kind === 'field' && !['product', 'product_category'].includes(service.action_card.field || '') }]">
        <template v-if="service.action_card.kind === 'field'">
          <template v-if="service.action_card.field === 'product' && service.action_card.options?.length">
            <h3>请选择与你设备一致的产品</h3>
            <p>我们根据图片和问题描述找到了以下候选。确认产品后，会继续分析故障。</p>
            <div class="identify-cards product-choice-cards" role="group" aria-label="产品候选">
              <button
                v-for="option in service.action_card.options.slice(0, 3)"
                :key="option.value"
                type="button"
                class="identify-card product-choice-card"
                :aria-label="`选择产品：${option.label}`"
                :disabled="busy"
                @click="submitMaterial(String(option.value))"
              >
                <img
                  v-if="productChoiceImageAvailable(option.value)"
                  :src="productChoice(option.value)!.image_url!"
                  :alt="`${productChoice(option.value)?.product_name || option.label} 产品图`"
                  loading="lazy"
                  @error="markProductChoiceImageUnavailable(option.value)"
                >
                <span v-else class="product-choice-placeholder" aria-hidden="true"><Package :size="26" /></span>
                <span class="identify-card-body">
                  <strong>{{ productChoice(option.value)?.product_name || option.label }}</strong>
                  <small>型号 {{ productChoice(option.value)?.model_number || option.value }}</small>
                  <small>{{ productChoiceCategory(option.value) }}</small>
                  <em>确认这是我的设备</em>
                </span>
              </button>
            </div>
          </template>
          <template v-else-if="service.action_card.field === 'product_category' && service.action_card.options?.length">
            <h3>先确认产品大类</h3>
            <p>选择设备所属大类后，系统只会在该范围内调用视觉模型识别具体产品。</p>
            <div class="button-row" role="group" aria-label="产品大类">
              <button
                v-for="option in service.action_card.options.slice(0, 3)"
                :key="option.value"
                type="button"
                class="button small"
                :disabled="busy"
                @click="submitMaterial(String(option.value))"
              >{{ option.label }}</button>
            </div>
          </template>
          <template v-else>
          <h3>{{ service.action_card.question || '补充当前所需信息' }}</h3>
          <div v-if="service.action_card.options?.length" class="button-row">
            <button v-for="option in service.action_card.options.slice(0, 3)" :key="option.value" class="button small" :disabled="busy" @click="submitMaterial(String(option.value))">{{ option.label }}</button>
          </div>
          <div v-else-if="service.action_card.field === 'received'" class="button-row">
            <button class="button small" :disabled="busy" @click="submitMaterial('not_received')">尚未收到</button><button class="button small" :disabled="busy" @click="submitMaterial('received')">已经收到</button>
          </div>
          <p v-else-if="['order_access', 'diagnosis', 'order_query'].includes(service.action_card.field!)" class="quiet">可上传相关材料，并请求工作人员协助核验。</p>
          <form v-else class="completion-inline-form" @submit.prevent="submitMaterial()">
            <label :for="`material-${serviceRef}`">当前所需信息：</label>
            <select v-if="['purchase_proof', 'fault_evidence'].includes(service.action_card.field!)" :id="`material-${serviceRef}`" v-model="materialValue" required><option value="" disabled>选择已上传材料</option><option v-for="a in service.attachments" :key="a.id" :value="a.id">{{ a.name }}</option></select>
            <input v-else :id="`material-${serviceRef}`" v-model="materialValue" required maxlength="400" :placeholder="service.action_card.field === 'address' ? '例如：上海市 ***' : '点击输入'">
            <button type="submit" class="icon-button completion-submit" :disabled="busy || !materialValue.trim()" aria-label="确认并继续"><ArrowRight :size="16" /></button>
          </form>
          </template>
          <div v-if="service.action_card.options?.length" class="completion-other">
            <button type="button" class="text-link" :aria-expanded="otherMaterialOpen" @click="otherMaterialOpen = !otherMaterialOpen">其他</button>
            <form v-if="otherMaterialOpen" @submit.prevent="submitMaterial()">
              <label class="sr-only" :for="`material-other-${serviceRef}`">输入其他信息</label>
              <input :id="`material-other-${serviceRef}`" v-model="materialValue" required maxlength="400" placeholder="输入其他信息">
              <button type="submit" class="icon-button" :disabled="busy || !materialValue.trim()" aria-label="提交其他信息"><ArrowRight :size="16" /></button>
            </form>
          </div>
        </template>
        <template v-else-if="service.action_card.kind === 'dealer'">
          <h3>{{ service.action_card.title || '核对购买渠道信息' }}</h3>
          <p>{{ service.action_card.summary }}</p>
          <dl class="dealer-prefill-summary">
            <div><dt>产品</dt><dd>{{ dealerFieldValue('product') || '待确认' }}<small>{{ dealerFieldStatus('product') }}</small></dd></div>
            <div><dt>订单</dt><dd>{{ dealerFieldValue('order_ref') || '官方系统未找到' }}<small>{{ dealerFieldStatus('order_ref') }}</small></dd></div>
          </dl>
          <form class="dealer-intake-form" @submit.prevent="submitDealerIntake">
            <label>购买国家或地区
              <input v-model.trim="dealerForm.country" required minlength="2" maxlength="20" placeholder="例如 US">
              <small>{{ dealerFieldStatus('country') }}</small>
            </label>
            <label>购买商家
              <input v-model.trim="dealerForm.seller_name" required maxlength="200" placeholder="填写发票或订单上的商家名称">
              <small>{{ dealerFieldStatus('seller') }}</small>
            </label>
            <label>购买日期
              <input v-model="dealerForm.purchase_date" type="date" required>
              <small>{{ dealerFieldStatus('purchase_date') }}</small>
            </label>
            <label>购买凭证
              <select v-model="dealerForm.proof_id" required>
                <option value="" disabled>选择本服务已上传的材料</option>
                <option v-for="a in service.attachments" :key="a.id" :value="a.id">{{ a.name }}</option>
              </select>
              <small>{{ dealerFieldStatus('purchase_proof') }}</small>
            </label>
            <fieldset v-if="service.action_card.can_remember" class="dealer-memory-options">
              <legend>可选的跨服务偏好</legend>
              <label><input v-model="dealerForm.remember_region" type="checkbox"> 记住购买地区</label>
              <label><input v-model="dealerForm.remember_product" type="checkbox"> 记住最近产品</label>
            </fieldset>
            <p class="form-hint dealer-memory-notice">{{ service.action_card.memory_notice }}</p>
            <button class="button primary small" :disabled="busy">确认信息并继续核验</button>
          </form>
        </template>
        <template v-else-if="service.action_card.kind === 'step'">
          <h3>当前排障步骤</h3><p>{{ service.action_card.instruction }}</p>
          <p class="quiet">观察：{{ service.action_card.expected_observation }}</p><p class="form-hint">停止条件：{{ service.action_card.stop_condition }}</p>
          <p class="grounding-note"><BookOpen :size="14" />该步骤必须来自本轮回复下方列出的已发布手册或 SOP 依据。</p>
          <div class="button-row"><button class="button primary small" :disabled="busy" @click="feedback('resolved')">已恢复</button><button class="button small" :disabled="busy" @click="feedback('not_resolved')">仍未恢复</button><button class="text-link" :disabled="busy" @click="feedback('not_tried')">尚未尝试</button><button class="text-link" :disabled="busy" @click="feedback('unsafe')">无法安全执行</button></div>
        </template>
        <template v-else-if="service.action_card.kind === 'proposal'">
          <h3>{{ label(service.action_card.action!) }}</h3><p>{{ service.action_card.summary }}</p>
          <dl v-if="service.action_card.review" class="proposal-review">
            <dt>产品</dt><dd>{{ service.action_card.review.product }}</dd>
            <template v-if="service.action_card.review.order_ref"><dt>订单</dt><dd>{{ service.action_card.review.order_ref }}</dd></template>
            <template v-if="service.action_card.review.line_id"><dt>订单行</dt><dd>{{ service.action_card.review.line_id }}</dd></template>
            <dt>收货地址摘要</dt><dd>{{ service.action_card.review.address_summary }}</dd>
            <template v-if="service.action_card.review.sn_summary"><dt>序列号</dt><dd>{{ service.action_card.review.sn_summary }}</dd></template>
            <dt>登记材料</dt><dd>{{ service.action_card.review.materials.join('、') }}</dd>
          </dl>
          <p class="form-hint">确认后登记以上材料，等待工作人员审核办理。</p><button class="button primary small" :disabled="busy || confirming" @click="confirmCase">确认登记信息</button>
        </template>
      </article>
      <article v-if="!staff && service.action_card?.kind === 'satisfaction' && !ended" class="task-card action-card completion-card action-satisfaction">
        <h3>服务评价</h3>
        <div class="button-row">
          <button v-for="option in service.action_card.options" :key="option.value" class="button small" :disabled="busy" @click="submitSatisfaction(Number(option.value))">{{ option.label }}</button>
        </div>
        <p class="form-hint">您的评价帮助我们改进服务质量。</p>
      </article>
      <article v-for="item in staff ? service.cases : []" :key="item.id" class="task-card staff-case-card">
        <div class="section-heading"><h3>{{ label(item.action_type) }}</h3><span class="badge">{{ label(item.status) }}</span></div>
        <p>{{ item.summary }}</p><p v-if="item.latest_note" class="resolution">工作人员办理反馈：{{ item.latest_note }}</p><p class="quiet">{{ item.case_ref }} · {{ label(item.status) }} · {{ label(item.integration_mode) }}</p>
        <div v-if="staff && !ended" class="button-row">
          <button v-if="(item.status === 'recorded' || item.integration_mode === 'sandbox' && item.status === 'accepted') && !item.reviewer_owned" class="button small" :disabled="busy" @click="reviewCase(item.id, item.version, 'claim')">领取办理任务</button>
          <button v-if="portal.capabilities?.cases && ['human_reviewing', 'manual_review'].includes(item.status)" class="button primary small" :disabled="busy" @click="externalCase(item.id, item.version, 'submit')">提交外部办理</button>
          <button v-if="portal.capabilities?.cases && item.integration_mode === 'external' && ['accepted', 'in_progress'].includes(item.status)" class="button small" :disabled="busy" @click="externalCase(item.id, item.version, 'sync')">同步外部状态</button>
          <button v-if="item.integration_mode === 'sandbox' && item.reviewer_owned && item.status === 'accepted'" class="button primary small" :disabled="busy" @click="sandboxCase(item.id, item.version, 'start_fulfillment')">开始沙箱履约</button>
          <button v-if="item.integration_mode === 'sandbox' && item.reviewer_owned && item.status === 'in_progress'" class="button primary small" :disabled="busy" @click="sandboxCase(item.id, item.version, 'complete')">确认沙箱完成</button>
          <button v-if="item.reviewer_owned" class="text-link" :disabled="busy || !reviewNote.trim()" @click="reviewCase(item.id, item.version, 'request_material')">要求补充材料</button>
          <button v-if="item.reviewer_owned && item.integration_mode !== 'sandbox'" class="text-link" :disabled="busy || !reviewNote.trim()" @click="reviewCase(item.id, item.version, 'reject')">记录审核拒绝</button>
          <button v-if="item.reviewer_owned && item.integration_mode === 'sandbox' && ['accepted', 'in_progress'].includes(item.status)" class="text-link" :disabled="busy" @click="sandboxCase(item.id, item.version, 'reject')">拒绝沙箱办理</button>
          <button v-if="item.reviewer_owned" class="text-link" :disabled="busy" @click="reviewCase(item.id, item.version, 'release')">交回办理队列</button>
        </div>
      </article>
      <div v-if="staff && service.tasks.length" class="task-stack">
        <article v-for="task in service.tasks" :key="task.id" class="task-card">
          <div class="section-heading"><h3>{{ task.title }}</h3><span class="badge" :class="task.status">{{ label(task.status) }}</span></div>
          <p class="preserve">{{ task.detail }}</p><p v-if="task.resolution" class="resolution">处理结果：{{ task.resolution }}</p>
          <p v-if="!portal.capabilities?.cases && !['troubleshoot', 'usage', 'logistics', 'policy', 'complaint', 'human_request'].includes(task.kind)" class="form-hint">确认仅记录本站申请。外部售后系统未接入，尚无外部受理结果。</p>
          <div v-if="!staff && !ended && task.origin !== 'agent'" class="button-row">
            <button v-if="task.status === 'pending' && task.phase === 'awaiting_confirmation'" class="button primary small" :disabled="busy" @click="action('confirm', { task_id: task.id })">确认此方案</button>
            <button v-if="!['completed', 'cancelled'].includes(task.status)" class="text-link" :disabled="busy" @click="action('cancel_task', { task_id: task.id })">取消方案</button>
          </div>
          <p v-if="staff && service.can_reply && task.kind === 'troubleshoot' && task.status === 'in_progress'" class="form-hint">请在右侧“结构化办结”中提交结果码、证据和当前工作项版本。</p>
        </article>
      </div>
      <details v-if="!staff && standards" class="task-card service-standards service-standards-mobile">
        <summary><ShieldCheck :size="16" />服务标准与红线</summary>
        <p class="standards-intro">{{ standards.manual_policy.summary }}</p>
        <ul>
          <li v-for="rule in standards.rules" :key="rule.id"><strong>{{ rule.title }}</strong><span>{{ rule.summary }}</span></li>
        </ul>
        <p class="standards-fallback">{{ standards.manual_policy.when_unavailable }}</p>
        <small>合同 v{{ standards.contract.version }} · {{ standards.contract.sha256.slice(0, 12) }}…</small>
      </details>
      <div v-if="staff" class="tabs detail-tabs">
        <span class="detail-tab-current">沟通记录</span>
        <button class="icon-button" aria-label="刷新服务" @click="refresh"><RefreshCw :size="15" /></button>
      </div>
      <div class="conversation">
        <div class="message-tools">
          <button v-if="hasEarlierMessages" class="text-link" @click="messageLimit += 30">加载更早消息</button>
          <label v-if="staff"><span class="sr-only">查找沟通记录</span><input v-model="messageQuery" placeholder="查找沟通记录"></label>
          <button v-if="service.messages.length > 8" class="text-link" @click="scrollToLatest">回到最新</button>
        </div>
        <ol class="messages" aria-label="沟通记录">
          <li v-for="m in visibleMessages" :key="m.id" class="message" :class="[m.role, { streaming: isStreamingMessage(m) }]">
            <div class="message-author"><strong>{{ { buyer: '买家', ai: 'AI 助手', human: '工作人员', system: '服务提示' }[m.role] }}</strong><time>{{ date(m.created_at) }}</time></div>
            <details v-if="!staff && m.role === 'ai'" class="message-reasoning">
              <summary>思考过程</summary>
              <p>{{ publicReasoningSummary(m) }}</p>
            </details>
            <template v-if="staff && m.translation">
              <p class="translation-primary">{{ m.translation.direction === 'to_zh' ? m.translation.translated : m.translation.original }}</p>
              <p v-if="m.translation.status === 'ok'" class="translation-original" dir="auto"><Languages :size="13" /><span>{{ m.translation.direction === 'to_zh' ? m.translation.original : m.translation.translated }}</span><small>{{ m.translation.direction === 'to_zh' ? m.translation.source_lang : m.translation.target_lang }}</small></p>
              <p v-else class="translation-failed" role="alert">翻译失败，已向买家发送原文</p>
            </template>
            <p v-else :aria-busy="isStreamingMessage(m)">
              <template v-if="isStreamingMessage(m)"><span>{{ streamingReplyText }}</span><span class="streaming-cursor" aria-hidden="true" /></template>
              <template v-else>{{ m.content }}</template>
            </p>
            <div v-if="messageAttachments(m).length" class="message-attachments">
              <a v-for="item in messageAttachments(m)" :key="item.id" :href="item.url" target="_blank" rel="noopener noreferrer">
                <img v-if="item.mime.startsWith('image/')" :src="item.url" :alt="item.name">
                <FileUp v-else :size="14" />
                <span>{{ item.name }}</span>
              </a>
            </div>
            <details v-if="m.citations.length" :id="`message-citations-${m.id}`" class="citations">
              <summary><BookOpen :size="14" />官方文档与视频 · {{ m.citations.length }}</summary>
              <div class="citation-list">
                <article v-for="source in m.citations" :key="source.id" class="citation-card" :class="{ video: source.kind === 'video' }">
                  <div v-if="source.kind === 'video'" class="citation-media">
                    <img v-if="citationImageAvailable(source)" :src="source.thumbnail_url!" :alt="`${source.title} 视频缩略图`" loading="lazy" @error="markCitationImageUnavailable(source)">
                    <div v-else class="citation-media-empty"><Video :size="20" /><span>官方视频</span></div>
                  </div>
                  <div class="citation-copy">
                    <span class="citation-kind">{{ source.kind === 'video' ? '官方视频' : source.kind === 'manual' ? '官方文档' : '官方依据' }}{{ source.language ? ` · ${source.language}` : '' }}</span>
                    <strong>{{ source.title }}{{ source.page ? ` · 第 ${source.page} 页` : '' }}</strong>
                    <small>{{ source.kind === 'video' ? '视频仅作操作演示，不作为具体步骤依据。' : source.content ? `${source.content.slice(0, 220)}${source.content.length > 220 ? '…' : ''}` : '打开原文核对适用版本与操作条件。' }}</small>
                    <div class="citation-actions">
                      <a v-if="citationPageUrl(source)" :href="citationPageUrl(source) || undefined" target="_blank" rel="noopener noreferrer">{{ source.kind === 'video' ? '查看官方页面' : source.kind === 'manual' ? '查看官方文档' : '查看官方来源' }} <ArrowUpRight :size="13" /></a>
                      <a v-if="source.download_url" :href="source.download_url" target="_blank" rel="noopener noreferrer"><Download :size="13" />下载原文</a>
                      <a v-if="source.video_url" :href="source.video_url" target="_blank" rel="noopener noreferrer"><Play :size="13" />播放官方视频</a>
                    </div>
                    <code v-if="staff && source.sha256">SHA-256 {{ source.sha256.slice(0, 12) }}…</code>
                  </div>
                </article>
              </div>
            </details>
            <div v-if="!staff && m.role === 'ai' && !isStreamingMessage(m)" class="message-response-actions" aria-label="回复操作">
              <button type="button" class="icon-button" :aria-label="copiedMessageId === m.id ? '已复制' : '复制回复'" :title="copiedMessageId === m.id ? '已复制' : '复制'" @click="copyMessage(m)"><Check v-if="copiedMessageId === m.id" :size="15" /><Copy v-else :size="15" /></button>
              <button type="button" class="icon-button" :class="{ active: messageReactions[m.id] === 'up' }" aria-label="赞同回复" :aria-pressed="messageReactions[m.id] === 'up'" title="赞同" @click="setMessageReaction(m.id, 'up')"><ThumbsUp :size="15" /></button>
              <button type="button" class="icon-button" :class="{ active: messageReactions[m.id] === 'down' }" aria-label="不赞同回复" :aria-pressed="messageReactions[m.id] === 'down'" title="不赞同" @click="setMessageReaction(m.id, 'down')"><ThumbsDown :size="15" /></button>
              <button type="button" class="icon-button" :disabled="!m.citations.length" aria-label="查看回复引用" title="引用" @click="revealCitations(m.id)"><Quote :size="15" /></button>
            </div>
            <div v-if="suggestedQuestions(m).length" class="message-followups" aria-label="继续提问">
              <button v-for="suggestion in suggestedQuestions(m)" :key="suggestion" type="button" @click="useSuggestedQuestion(suggestion)"><span>{{ suggestion }}</span><ArrowRight :size="14" /></button>
            </div>
            <div v-if="!staff && m.id === latestAssistantMessageId && !ended && !service.action_card" class="message-service-actions">
              <button type="button" class="text-link" :disabled="busy || service.handoff" @click="action('handoff')"><Headphones :size="14" />{{ service.handoff ? '已请求工作人员协助' : '请求工作人员协助' }}</button>
              <button v-if="canCloseService" type="button" class="text-link" :disabled="busy" @click="action('close')"><Check :size="14" />确认问题已解决</button>
            </div>
          </li>
          <li v-if="assistantProcessing" class="message ai assistant-processing" aria-live="polite" aria-busy="true">
            <div class="message-author"><strong>AI 助手</strong><time>处理中</time></div>
            <div class="assistant-processing-body">
              <div class="assistant-processing-title"><LoaderCircle class="spin" :size="15" /><span>正在处理你的问题</span></div>
              <ol>
                <li v-for="item in processingStageItems" :key="item.stage" :class="item.state">
                  <span aria-hidden="true"><Check v-if="item.state === 'done'" :size="11" /><LoaderCircle v-else class="spin" :size="11" /></span>
                  <strong>{{ item.label }}</strong>
                </li>
              </ol>
              <button class="text-link" :disabled="busy" @click="runControl('cancel-run')">停止本轮处理</button>
            </div>
          </li>
        </ol>
        <section v-if="!firstTurnTransferActive && awaitingFirstAnalysis" class="next-action analysis-recovery-panel">
          <div><strong>这项服务尚未开始分析</strong><span>已有问题和材料会继续保留。</span></div>
          <button class="button primary small" :disabled="busy" @click="startDeferredAnalysis">{{ service.attachments.length ? '使用已上传材料开始分析' : '直接开始分析' }}</button>
        </section>
        <form v-if="!ended" class="composer" @submit.prevent="send">
          <label class="sr-only" :for="`reply-${serviceRef}`">{{ staff ? '回复买家' : '补充问题或反馈结果' }}</label>
          <textarea :id="`reply-${serviceRef}`" v-model="draft" rows="3" maxlength="8000" :disabled="(staff && !service.can_reply) || (!staff && voiceBlocksComposer)" :placeholder="staff && !service.can_reply ? '接管服务后可以回复买家' : '补充问题或反馈处理结果…'" required @focus="composerFocused = true" @blur="composerFocused = false" @keydown="composerKeydown" @paste="pasteFiles" @dragover.prevent @drop.prevent="dropFiles" />
          <label v-if="!staff && portal.capabilities?.vision && pendingVisualAttachments.length" class="check-label"><input v-model="useImages" type="checkbox"> 分析本轮新上传的图片或视频</label>
          <div class="composer-bottom">
            <label v-if="staff" class="language-select" title="客户语言：坐席用中文回复，系统会自动翻译成该语言发给买家">
              <Languages :size="15" />
              <select v-model="languageDraft" aria-label="客户语言" :disabled="busy || !service.can_reply" @change="changeBuyerLanguage">
                <option v-for="code in languageChoices" :key="code" :value="code">{{ languageName(code) }}</option>
              </select>
            </label>
            <label v-if="!staff" class="file-button"><FileUp :size="17" /> 添加材料<input type="file" multiple accept="image/jpeg,image/png,image/webp,application/pdf,video/mp4,video/webm" :disabled="busy" @change="upload"></label>
            <button v-if="!staff" type="button" class="voice-composer-button icon-button" :class="{ active: voice.isRecording, reviewing: voice.status === 'reviewing' }" :disabled="busy || voice.isProcessing || !service.can_reply || !portal.capabilities?.asr" :aria-label="voice.isRecording ? '停止录音' : voice.status === 'reviewing' ? '重新录制' : '语音输入'" :title="portal.capabilities?.asr ? (voice.isRecording ? '停止录音' : '语音输入') : '语音识别暂不可用'" @click="toggleVoice"><Mic :size="16" /></button>
            <span class="quiet" :class="{ 'voice-status-text': voice.active || voice.error }">{{ voiceHint || uploadStatus || (staff ? '回复对买家可见；Enter 发送，Shift+Enter 换行' : '可粘贴或拖入材料；Enter 发送，Shift+Enter 换行') }}</span>
            <button v-if="!staff && voice.status === 'reviewing'" type="button" class="icon-button voice-cancel-button" aria-label="取消语音草稿状态" title="取消语音草稿状态" @click="voice.cancel"><X :size="14" /></button>
            <button v-if="failedUpload" type="button" class="text-link" :disabled="busy" @click="retryUpload">重试上传</button>
            <button class="button primary small" :disabled="busy || voiceBlocksComposer || !draft.trim() || !service.can_reply"><Send :size="15" />{{ voice.status === 'submitting' ? '提交中…' : '发送' }}</button>
          </div>
        </form>
      </div>
      <div v-if="ended && !staff" class="rating"><p>{{ service.rating ? `你的评价：${service.rating} / 5` : '这次服务体验如何？' }}</p><button v-for="n in 5" :key="n" class="button small" :class="{ primary: service.rating === n }" :disabled="busy" @click="action('rate', { rating: n })">{{ n }} 分</button></div>
    </div>
    <aside v-if="!staff" class="buyer-context-panel" aria-label="辅助工作区">
      <div class="assistant-video-pane">
        <DigitalHuman class="service-digital-human" variant="service" :state="digitalHumanState" :suspend-media="suspendDigitalHumanMedia" />
      </div>
      <section class="context-tabs-shell">
        <div class="context-tabs" role="tablist" aria-label="辅助工作区">
          <button id="context-progress-tab" type="button" role="tab" :aria-selected="sideTab === 'progress'" aria-controls="context-progress-panel" :tabindex="sideTab === 'progress' ? 0 : -1" @click="sideTab = 'progress'" @keydown.left.prevent="activateSideTab('files', $event)" @keydown.right.prevent="activateSideTab('files', $event)">处理情况</button>
          <button id="context-files-tab" type="button" role="tab" :aria-selected="sideTab === 'files'" aria-controls="context-files-panel" :tabindex="sideTab === 'files' ? 0 : -1" @click="sideTab = 'files'" @keydown.left.prevent="activateSideTab('progress', $event)" @keydown.right.prevent="activateSideTab('progress', $event)">文件 <span v-if="currentFileCount">{{ currentFileCount }}</span></button>
        </div>
        <div v-if="sideTab === 'progress'" id="context-progress-panel" class="context-tab-panel" role="tabpanel" aria-labelledby="context-progress-tab" tabindex="0">
          <div class="context-product-card"><img v-if="serviceProductImage" :src="serviceProductImage" :alt="serviceProduct?.product_name ? `${serviceProduct.product_name} 产品图` : ''" @error="serviceProduct && markProductChoiceImageUnavailable(serviceProduct.product_id)"><div><strong>{{ service.product }}</strong><span>{{ service.service_ref }}</span></div></div>
          <section><h2>当前状态</h2><span class="badge" :class="service.status">{{ label(service.status) }}</span><p>{{ service.next_action }}</p></section>
          <section class="context-actions-section">
            <h2>处理事项</h2>
            <div v-if="!service.tasks.length && !service.cases.length" class="quiet">当前没有额外待办</div>
            <article v-for="task in service.tasks" :key="task.id" class="context-task" :class="task.status">
              <div><strong>{{ task.title }}</strong><span class="badge" :class="task.status">{{ label(task.status) }}</span></div>
              <p>{{ task.detail }}</p>
              <p v-if="task.resolution" class="resolution">处理结果：{{ task.resolution }}</p>
              <div v-if="!ended && task.origin !== 'agent'" class="context-task-actions">
                <button v-if="task.status === 'pending' && task.phase === 'awaiting_confirmation'" class="button primary small" :disabled="busy" @click="action('confirm', { task_id: task.id })">确认此方案</button>
                <button v-if="!['completed', 'cancelled'].includes(task.status)" class="text-link" :disabled="busy" @click="action('cancel_task', { task_id: task.id })">取消方案</button>
              </div>
            </article>
            <article v-for="item in service.cases" :key="item.id" class="context-task" :class="item.status">
              <div><strong>{{ label(item.action_type) }}</strong><span class="badge">{{ label(item.status) }}</span></div>
              <p>{{ item.summary }}</p>
              <p v-if="item.latest_note" class="resolution">工作人员办理反馈：{{ item.latest_note }}</p>
            </article>
          </section>
          <details v-if="!ended" class="context-correction">
            <summary>
              <span class="context-correction-label"><RefreshCw :size="15" /><span><strong>更正已提供的信息</strong><small>产品、订单或收货信息有误时使用</small></span></span>
              <span class="context-correction-optional">可选</span>
            </summary>
            <p class="context-correction-help">保存后会重新核验办理条件。</p>
            <form class="stack" @submit.prevent="correctMaterial">
              <label>需要更正的信息<select v-model="correctionField"><option value="product">产品型号</option><option value="order_ref">订单编号</option><option value="sn">序列号 SN</option><option value="country">购买国家</option><option value="seller">购买商家</option><option value="address">脱敏收货地址</option></select></label>
              <label>更正后的内容<input v-model="correctionValue" required maxlength="400" :placeholder="correctionField === 'product' ? '例如 T2080' : correctionField === 'address' ? '上海市 ***' : '填写确认后的信息'"></label>
              <button class="button small" :disabled="busy">保存并重新核验</button>
            </form>
            <button class="text-link" :disabled="busy" @click="runControl('revoke-order-access')">撤回订单查询授权</button>
          </details>
          <section class="context-timeline">
            <div class="section-heading"><h2>查看进度</h2><span>{{ progressTimeline.length }} 个节点</span></div>
            <ol>
              <li v-for="item in progressTimeline" :key="item.id" :class="item.state" :aria-current="item.state === 'active' ? 'step' : undefined">
                <span class="timeline-marker" aria-hidden="true">
                  <Check v-if="item.state === 'done'" :size="14" :stroke-width="2.5" />
                  <LoaderCircle v-else-if="item.state === 'active'" class="spin" :size="15" :stroke-width="2.5" />
                  <Clock v-else :size="14" :stroke-width="2" />
                </span>
                <div class="timeline-copy"><div class="timeline-meta"><strong>{{ item.stateLabel }}</strong><time v-if="item.createdAt">{{ date(item.createdAt) }}</time></div><p>{{ item.detail }}</p></div>
              </li>
            </ol>
          </section>
          <section v-if="standards" class="service-standards">
            <details>
              <summary><ShieldCheck :size="16" />服务标准与红线</summary>
              <p class="standards-intro">{{ standards.manual_policy.summary }}</p>
              <ul>
                <li v-for="rule in standards.rules" :key="rule.id"><strong>{{ rule.title }}</strong><span>{{ rule.summary }}</span></li>
              </ul>
              <p class="standards-fallback">{{ standards.manual_policy.when_unavailable }}</p>
              <small>合同 v{{ standards.contract.version }} · {{ standards.contract.sha256.slice(0, 12) }}…</small>
            </details>
          </section>
        </div>
        <div v-else id="context-files-panel" class="context-tab-panel context-files" role="tabpanel" aria-labelledby="context-files-tab" tabindex="0">
          <header><div><h2>当前会话文件</h2><p>附件与本次回复引用的官方资料</p></div><span>{{ currentFileCount }}</span></header>
          <section v-if="service.attachments.length" class="context-file-group">
            <h3>用户附件</h3>
            <a v-for="attachment in service.attachments" :key="attachment.id" :href="attachment.url" class="context-attachment" target="_blank" rel="noopener noreferrer">
              <img v-if="attachment.mime.startsWith('image/')" :src="attachment.url" :alt="attachment.name">
              <span v-else class="context-file-icon"><FileUp :size="18" /></span>
              <span><strong>{{ attachment.name }}</strong><small>{{ attachment.mime }} · {{ Math.ceil(attachment.size / 1024) }} KB</small></span>
              <ArrowUpRight :size="15" />
            </a>
          </section>
          <section v-if="conversationResources.length" class="context-file-group">
            <h3>官方资料</h3>
            <article v-for="source in conversationResources" :key="source.id || normalizedResourceUrl(citationPageUrl(source))" class="context-resource-card">
              <div v-if="source.kind === 'video'" class="context-resource-media">
                <img v-if="citationImageAvailable(source)" :src="source.thumbnail_url!" :alt="`${source.title} 视频缩略图`" loading="lazy" @error="markCitationImageUnavailable(source)">
                <span v-else><Video :size="19" />官方支持视频</span>
              </div>
              <div><small>{{ resourceKindLabel(source) }}{{ source.language ? ` · ${source.language}` : '' }}</small><strong>{{ source.title }}</strong></div>
              <footer>
                <a v-if="citationPageUrl(source)" :href="citationPageUrl(source) || undefined" target="_blank" rel="noopener noreferrer">{{ source.kind === 'video' ? '查看官方页面' : '查看官方文档' }} <ArrowUpRight :size="13" /></a>
                <a v-if="source.download_url" :href="source.download_url" target="_blank" rel="noopener noreferrer"><Download :size="13" />下载原文</a>
                <a v-if="source.video_url" :href="source.video_url" target="_blank" rel="noopener noreferrer"><Play :size="13" />播放官方视频</a>
              </footer>
            </article>
          </section>
          <div v-if="!currentFileCount" class="context-files-empty"><FileUp :size="22" /><strong>当前会话还没有文件</strong><span>上传附件或收到官方资料引用后会显示在这里。</span></div>
          <RouterLink :to="{ path: '/support/products', query: { q: service.product } }" class="context-all-resources" @click="portal.rememberService(serviceRef)">查看全部产品资料 <ArrowUpRight :size="14" /></RouterLink>
        </div>
      </section>
    </aside>
    <aside v-if="!materialsOpen && staff" class="staff-inspector">
      <div class="staff-inspector-tabs" role="tablist" aria-label="服务详情">
        <button type="button" role="tab" :aria-selected="inspectorTab === 'progress'" :class="{ active: inspectorTab === 'progress' }" @click="inspectorTab = 'progress'">处理情况</button>
        <button type="button" role="tab" :aria-selected="inspectorTab === 'proof'" :class="{ active: inspectorTab === 'proof' }" @click="inspectorTab = 'proof'">凭证审核 <span v-if="pendingPurchaseReview" class="tab-alert" aria-label="有待审核凭证" /></button>
        <button type="button" role="tab" :aria-selected="inspectorTab === 'files'" :class="{ active: inspectorTab === 'files' }" @click="inspectorTab = 'files'">文件 <span v-if="service.attachments.length">{{ service.attachments.length }}</span></button>
      </div>
      <section v-show="inspectorTab === 'progress'" class="staff-case-summary">
        <span>{{ service.product }}</span><strong>{{ service.title }}</strong><small>{{ service.service_ref }} · {{ label(service.status) }}</small>
      </section>
      <details v-show="inspectorTab === 'progress'" v-if="service.staff?.handoff_package" open><summary>人工交接包与 SLA</summary>
        <p><strong>{{ service.staff.handoff_package.reason }}</strong></p>
        <p class="quiet">交接包 v{{ service.staff.handoff_package.version }} · 优先级 {{ service.staff.handoff_package.priority }} · 证据 v{{ service.staff.handoff_package.evidence_version }}</p>
        <p v-if="service.staff.handoff_sla" class="quiet">首响应截止 {{ date(service.staff.handoff_sla.first_response_due_at) }} · 解决截止 {{ date(service.staff.handoff_sla.resolution_due_at) }}<template v-if="service.staff.handoff_sla.first_responded_at"> · 已于 {{ date(service.staff.handoff_sla.first_responded_at) }} 首响</template></p>
        <p v-for="item in service.staff.handoff_package.pending_tasks" :key="item.id" class="quiet">待办 {{ label(item.kind) }} · {{ label(item.status) }}<template v-if="item.missing_fields.length"> · 缺 {{ item.missing_fields.join('、') }}</template></p>
        <p v-if="!service.staff.handoff_package.pending_tasks.length" class="quiet">没有未决 Agent 任务</p>
        <div v-if="service.staff.handoff_package.recommended_next_actions?.length" class="work-options">
          <article v-for="option in service.staff.handoff_package.recommended_next_actions" :key="option.action_id">
            <strong>{{ option.label }}</strong>
            <small>{{ option.next_steps.join(' → ') }}</small>
            <p v-if="option.disabled_reason" class="form-hint">{{ option.disabled_reason }}</p>
            <button v-else class="button small" :disabled="busy || !service.can_reply" @click="executeWorkOption(option.action_id)">选择此动作</button>
          </article>
        </div>
      </details>
      <details v-if="service.staff?.work_item" open><summary>Copilot 内部草稿</summary>
        <form @submit.prevent="saveInternalDraft">
          <label>仅工作人员可见<textarea v-model="internalDraft" rows="5" required minlength="2" maxlength="8000" :disabled="!service.can_reply" /></label>
          <p class="form-hint">保存不会发送给买家；交接包或证据更新后，旧草稿不能直接发送。</p>
          <div class="button-row">
            <button class="button small" :disabled="busy || !service.can_reply || !internalDraft.trim()">保存内部草稿</button>
            <button type="button" class="button primary small" :disabled="busy || !service.can_reply || !service.staff.internal_drafts?.length" @click="sendInternalDraft">确认并发送已保存草稿</button>
          </div>
        </form>
      </details>
      <details v-if="service.staff?.work_item?.status === 'active'" open><summary>结构化办结</summary>
        <form @submit.prevent="resolveWorkItem">
          <label>结果码<select v-model="resolution.code"><option value="resolved_guidance">排障指导已解决</option><option value="resolved_business">业务办理已完成</option><option value="referred_external">已明确转外部处理</option><option value="unable_to_resolve">当前无法解决</option><option value="duplicate_request">重复诉求</option></select></label>
          <label>办结摘要<textarea v-model="resolution.summary" rows="4" required minlength="5" maxlength="4000" /></label>
          <fieldset><legend>完成证据</legend><label v-for="attachment in service.attachments" :key="attachment.id" class="check-row"><input v-model="resolution.evidenceRefs" type="checkbox" :value="attachment.id">{{ attachment.name }}</label><p v-if="!service.attachments.length" class="form-hint">当前没有可选附件，需先补充可核验材料。</p></fieldset>
          <p class="form-hint">命令会重新核验全部未决任务、业务单、材料和工作项版本。</p>
          <button class="button primary small full" :disabled="busy || !service.can_reply || resolution.summary.length < 5 || !resolution.evidenceRefs.length">提交结构化办结</button>
        </form>
      </details>
      <section v-show="inspectorTab === 'progress'" class="staff-progress-list" aria-label="处理进度">
        <div class="staff-progress-heading"><strong>查看进度</strong><span>{{ service.cases.length + service.tasks.length }} 个节点</span></div>
        <article v-for="item in service.cases" :key="item.id" class="staff-progress-row">
          <span class="progress-dot" :class="item.status" />
          <div><strong>{{ label(item.action_type) }}</strong><small>{{ item.summary }}</small><span>{{ label(item.status) }} · {{ item.case_ref }}</span>
            <div v-if="!ended" class="staff-progress-actions">
              <button v-if="(item.status === 'recorded' || item.integration_mode === 'sandbox' && item.status === 'accepted') && !item.reviewer_owned" class="text-link" :disabled="busy" @click="reviewCase(item.id, item.version, 'claim')">领取</button>
              <button v-if="portal.capabilities?.cases && ['human_reviewing', 'manual_review'].includes(item.status)" class="text-link" :disabled="busy" @click="externalCase(item.id, item.version, 'submit')">提交办理</button>
              <button v-if="item.integration_mode === 'sandbox' && item.reviewer_owned && item.status === 'accepted'" class="text-link" :disabled="busy" @click="sandboxCase(item.id, item.version, 'start_fulfillment')">开始履约</button>
              <button v-if="item.integration_mode === 'sandbox' && item.reviewer_owned && item.status === 'in_progress'" class="text-link" :disabled="busy" @click="sandboxCase(item.id, item.version, 'complete')">确认完成</button>
            </div>
          </div>
        </article>
        <article v-for="task in service.tasks" :key="task.id" class="staff-progress-row">
          <span class="progress-dot" :class="task.status" />
          <div><strong>{{ task.title }}</strong><small>{{ task.detail }}</small><span>{{ label(task.status) }}</span>
            <form v-if="service.can_reply && task.kind === 'troubleshoot' && task.status === 'in_progress'" class="staff-progress-resolve" @submit.prevent="action('resolve_task', { task_id: task.id, text: note })"><input v-model="note" aria-label="排障结果说明" placeholder="填写排障结果" required><button class="button small" :disabled="busy">完成</button></form>
          </div>
        </article>
        <p v-if="!service.cases.length && !service.tasks.length" class="quiet">暂无处理节点</p>
      </section>
      <details v-show="inspectorTab === 'proof'" open><summary>证据与业务核验</summary>
        <div v-if="pendingPurchaseReview" class="purchase-review-card">
          <strong>凭证待审核 · AI 继续接待</strong>
          <p>审核操作不会接管会话。通过后系统自动恢复退换货流程；驳回或补充材料会直接通知买家。</p>
          <a v-if="service.attachments.find(item => item.id === purchaseReview?.proof_id)" :href="service.attachments.find(item => item.id === purchaseReview?.proof_id)?.url" target="_blank" rel="noopener noreferrer">查看待审核凭证 <ArrowUpRight :size="13" /></a>
        </div>
        <p v-for="item in service.staff?.evidence" :key="item.field" class="quiet">{{ item.field }} · {{ item.status }} · {{ (item.confidence_bps / 100).toFixed(0) }}% · v{{ item.version }}</p>
        <form @submit.prevent="grantOrder"><label>核验订单编号<input v-model="orderRef" required maxlength="64"></label><label>归属核验凭证<select v-model="proofId" required><option value="" disabled>选择材料</option><option v-for="a in service.attachments" :key="a.id" :value="a.id">{{ a.name }}</option></select></label><label>核验与办理说明<textarea v-model="reviewNote" required minlength="5" rows="3" /></label><p class="form-hint">办理反馈会显示给买家。</p><button class="button small full" :disabled="busy || (!pendingPurchaseReview && !service.can_reply)">确认归属并签发查询授权</button></form>
        <div v-if="pendingPurchaseReview" class="purchase-review-actions">
          <button type="button" class="button small" :disabled="busy || !proofId || reviewNote.trim().length < 5" @click="decidePurchaseReview('request_material')">要求补充材料</button>
          <button type="button" class="text-link danger" :disabled="busy || !proofId || reviewNote.trim().length < 5" @click="decidePurchaseReview('reject')">驳回此凭证</button>
        </div>
        <p class="form-hint">签发前须核实凭证与订单主体一致。后台审核无需接管会话，通过后 AI 会自动继续。</p>
      </details>
      <details v-show="inspectorTab === 'progress'"><summary>自动决策审计</summary>
        <p class="form-hint">哈希链事件 {{ service.staff?.audit.events ?? 0 }} 条；这里只展示脱敏摘要。</p>
        <p v-for="gate in service.staff?.gate_decisions" :key="gate.id" class="quiet">门控 {{ gate.risk }} · {{ gate.decision }} · {{ (gate.score_bps / 100).toFixed(0) }} / {{ (gate.threshold_bps / 100).toFixed(0) }}%</p>
        <p v-for="tool in service.staff?.tool_runs" :key="tool.id" class="quiet">工具 {{ tool.tool_id }} · {{ tool.status }} · {{ tool.duration_ms ?? 0 }} ms</p>
        <p v-for="rule in service.staff?.rule_runs" :key="rule.id" class="quiet">规则 {{ rule.policy_version }} · {{ rule.status }} · {{ rule.reason_codes.join('、') }}</p>
      </details>
      <details v-show="inspectorTab === 'progress'" v-if="standards" class="staff-standards"><summary>服务行为合同</summary>
        <p class="form-hint">{{ standards.contract.contract_id }}@{{ standards.contract.version }}</p>
        <code>SHA-256 {{ standards.contract.sha256 }}</code>
        <p class="form-hint">每条对外回复最多 {{ standards.max_questions_per_response }} 个关键问题；排障步骤无已发布来源时必须失败关闭。</p>
        <p v-for="rule in standards.rules" :key="rule.id" class="quiet"><strong>{{ rule.id }} · {{ rule.title }}</strong><br>{{ rule.summary }}</p>
      </details>
      <details v-show="inspectorTab === 'proof'"><summary>渠道购买与保修核验</summary>
        <form class="stack" @submit.prevent="verifyPurchase">
          <label>购买凭证<select v-model="proofId" required><option value="" disabled>选择材料</option><option v-for="a in service.attachments" :key="a.id" :value="a.id">{{ a.name }}</option></select></label>
          <label>确认产品 PN<input v-model="purchase.product" required></label>
          <label>购买国家代码<input v-model="purchase.country" required placeholder="US"></label>
          <label>购买商家名称<input v-model="purchase.seller_name" required></label>
          <label>已核实购买日期<input v-model="purchase.purchase_date" type="date" required></label>
          <label>来源明确的保修截止日期<input v-model="purchase.warranty_end_date" type="date"></label>
          <label>对应产品政策来源 ID<input v-model="purchase.policy_source_id"></label>
          <label>核验说明<textarea v-model="reviewNote" rows="3" required minlength="5" /></label>
          <p class="form-hint">渠道和保修分别核验；缺少日期或政策来源时继续人工复核。</p>
          <button class="button small full" :disabled="busy || (!pendingPurchaseReview && !service.can_reply)">记录购买核验</button>
        </form>
      </details>
      <section v-show="inspectorTab === 'files'" class="staff-file-list">
        <div v-if="!service.attachments.length" class="empty"><FileUp :size="24" /><p>当前会话还没有文件</p></div>
        <a v-for="file in service.attachments" :key="file.id" :href="file.url" target="_blank" rel="noopener noreferrer"><FileUp :size="16" /><span><strong>{{ file.name }}</strong><small>{{ file.mime }}</small></span><ArrowUpRight :size="14" /></a>
      </section>
      <div v-show="inspectorTab === 'progress'" class="staff-summary-heading"><div class="eyebrow">接手摘要</div><h2>处理上下文</h2></div>
      <form v-show="inspectorTab === 'progress'" @submit.prevent="saveSummary">
        <label>已确认事实<textarea v-model="facts" rows="3" maxlength="4000" :disabled="!service.can_reply || ended" placeholder="记录来源明确的事实" @input="summaryDirty = true" /></label>
        <label>已经尝试的步骤<textarea v-model="tried" rows="3" maxlength="4000" :disabled="!service.can_reply || ended" placeholder="步骤及买家的反馈" @input="summaryDirty = true" /></label>
        <label>承诺与待办<textarea v-model="promises" rows="3" maxlength="4000" :disabled="!service.can_reply || ended" placeholder="下一步由谁完成什么" @input="summaryDirty = true" /></label>
        <button class="button small full" :disabled="busy || !service.can_reply || ended || !summaryDirty">保存处理摘要</button>
      </form>
      <details v-show="inspectorTab === 'progress'" v-if="!ended"><summary>内部备注与转交</summary>
        <form @submit.prevent="saveNote"><label>内部备注<textarea v-model="note" rows="3" required :disabled="!service.can_reply" /></label><button class="button small" :disabled="busy || !service.can_reply">保存备注</button></form>
        <form class="stack" @submit.prevent="action('transfer', { target: transferTo, text: note })"><label>转交给<select v-model="transferTo" required><option value="" disabled>选择工作人员</option><option v-for="m in members.filter(m => m.id !== portal.identity?.user_id)" :key="m.id" :value="m.id">{{ m.name }}</option></select></label><p class="form-hint">请在上方备注框填写转交原因。</p><button class="button small" :disabled="busy || !service.can_reply || !note || !transferTo">转交服务</button></form>
      </details>
      <details v-show="inspectorTab === 'progress'" v-if="!ended"><summary>提出处理方案</summary><form @submit.prevent="propose"><label>方案类型<select v-model="proposal.kind"><option v-for="k in ['troubleshoot', 'repair', 'exchange', 'return', 'warranty', 'dealer']" :key="k" :value="k">{{ label(k) }}</option></select></label><label>方案名称<input v-model="proposal.title" required minlength="2" maxlength="120"></label><label>具体步骤与条件<textarea v-model="proposal.detail" required minlength="5" rows="5" maxlength="4000" /></label><p class="form-hint">买家确认后开始；外部业务保持待办理。</p><button class="button primary small full" :disabled="busy || !service.can_reply">发送方案给买家</button></form></details>
    </aside>
  </section>
  <div v-else-if="error" class="empty"><h2>无法读取这项服务</h2><p role="alert">{{ error }}</p><button class="button" @click="refresh">重新读取</button></div>
  <section v-else class="service-loading-shell" aria-labelledby="service-loading-title" aria-busy="true">
    <div class="service-loading-main">
      <header class="service-loading-header">
        <RouterLink :to="staff ? '/agent' : '/support/services'" class="detail-back" :aria-label="staff ? '返回服务队列' : '返回我的服务'"><ArrowLeft :size="17" /></RouterLink>
        <div><span>迹序 AI Support</span><strong>服务工作区</strong></div>
        <span class="service-loading-status"><LoaderCircle class="spin" :size="14" /> 正在同步</span>
      </header>
      <div class="service-loading-content">
        <div class="service-loading-card" role="status" aria-live="polite">
          <span class="service-loading-mark" aria-hidden="true"><LoaderCircle class="spin" :size="25" /></span>
          <div class="eyebrow">服务已建立</div>
          <h1 id="service-loading-title">{{ loadingTitle }}</h1>
          <p>{{ loadingDescription }}</p>
          <ol class="service-loading-steps" aria-label="服务准备进度">
            <li class="done"><span><Check :size="14" /></span><div><strong>问题已记录</strong><small>内容已保存到本次服务</small></div></li>
            <li class="active"><span><LoaderCircle class="spin" :size="14" /></span><div><strong>读取服务记录</strong><small>同步状态、沟通记录与材料</small></div></li>
            <li><span>3</span><div><strong>{{ firstTurnTask ? '上传并分析材料' : '恢复处理进度' }}</strong><small>{{ firstTurnTask ? '读取完成后自动继续' : '显示最新的下一步' }}</small></div></li>
          </ol>
          <div v-if="firstTurnTask?.files.length" class="service-loading-files" aria-label="待上传材料">
            <span v-for="file in firstTurnTask.files" :key="`${file.name}-${file.lastModified}`"><FileUp :size="14" />{{ file.name }}</span>
          </div>
        </div>
      </div>
    </div>
    <aside class="service-loading-aside" aria-label="服务读取说明">
      <div class="service-loading-assistant"><span aria-hidden="true">序</span><div><strong>小序正在准备服务工作区</strong><p>页面打开后，你可以查看沟通记录、材料和实时处理进度。</p></div></div>
      <div class="service-loading-note"><ShieldCheck :size="18" /><p>仅加载本次服务的买家可见信息；内部备注、规则和审计内容不会显示。</p></div>
    </aside>
  </section>
</template>
