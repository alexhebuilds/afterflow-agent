<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import {
  ArrowLeft,
  ArrowUpRight,
  BookOpen,
  Check,
  CheckCircle2,
  Circle,
  Download,
  FileText,
  Files,
  FileUp,
  Headphones,
  LoaderCircle,
  Mic,
  Package,
  Pause,
  Play,
  Send,
  ShieldCheck,
  Square,
  ThumbsDown,
  ThumbsUp,
  Video,
  Volume2,
  X,
} from '@lucide/vue'
import DigitalHuman from './DigitalHuman.vue'
import type { DigitalHumanState } from './digital-human'
import { MAX_UPLOAD_MB, prepareImage } from './image-upload'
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
const autoSpeechEnabled = ref(localStorage.getItem(autoSpeechKey) !== 'false')
const handsFreeEnabled = ref(false)
const materialsOpen = ref(false)
const selectedRecommendationId = ref('')
const recommendationFeedback = ref<'up' | 'down' | null>(null)
const recommendationFeedbackReason = ref('')
const recommendationFeedbackOpen = ref(false)
const recommendationFeedbackLocked = ref(false)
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
const handsFreeAvailable = computed(() =>
  !props.staff
  && !!portal.capabilities?.ai
  && !!portal.capabilities?.asr
  && !!portal.capabilities?.speech)
const note = ref('')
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
const ended = computed(() => service.value?.status === 'closed')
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
    ? messages.filter(message => message.content.toLocaleLowerCase().includes(term))
    : messages
  return filtered.slice(-messageLimit.value)
})
const hasEarlierMessages = computed(() =>
  visibleMessages.value.length < (service.value?.messages.length ?? 0) && !messageQuery.value.trim())
const serviceSpeechActive = computed(() =>
  speech.status !== 'idle'
  && !!service.value?.messages.some(message => message.id === speech.activeId))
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
const terminalStates = new Set(['completed', 'rejected', 'cancelled'])
const canCloseService = computed(() => {
  if (!service.value || props.staff || ended.value || service.value.handoff) return false
  if (['pending', 'running'].includes(service.value.run?.run_status ?? '')) return false
  if (service.value.tasks.some(item => !terminalStates.has(item.status))) return false
  if (service.value.cases.some(item => !terminalStates.has(item.status))) return false
  const hasCompletedWork = service.value.tasks.some(item => item.status === 'completed')
    || service.value.cases.some(item => item.status === 'completed')
  return hasCompletedWork
    || service.value.action_card?.kind === 'satisfaction'
    || /确认.*问题.*解决|问题是否解决|可以结束/.test(service.value.next_action)
})
const recommendationCandidates = computed(() => {
  if (
    !service.value
    || ended.value
    || awaitingFirstAnalysis.value
    || ['pending', 'running'].includes(service.value.run?.run_status ?? '')
  ) return []
  const historical = new Set(service.value.messages.map(item => normalizeReply(item.content)))
  const latestBuyer = [...service.value.messages].reverse()
    .find(item => item.role === 'buyer')?.content.trim() ?? ''
  const nextAction = service.value.next_action.trim().replace(/[。！？!?]+$/, '')
  const nextActionAlreadySent = historical.has(normalizeReply(nextAction))
  const greetingOnly = /^(你好|您好|hello|hi)[!！,.，。 ]*$/i.test(latestBuyer)
  const variants: { label: string; text: string }[] = []

  if (greetingOnly) {
    variants.push(
      {
        label: '标准版',
        text: '您好，我是小序。请告诉我产品型号和遇到的现象；如果暂时不确定型号，也可以先描述问题。',
      },
      {
        label: '简洁版',
        text: '您好，请描述一下设备遇到的问题，型号暂时不确定也没关系。',
      },
    )
  } else if (service.value.handoff) {
    variants.push(
      {
        label: '标准版',
        text: '您的问题和已上传材料已经保留，工作人员会在同一项服务中继续处理；您也可以随时补充新的情况。',
      },
      {
        label: '简洁版',
        text: '已为您保留当前记录，工作人员会接着处理。',
      },
    )
  } else if (
    nextAction
    && !nextActionAlreadySent
    && !/AI 回复暂不可用|正在分析|正在理解/.test(nextAction)
  ) {
    variants.push(
      {
        label: '标准版',
        text: `当前建议是：${nextAction}。完成后请告诉我结果，我会继续协助。`,
      },
      {
        label: '简洁版',
        text: `${nextAction}，完成后请反馈结果。`,
      },
    )
  } else {
    variants.push(
      {
        label: '标准版',
        text: '我会继续跟进当前问题。请补充产品型号和具体现象，已有记录和材料会保留在这项服务中。',
      },
      {
        label: '简洁版',
        text: '请补充产品型号和具体现象，我会继续处理。',
      },
    )
  }

  return variants
    .filter((item, index, all) =>
      !historical.has(normalizeReply(item.text))
      && all.findIndex(other => normalizeReply(other.text) === normalizeReply(item.text)) === index)
    .slice(0, 3)
    .map((item, index) => ({
      ...item,
      id: `${service.value!.service_ref}:${index}:${normalizeReply(item.text)}`,
    }))
})
const selectedRecommendation = computed(() =>
  recommendationCandidates.value.find(item => item.id === selectedRecommendationId.value)
  ?? recommendationCandidates.value[0])
const recommendationTooltip = computed(() => {
  if (!selectedRecommendation.value) return '暂无AI推荐内容'
  if (recommendationFeedback.value) return '已反馈'
  return ''
})
const voiceHint = computed(() => {
  const endpoint = Number.isInteger(voice.endpointSeconds)
    ? String(voice.endpointSeconds)
    : voice.endpointSeconds.toFixed(1)
  if (voice.status === 'recording') {
    return voice.silenceRemaining
      ? `检测到停顿，约 ${voice.silenceRemaining} 秒后自动${handsFreeEnabled.value ? '发送' : '结束'}`
      : `正在录音 ${voice.recordingSeconds}s；说完后静音 ${endpoint} 秒自动${handsFreeEnabled.value ? '发送' : '结束'}`
  }
  if (voice.status === 'silence_detected') return '录音已结束，正在准备转写'
  if (voice.status === 'transcribing') return '正在转写，完成后可在输入框修改'
  if (voice.status === 'reviewing') {
    return handsFreeEnabled.value
      ? '转写已完成，正在自动发送'
      : '转写已填入输入框，请确认或修改后发送'
  }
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
const speechStatusLabel = computed(() => ({
  preparing: '正在准备朗读',
  playing: '正在朗读回复',
  paused: '朗读已暂停',
  error: '朗读未能播放',
  idle: '',
})[speech.status])
let stream: EventSource | undefined
let generation = 0
let refreshing = false
let needsRefresh = false
let messageBaselineReady = false
let pendingAutoSpeech: ServiceDetail['messages'][number] | undefined
let recommendationFeedbackTimer: ReturnType<typeof setTimeout> | undefined
let replyStreamTimer: ReturnType<typeof setInterval> | undefined
const knownMessageIds = new Set<string>()
const productChoiceRequests = new Map<string, Promise<ProductSummary | null>>()

function normalizeReply(value: string) {
  return value
    .toLocaleLowerCase()
    .replace(/[\s，。！？、,.!?；;：:“”"'‘’（）()【】\[\]]+/g, '')
}

function selectRecommendation(id: string) {
  if (selectedRecommendationId.value === id) return
  selectedRecommendationId.value = id
  recommendationFeedback.value = null
  recommendationFeedbackReason.value = ''
  recommendationFeedbackOpen.value = false
}

function submitRecommendationFeedback(sentiment: 'up' | 'down', reason = '') {
  const candidate = selectedRecommendation.value
  if (!candidate || recommendationFeedbackLocked.value) return
  recommendationFeedback.value = sentiment
  recommendationFeedbackReason.value = reason
  recommendationFeedbackOpen.value = false
  recommendationFeedbackLocked.value = true
  const storageKey = 'traceweave:recommendation-feedback'
  try {
    const current = JSON.parse(localStorage.getItem(storageKey) || '[]') as unknown[]
    localStorage.setItem(storageKey, JSON.stringify([
      ...current.slice(-49),
      {
        service_ref: props.serviceRef,
        candidate_id: candidate.id,
        candidate: candidate.text,
        sentiment,
        reason: reason || null,
        at: new Date().toISOString(),
      },
    ]))
  } catch {
    // Feedback remains visible for this page even if browser storage is unavailable.
  }
  portal.notify('已记录对当前推荐回复的反馈')
  clearTimeout(recommendationFeedbackTimer)
  recommendationFeedbackTimer = setTimeout(() => {
    recommendationFeedbackLocked.value = false
  }, 900)
}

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
  handsFreeEnabled.value = false
  materialsOpen.value = false
  selectedRecommendationId.value = ''
  recommendationFeedback.value = null
  recommendationFeedbackReason.value = ''
  recommendationFeedbackOpen.value = false
  recommendationFeedbackLocked.value = false
  speech.stop()
  voice.cancel()
  generation++; stream?.close(); service.value = undefined; error.value = ''; draft.value = ''
  summaryDirty.value = false; note.value = ''; messageLimit.value = 30; messageQuery.value = ''
  pendingAttachmentRefs.value = []; useImages.value = false; uploadStatus.value = ''
  productChoices.value = {}; failedProductImages.value = []; failedCitationImages.value = []
  serviceProduct.value = null
  purchase.value = { ...purchase.value, product: '' }
  dealerCardId.value = ''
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
watch(recommendationCandidates, candidates => {
  if (!candidates.some(item => item.id === selectedRecommendationId.value)) {
    selectedRecommendationId.value = candidates[0]?.id ?? ''
    recommendationFeedback.value = null
    recommendationFeedbackReason.value = ''
    recommendationFeedbackOpen.value = false
  }
}, { immediate: true })
watch(() => voice.status, async status => {
  if (
    handsFreeEnabled.value
    && (status === 'error' || (status === 'idle' && !!voice.error))
  ) {
    handsFreeEnabled.value = false
    return
  }
  if (props.staff || status !== 'reviewing' || !voice.draftText.trim()) return
  draft.value = voice.draftText.trim()
  if (handsFreeEnabled.value) {
    await nextTick()
    if (voice.status === 'reviewing' && draft.value.trim() === voice.draftText.trim()) {
      void send()
    }
    return
  }
  document.querySelector<HTMLTextAreaElement>(`#reply-${props.serviceRef}`)?.focus()
})
watch(() => speech.status, (status, previous) => {
  if (!handsFreeEnabled.value) return
  if (status === 'error') {
    handsFreeEnabled.value = false
    voice.cancel()
    portal.notify('连续语音已暂停，请检查语音服务后重试')
    return
  }
  if (
    status === 'idle'
    && ['preparing', 'playing', 'paused'].includes(previous)
    && service.value?.can_reply
    && !ended.value
  ) {
    window.setTimeout(() => {
      if (
        handsFreeEnabled.value
        && voice.status === 'idle'
        && speech.status === 'idle'
        && !busy.value
      ) {
        void voice.startRecording({ endpointSilenceMs: 1_200 })
      }
    }, 200)
  }
})
onBeforeUnmount(() => {
  generation++
  stream?.close()
  speech.stop()
  voice.cancel()
  clearTimeout(recommendationFeedbackTimer)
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
  if (submitted) materialValue.value = ''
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
  await run('satisfaction', { expected_version: service.value!.version, score,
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
function messageSpeechParts(message: ServiceDetail['messages'][number]) {
  if (speech.activeId !== message.id || !speech.activeText) {
    return [{ text: message.content, active: false }]
  }
  const offset = message.content.indexOf(speech.activeText)
  if (offset < 0) return [{ text: message.content, active: false }]
  return [
    { text: message.content.slice(0, offset), active: false },
    { text: speech.activeText, active: true },
    { text: message.content.slice(offset + speech.activeText.length), active: false },
  ].filter(part => part.text)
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
  void voice.startRecording({
    endpointSilenceMs: handsFreeEnabled.value ? 1_200 : 3_000,
  })
}
function toggleHandsFree() {
  if (!handsFreeEnabled.value) {
    voice.cancel()
    speech.stop()
    return
  }
  if (!handsFreeAvailable.value) {
    handsFreeEnabled.value = false
    portal.notify('连续语音需要同时启用 AI、语音识别和云端朗读')
    return
  }
  autoSpeechEnabled.value = true
  speech.stop()
  voice.cancel()
  portal.notify('连续语音已开启，说完停顿约 1.2 秒后会自动发送')
  void voice.startRecording({ endpointSilenceMs: 1_200 })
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
function toggleSpeech(message: ServiceDetail['messages'][number]) {
  if (speech.activeId === message.id) {
    if (speech.status === 'playing') { speech.pause(); return }
    if (speech.status === 'paused') { void speech.resume(); return }
    if (speech.status === 'preparing') { speech.stop(); return }
  }
  void speech.speakMessage(message.id, message.content, !!portal.capabilities?.speech)
}
</script>

<template>
  <section v-if="service" class="service-panel" :class="{ 'staff-panel': staff }">
    <div class="service-main">
      <div class="detail-heading">
        <RouterLink v-if="!staff" to="/support/services" class="detail-back" aria-label="返回我的服务"><ArrowLeft :size="17" /></RouterLink>
        <img v-if="!staff && serviceProductImage" class="detail-product-image" :src="serviceProductImage" :alt="serviceProduct?.product_name ? `${serviceProduct.product_name} 产品图` : ''" @error="serviceProduct && markProductChoiceImageUnavailable(serviceProduct.product_id)">
        <div class="detail-title"><div class="eyebrow">{{ service.product }} / 服务记录</div><h1>{{ service.title }}</h1><p class="quiet">{{ date(service.created_at) }} 发起 · {{ date(service.updated_at) }} 更新</p></div>
        <div v-if="staff" class="detail-heading-actions"><span class="badge" :class="service.status">{{ label(service.status) }}</span></div>
      </div>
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
      <article v-if="!staff && service.action_card && service.action_card.kind !== 'satisfaction' && !ended" class="task-card action-card" :class="`action-${service.action_card.kind}`">
        <template v-if="service.action_card.kind === 'field'">
          <template v-if="service.action_card.field === 'product' && service.action_card.options?.length">
            <h3>请选择与你设备一致的产品</h3>
            <p>我们根据图片和问题描述找到了以下候选。确认产品后，会继续分析故障。</p>
            <div class="identify-cards product-choice-cards" role="group" aria-label="产品候选">
              <button
                v-for="option in service.action_card.options"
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
                v-for="option in service.action_card.options"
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
            <button v-for="option in service.action_card.options" :key="option.value" class="button small" :disabled="busy" @click="submitMaterial(String(option.value))">{{ option.label }}</button>
          </div>
          <div v-else-if="service.action_card.field === 'received'" class="button-row">
            <button class="button small" :disabled="busy" @click="submitMaterial('not_received')">尚未收到</button><button class="button small" :disabled="busy" @click="submitMaterial('received')">已经收到</button>
          </div>
          <p v-else-if="['order_access', 'diagnosis', 'order_query'].includes(service.action_card.field!)" class="quiet">可上传相关材料，并请求工作人员协助核验。</p>
          <form v-else @submit.prevent="submitMaterial()">
            <label :for="`material-${serviceRef}`">当前所需信息</label>
            <select v-if="['purchase_proof', 'fault_evidence'].includes(service.action_card.field!)" :id="`material-${serviceRef}`" v-model="materialValue" required><option value="" disabled>选择已上传材料</option><option v-for="a in service.attachments" :key="a.id" :value="a.id">{{ a.name }}</option></select>
            <input v-else :id="`material-${serviceRef}`" v-model="materialValue" required maxlength="400" :placeholder="service.action_card.field === 'address' ? '例如：上海市 ***，或已保存地址引用' : '填写当前确认信息'">
            <button class="button primary small" :disabled="busy">确认并继续</button>
          </form>
          </template>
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
      <article v-if="!staff && service.action_card?.kind === 'satisfaction' && !ended" class="task-card action-card action-satisfaction">
        <h3>服务评价</h3>
        <div class="button-row">
          <button v-for="option in service.action_card.options" :key="option.value" class="button small" :disabled="busy" @click="submitSatisfaction(Number(option.value))">{{ option.label }}</button>
        </div>
        <p class="form-hint">您的评价帮助我们改进服务质量。</p>
      </article>
      <article v-for="item in service.cases" :key="item.id" class="task-card">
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
      <details v-if="!staff && !ended && !firstTurnTransferActive" class="task-card">
        <summary>更正已提供的信息</summary>
        <form class="stack" @submit.prevent="correctMaterial">
          <label>需要更正的信息<select v-model="correctionField"><option value="product">产品型号</option><option value="order_ref">订单编号</option><option value="sn">序列号 SN</option><option value="country">购买国家</option><option value="seller">购买商家</option><option value="purchase_date">购买日期</option><option value="address">脱敏收货地址</option></select></label>
          <label>更正后的内容<input v-model="correctionValue" required maxlength="400" :placeholder="correctionField === 'product' ? '例如 T2080' : correctionField === 'address' ? '上海市 ***' : '填写确认后的信息'"></label>
          <p class="form-hint">更正后会重新核验办理条件。</p><button class="button small" :disabled="busy">保存更正</button>
        </form>
        <button class="text-link" :disabled="busy" @click="runControl('revoke-order-access')">撤回订单查询授权</button>
      </details>
      <div v-if="service.tasks.length" class="task-stack">
        <article v-for="task in service.tasks" :key="task.id" class="task-card">
          <div class="section-heading"><h3>{{ task.title }}</h3><span class="badge" :class="task.status">{{ label(task.status) }}</span></div>
          <p class="preserve">{{ task.detail }}</p><p v-if="task.resolution" class="resolution">处理结果：{{ task.resolution }}</p>
          <p v-if="!portal.capabilities?.cases && !['troubleshoot', 'usage', 'logistics', 'policy', 'complaint', 'human_request'].includes(task.kind)" class="form-hint">确认仅记录本站申请。外部售后系统未接入，尚无外部受理结果。</p>
          <div v-if="!staff && !ended && task.origin !== 'agent'" class="button-row">
            <button v-if="task.status === 'awaiting_confirmation'" class="button primary small" :disabled="busy" @click="action('confirm', { task_id: task.id })">确认此方案</button>
            <button v-if="!['completed', 'cancelled'].includes(task.status)" class="text-link" :disabled="busy" @click="action('cancel_task', { task_id: task.id })">取消方案</button>
          </div>
          <form v-if="staff && service.can_reply && task.kind === 'troubleshoot' && task.status === 'in_progress'" class="inline-form" @submit.prevent="action('resolve_task', { task_id: task.id, text: note })"><input v-model="note" aria-label="排障结果说明" placeholder="填写已核实的排障结果" required><button class="button small" :disabled="busy">记录完成</button></form>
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
      <div class="tabs detail-tabs">
        <span class="detail-tab-current">沟通记录</span>
        <span class="tooltip-anchor material-view-trigger" data-tooltip="查看材料（图片/附件）">
          <button type="button" class="icon-button" :aria-label="`查看材料（图片/附件），共 ${service.attachments.length} 份`" @click="materialsOpen = true"><Files :size="17" /><em v-if="service.attachments.length">{{ service.attachments.length }}</em></button>
        </span>
      </div>
      <div v-if="serviceSpeechActive" class="speech-player" role="status" aria-live="polite">
        <span><Volume2 :size="16" /><span><strong>{{ speechStatusLabel }}</strong><small>{{ speech.source === 'api_tts' ? '云端 TTS' : '本机朗读' }}{{ speech.segmentCount > 1 ? ` · ${speech.segmentIndex + 1}/${speech.segmentCount} 句` : '' }}{{ speech.energyAvailable ? ' · 实时音频能量' : '' }}</small></span><span v-if="speech.energyAvailable" class="speech-energy" aria-hidden="true"><i v-for="factor in [0.7, 1, 0.82, 0.58, 0.9]" :key="factor" :style="{ height: `${4 + speech.energy * 18 * factor}px` }" /></span></span>
        <div>
          <button v-if="speech.status === 'playing'" type="button" class="icon-button" aria-label="暂停朗读" title="暂停朗读" @click="speech.pause"><Pause :size="15" /></button>
          <button v-if="speech.status === 'paused'" type="button" class="icon-button" aria-label="继续朗读" title="继续朗读" @click="speech.resume"><Play :size="15" /></button>
          <button type="button" class="icon-button" aria-label="停止朗读" title="停止朗读" @click="speech.stop"><Square :size="14" /></button>
        </div>
      </div>
      <div class="conversation">
        <div class="message-tools">
          <button v-if="hasEarlierMessages" class="text-link" @click="messageLimit += 30">加载更早消息</button>
          <label v-if="staff"><span class="sr-only">查找沟通记录</span><input v-model="messageQuery" placeholder="查找沟通记录"></label>
          <template v-else>
            <label class="auto-speech-toggle" title="新回复完成后自动朗读"><input v-model="autoSpeechEnabled" type="checkbox" :disabled="handsFreeEnabled">自动朗读新回复</label>
            <label class="auto-speech-toggle hands-free-toggle" :title="handsFreeAvailable ? '停说约 1.2 秒后自动发送；回答结束后继续倾听' : '需要同时启用 AI、语音识别和云端朗读'"><input v-model="handsFreeEnabled" type="checkbox" :disabled="!handsFreeAvailable" @change="toggleHandsFree">连续语音</label>
          </template>
          <button v-if="service.messages.length > 8" class="text-link" @click="scrollToLatest">回到最新</button>
        </div>
        <ol class="messages" aria-label="沟通记录">
          <li v-for="m in visibleMessages" :key="m.id" class="message" :class="[m.role, { streaming: isStreamingMessage(m) }]">
            <div class="message-author"><strong>{{ { buyer: '买家', ai: 'AI 助手', human: '工作人员', system: '服务提示' }[m.role] }}</strong><time>{{ date(m.created_at) }}</time><button v-if="m.role !== 'buyer' && !isStreamingMessage(m)" class="icon-button" :aria-label="speech.activeId === m.id && speech.status === 'playing' ? '暂停这条回复' : speech.activeId === m.id && speech.status === 'paused' ? '继续这条回复' : speech.activeId === m.id && speech.status === 'preparing' ? '取消准备朗读' : '朗读这条回复'" :title="speech.activeId === m.id ? speechStatusLabel : '朗读这条回复'" @click="toggleSpeech(m)"><LoaderCircle v-if="speech.activeId === m.id && speech.status === 'preparing'" class="spin" :size="14" /><Pause v-else-if="speech.activeId === m.id && speech.status === 'playing'" :size="14" /><Play v-else-if="speech.activeId === m.id && speech.status === 'paused'" :size="14" /><Volume2 v-else :size="14" /></button></div>
            <p :class="{ 'speech-synced-text': speech.activeId === m.id && !!speech.activeText }" :aria-busy="isStreamingMessage(m)">
              <template v-if="isStreamingMessage(m)"><span>{{ streamingReplyText }}</span><span class="streaming-cursor" aria-hidden="true" /></template>
              <span v-for="(part, index) in messageSpeechParts(m)" v-else :key="index" :class="{ active: part.active }">{{ part.text }}</span>
            </p>
            <div v-if="messageAttachments(m).length" class="message-attachments">
              <a v-for="item in messageAttachments(m)" :key="item.id" :href="item.url" target="_blank" rel="noopener">
                <img v-if="item.mime.startsWith('image/')" :src="item.url" :alt="item.name">
                <FileUp v-else :size="14" />
                <span>{{ item.name }}</span>
              </a>
            </div>
            <details v-if="m.citations.length" class="citations">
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
        <section v-else-if="!firstTurnTransferActive && !ended && recommendationCandidates.length" class="next-action recommendation-panel" aria-labelledby="recommendation-title">
          <header>
            <div><span>AI 建议</span><h2 id="recommendation-title">推荐回复（待发送）</h2></div>
            <small>选择一条候选后可在输入区评价</small>
          </header>
          <div class="recommendation-list" role="radiogroup" aria-label="推荐回复候选">
            <article
              v-for="candidate in recommendationCandidates"
              :key="candidate.id"
              class="recommendation-option"
              :class="{ selected: selectedRecommendation?.id === candidate.id }"
              role="radio"
              :aria-checked="selectedRecommendation?.id === candidate.id"
              tabindex="0"
              @click="selectRecommendation(candidate.id)"
              @keydown.enter.prevent="selectRecommendation(candidate.id)"
              @keydown.space.prevent="selectRecommendation(candidate.id)"
            >
              <div><span>{{ candidate.label }}</span><CheckCircle2 v-if="selectedRecommendation?.id === candidate.id" :size="16" /></div>
              <p>{{ candidate.text }}</p>
            </article>
          </div>
          <div v-if="!staff" class="recommendation-actions">
            <button class="button small" :disabled="busy || service.handoff" @click="action('handoff')"><Headphones :size="16" />{{ service.handoff ? '已请求工作人员协助' : '请求工作人员协助' }}</button>
            <span class="tooltip-anchor" :data-tooltip="canCloseService ? '确认当前问题已经解决' : '完成当前处理后才能结案'">
              <button class="text-link close-service-action" :disabled="busy || !canCloseService" @click="action('close')"><Check :size="15" />确认问题已解决</button>
            </span>
          </div>
        </section>
        <section v-else-if="!firstTurnTransferActive && ended" class="next-action resolution-summary">
          <div class="eyebrow">处理结果</div>
          <h2>{{ service.next_action }}</h2>
          <RouterLink v-if="!staff" to="/support/start" class="text-link">有新问题？发起新服务 <ArrowUpRight :size="15" /></RouterLink>
        </section>
        <form v-if="!ended && !firstTurnTransferActive" class="composer" @submit.prevent="send">
          <label class="sr-only" :for="`reply-${serviceRef}`">{{ staff ? '回复买家' : '补充问题或反馈结果' }}</label>
          <textarea :id="`reply-${serviceRef}`" v-model="draft" rows="3" maxlength="8000" :disabled="(staff && !service.can_reply) || (!staff && voiceBlocksComposer)" :placeholder="staff && !service.can_reply ? '接管服务后可以回复买家' : '补充问题或反馈处理结果…'" required @focus="composerFocused = true" @blur="composerFocused = false" @keydown="composerKeydown" @paste="pasteFiles" @dragover.prevent @drop.prevent="dropFiles" />
          <label v-if="!staff && portal.capabilities?.vision && pendingVisualAttachments.length" class="check-label"><input v-model="useImages" type="checkbox"> 分析本轮新上传的图片或视频</label>
          <div class="composer-bottom">
            <span v-if="!staff" class="tooltip-anchor" data-tooltip="添加材料">
              <label class="file-button icon-button composer-tool" aria-label="添加材料"><FileUp :size="17" /><input type="file" multiple accept="image/jpeg,image/png,image/webp,application/pdf,video/mp4,video/webm" :disabled="busy" @change="upload"></label>
            </span>
            <span v-if="!staff" class="tooltip-anchor" :data-tooltip="portal.capabilities?.asr ? (voice.isRecording ? '停止录音' : '麦克风语音') : '语音识别暂不可用'">
              <button type="button" class="voice-composer-button icon-button composer-tool" :class="{ active: voice.isRecording, reviewing: voice.status === 'reviewing' }" :disabled="busy || voice.isProcessing || !service.can_reply || !portal.capabilities?.asr" :aria-label="voice.isRecording ? '停止录音' : voice.status === 'reviewing' ? '重新录制' : '语音输入'" @click="toggleVoice"><Mic :size="16" /></button>
            </span>
            <span class="tooltip-anchor" :data-tooltip="recommendationTooltip || '该推荐回复有效'">
              <button type="button" class="icon-button composer-tool recommendation-feedback" :class="{ selected: recommendationFeedback === 'up' }" :disabled="!selectedRecommendation || recommendationFeedbackLocked" aria-label="该推荐回复有效" @click="submitRecommendationFeedback('up')"><ThumbsUp :size="16" /></button>
            </span>
            <span class="tooltip-anchor feedback-menu-anchor" :data-tooltip="recommendationTooltip || '该推荐回复效果不佳'">
              <button type="button" class="icon-button composer-tool recommendation-feedback" :class="{ selected: recommendationFeedback === 'down' }" :disabled="!selectedRecommendation || recommendationFeedbackLocked" aria-label="该推荐回复效果不佳" @click="recommendationFeedbackOpen = !recommendationFeedbackOpen"><ThumbsDown :size="16" /></button>
              <div v-if="recommendationFeedbackOpen && selectedRecommendation" class="feedback-menu" role="menu" aria-label="标注推荐回复问题">
                <button v-for="reason in ['内容重复', '不匹配客户问题', '话术不合适']" :key="reason" type="button" role="menuitem" @click="submitRecommendationFeedback('down', reason)">{{ reason }}</button>
              </div>
            </span>
            <span class="quiet" :class="{ 'voice-status-text': voice.active || voice.error }">{{ voiceHint || uploadStatus || (staff ? '回复对买家可见；Enter 发送，Shift+Enter 换行' : '可粘贴或拖入材料；Enter 发送，Shift+Enter 换行') }}</span>
            <button v-if="!staff && voice.status === 'reviewing'" type="button" class="icon-button voice-cancel-button" aria-label="取消语音草稿状态" title="取消语音草稿状态" @click="voice.cancel"><X :size="14" /></button>
            <button v-if="failedUpload" type="button" class="text-link" :disabled="busy" @click="retryUpload">重试上传</button>
            <button class="button primary small" :disabled="busy || voiceBlocksComposer || !draft.trim() || !service.can_reply"><Send :size="15" />{{ voice.status === 'submitting' ? '提交中…' : '发送' }}</button>
          </div>
        </form>
      </div>
      <div v-if="ended && !staff" class="rating"><p>{{ service.rating ? `你的评价：${service.rating} / 5` : '这次服务体验如何？' }}</p><button v-for="n in 5" :key="n" class="button small" :class="{ primary: service.rating === n }" :disabled="busy" @click="action('rate', { rating: n })">{{ n }} 分</button></div>
    </div>
    <Transition name="material-drawer">
      <aside v-if="materialsOpen" class="material-drawer" aria-label="工单材料">
        <header>
          <div><span>本次服务</span><h2>材料与附件</h2><small>{{ service.attachments.length }} 份材料</small></div>
          <button type="button" class="icon-button" aria-label="关闭材料侧栏" title="关闭材料侧栏" @click="materialsOpen = false"><X :size="18" /></button>
        </header>
        <div class="material-drawer-content">
          <label v-if="!staff && !ended" class="material-drawer-upload button"><FileUp :size="16" />上传新材料<input type="file" multiple accept="image/jpeg,image/png,image/webp,application/pdf,video/mp4,video/webm" :disabled="busy" @change="upload"></label>
          <p class="material-drawer-note">支持 JPG、PNG、WebP、PDF、MP4、WebM；单个文件不超过 {{ MAX_UPLOAD_MB }} MB。</p>
          <p v-if="uploadStatus" class="upload-status" role="status">{{ uploadStatus }} <button v-if="failedUpload" class="text-link" @click="retryUpload">重试</button></p>
          <div v-if="!service.attachments.length" class="material-drawer-empty"><Files :size="28" /><strong>暂无材料</strong><span>从输入框左下角添加图片或附件</span></div>
          <article v-for="attachment in service.attachments" :key="attachment.id" class="material-preview-card">
            <a v-if="attachment.mime.startsWith('image/')" :href="attachment.url" target="_blank" rel="noopener" class="material-preview-image"><img :src="attachment.url" :alt="attachment.name"></a>
            <video v-else-if="attachment.mime.startsWith('video/')" :src="attachment.url" controls preload="metadata" :aria-label="attachment.name" />
            <a v-else :href="attachment.url" target="_blank" rel="noopener" class="material-file-preview"><FileText :size="28" /><span>打开附件预览</span></a>
            <footer><div><strong>{{ attachment.name }}</strong><small>{{ Math.ceil(attachment.size / 1024) }} KB · {{ date(attachment.created_at) }}</small></div><a :href="attachment.url" target="_blank" rel="noopener" class="icon-button" :aria-label="`打开材料：${attachment.name}`"><ArrowUpRight :size="16" /></a></footer>
          </article>
        </div>
      </aside>
    </Transition>
    <aside v-if="!materialsOpen && !staff" class="buyer-context-panel" aria-label="服务上下文">
      <DigitalHuman class="service-digital-human" variant="service" :state="digitalHumanState" :suspend-media="suspendDigitalHumanMedia" :show-caption="false" />
      <section><h2>处理事项</h2><div v-if="!service.tasks.length && !service.cases.length" class="quiet">暂无已创建的处理事项</div><article v-for="task in service.tasks" :key="task.id" class="context-task"><strong>{{ task.title }}</strong><span class="badge" :class="task.status">{{ label(task.status) }}</span></article><article v-for="item in service.cases" :key="item.id" class="context-task"><strong>{{ label(item.action_type) }}</strong><span class="badge">{{ label(item.status) }}</span></article></section>
      <section class="context-progress" aria-labelledby="context-progress-title">
        <header><h2 id="context-progress-title">查看进度</h2><small>{{ progressTimeline.length }} 个节点</small></header>
        <div class="context-progress-scroll" tabindex="0" aria-label="工单流程时间线">
          <ol class="context-progress-list">
            <li v-for="item in progressTimeline" :key="item.id" :class="item.state">
              <span class="context-progress-icon" aria-hidden="true">
                <Check v-if="item.state === 'done'" :size="11" />
                <LoaderCircle v-else-if="item.state === 'active'" :size="12" />
                <Circle v-else :size="9" />
              </span>
              <div><span>{{ item.stateLabel }}</span><time v-if="item.createdAt">{{ date(item.createdAt) }}</time><p>{{ item.detail }}</p></div>
            </li>
          </ol>
        </div>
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
    </aside>
    <aside v-if="!materialsOpen && staff" class="staff-inspector">
      <details v-if="service.staff?.handoff_package" open><summary>人工交接包与 SLA</summary>
        <p><strong>{{ service.staff.handoff_package.reason }}</strong></p>
        <p class="quiet">交接包 v{{ service.staff.handoff_package.version }} · 优先级 {{ service.staff.handoff_package.priority }} · 证据 v{{ service.staff.handoff_package.evidence_version }}</p>
        <p v-if="service.staff.handoff_sla" class="quiet">首响应截止 {{ date(service.staff.handoff_sla.first_response_due_at) }} · 解决截止 {{ date(service.staff.handoff_sla.resolution_due_at) }}<template v-if="service.staff.handoff_sla.first_responded_at"> · 已于 {{ date(service.staff.handoff_sla.first_responded_at) }} 首响</template></p>
        <p v-for="item in service.staff.handoff_package.pending_tasks" :key="item.id" class="quiet">待办 {{ label(item.kind) }} · {{ label(item.status) }}<template v-if="item.missing_fields.length"> · 缺 {{ item.missing_fields.join('、') }}</template></p>
        <p v-if="!service.staff.handoff_package.pending_tasks.length" class="quiet">没有未决 Agent 任务</p>
      </details>
      <details open><summary>证据与业务核验</summary>
        <p v-for="item in service.staff?.evidence" :key="item.field" class="quiet">{{ item.field }} · {{ item.status }} · {{ (item.confidence_bps / 100).toFixed(0) }}% · v{{ item.version }}</p>
        <form @submit.prevent="grantOrder"><label>核验订单编号<input v-model="orderRef" required maxlength="64"></label><label>归属核验凭证<select v-model="proofId" required><option value="" disabled>选择材料</option><option v-for="a in service.attachments" :key="a.id" :value="a.id">{{ a.name }}</option></select></label><label>核验与办理说明<textarea v-model="reviewNote" required minlength="5" rows="3" /></label><p class="form-hint">办理反馈会显示给买家。</p><button class="button small full" :disabled="busy || !service.can_reply">确认归属并签发查询授权</button></form>
        <p class="form-hint">签发前须核实凭证与订单主体一致。完成后明确交还 AI 继续。</p>
      </details>
      <details><summary>自动决策审计</summary>
        <p class="form-hint">哈希链事件 {{ service.staff?.audit.events ?? 0 }} 条；这里只展示脱敏摘要。</p>
        <p v-for="gate in service.staff?.gate_decisions" :key="gate.id" class="quiet">门控 {{ gate.risk }} · {{ gate.decision }} · {{ (gate.score_bps / 100).toFixed(0) }} / {{ (gate.threshold_bps / 100).toFixed(0) }}%</p>
        <p v-for="tool in service.staff?.tool_runs" :key="tool.id" class="quiet">工具 {{ tool.tool_id }} · {{ tool.status }} · {{ tool.duration_ms ?? 0 }} ms</p>
        <p v-for="rule in service.staff?.rule_runs" :key="rule.id" class="quiet">规则 {{ rule.policy_version }} · {{ rule.status }} · {{ rule.reason_codes.join('、') }}</p>
      </details>
      <details v-if="standards" class="staff-standards"><summary>服务行为合同</summary>
        <p class="form-hint">{{ standards.contract.contract_id }}@{{ standards.contract.version }}</p>
        <code>SHA-256 {{ standards.contract.sha256 }}</code>
        <p class="form-hint">每条对外回复最多 {{ standards.max_questions_per_response }} 个关键问题；排障步骤无已发布来源时必须失败关闭。</p>
        <p v-for="rule in standards.rules" :key="rule.id" class="quiet"><strong>{{ rule.id }} · {{ rule.title }}</strong><br>{{ rule.summary }}</p>
      </details>
      <details><summary>渠道购买与保修核验</summary>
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
          <button class="button small full" :disabled="busy || !service.can_reply">记录购买核验</button>
        </form>
      </details>
      <div class="eyebrow">接手摘要</div><h2>处理上下文</h2>
      <form @submit.prevent="saveSummary">
        <label>已确认事实<textarea v-model="facts" rows="3" maxlength="4000" :disabled="!service.can_reply || ended" placeholder="记录来源明确的事实" @input="summaryDirty = true" /></label>
        <label>已经尝试的步骤<textarea v-model="tried" rows="3" maxlength="4000" :disabled="!service.can_reply || ended" placeholder="步骤及买家的反馈" @input="summaryDirty = true" /></label>
        <label>承诺与待办<textarea v-model="promises" rows="3" maxlength="4000" :disabled="!service.can_reply || ended" placeholder="下一步由谁完成什么" @input="summaryDirty = true" /></label>
        <button class="button small full" :disabled="busy || !service.can_reply || ended || !summaryDirty">保存处理摘要</button>
      </form>
      <details v-if="!ended"><summary>内部备注与转交</summary>
        <form @submit.prevent="saveNote"><label>内部备注<textarea v-model="note" rows="3" required :disabled="!service.can_reply" /></label><button class="button small" :disabled="busy || !service.can_reply">保存备注</button></form>
        <form class="stack" @submit.prevent="action('transfer', { target: transferTo, text: note })"><label>转交给<select v-model="transferTo" required><option value="" disabled>选择工作人员</option><option v-for="m in members.filter(m => m.id !== portal.identity?.user_id)" :key="m.id" :value="m.id">{{ m.name }}</option></select></label><p class="form-hint">请在上方备注框填写转交原因。</p><button class="button small" :disabled="busy || !service.can_reply || !note || !transferTo">转交服务</button></form>
      </details>
      <details v-if="!ended"><summary>提出处理方案</summary><form @submit.prevent="propose"><label>方案类型<select v-model="proposal.kind"><option v-for="k in ['troubleshoot', 'repair', 'exchange', 'return', 'warranty', 'dealer']" :key="k" :value="k">{{ label(k) }}</option></select></label><label>方案名称<input v-model="proposal.title" required minlength="2" maxlength="120"></label><label>具体步骤与条件<textarea v-model="proposal.detail" required minlength="5" rows="5" maxlength="4000" /></label><p class="form-hint">买家确认后开始；外部业务保持待办理。</p><button class="button primary small full" :disabled="busy || !service.can_reply">发送方案给买家</button></form></details>
    </aside>
  </section>
  <div v-else-if="error" class="empty"><h2>无法读取这项服务</h2><p role="alert">{{ error }}</p><button class="button" @click="refresh">重新读取</button></div>
  <section v-else class="service-loading-shell" aria-labelledby="service-loading-title" aria-busy="true">
    <div class="service-loading-main">
      <header class="service-loading-header">
        <RouterLink to="/support/services" class="detail-back" aria-label="返回我的服务"><ArrowLeft :size="17" /></RouterLink>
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
