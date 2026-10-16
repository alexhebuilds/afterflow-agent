<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import {
  ArrowRight,
  BookOpen,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Headphones,
  ImagePlus,
  Mic,
  Package,
  PackageSearch,
  Plus,
  ReceiptText,
  Search,
  ShieldCheck,
  Sparkles,
  X,
} from '@lucide/vue'
import DigitalHuman from './DigitalHuman.vue'
import type { DigitalHumanState } from './digital-human'
import { MAX_UPLOAD_BYTES, MAX_UPLOAD_MB, prepareImage } from './image-upload'
import { useSpeech } from './speech'
import { ApiError, api, usePortal } from './store'
import { date, label, type ProductIdentification, type ServiceDetail } from './types'
import { useVoice } from './voice'
const portal = usePortal()
const speech = useSpeech()
const voice = useVoice()
const route = useRoute()
const router = useRouter()
const draft = ref('')
const productId = ref('')
const busy = ref(false)
const loading = ref(true)
const error = ref('')
const filter = ref('all')
const serviceSort = ref('updated')
const servicePage = ref(1)
const servicePageSize = 10
const serviceQuery = ref('')
const pendingFiles = ref<File[]>([])
const pendingPreviewUrls = ref<string[]>([])
const identifyState = ref<'idle' | 'running' | 'done' | 'failed'>('idle')
const identifyResult = ref<ProductIdentification | null>(null)
const stagedUploads = ref<ProductIdentification['uploads']>([])
const identifySupplement = ref('')
const selectedProductId = ref('')
const preparingFiles = ref(false)
const submitStage = ref<'idle' | 'creating' | 'uploading' | 'starting'>('idle')
let identifySeq = 0
const composerFocused = ref(false)
const draftKey = 'traceweave:new-service-draft'
const list = computed(() => route.path === '/support/services')
const visible = computed(() => {
  const term = serviceQuery.value.trim().toLocaleLowerCase()
  const rows = portal.services.filter(service => {
    const matchesFilter = filter.value === 'all'
      || (filter.value === 'closed' ? service.status === 'closed'
        : filter.value === 'waiting_user' ? service.status === 'waiting_user'
          : service.status !== 'closed')
    const matchesQuery = !term
      || `${service.title} ${service.product} ${service.service_ref}`.toLocaleLowerCase().includes(term)
    return matchesFilter && matchesQuery
  })
  return rows.sort((left, right) => serviceSort.value === 'created'
    ? Date.parse(right.created_at) - Date.parse(left.created_at)
    : serviceSort.value === 'attention'
      ? Number(right.status === 'waiting_user') - Number(left.status === 'waiting_user')
        || Date.parse(right.updated_at) - Date.parse(left.updated_at)
      : Date.parse(right.updated_at) - Date.parse(left.updated_at))
})
const servicePages = computed(() => Math.max(1, Math.ceil(visible.value.length / servicePageSize)))
const pagedServices = computed(() => {
  const start = (servicePage.value - 1) * servicePageSize
  return visible.value.slice(start, start + servicePageSize)
})
const needsAction = computed(() => portal.services.filter(s => s.status === 'waiting_user').length)
const latest = computed(() => portal.services[0])
const priorityService = computed(() =>
  portal.services.find(service => service.status === 'waiting_user')
  ?? portal.services.find(service => service.status !== 'closed')
  ?? latest.value)
const digitalHumanState = computed<Exclude<DigitalHumanState, 'welcome'>>(() => {
  if (voice.isRecording) return 'listening'
  if (voice.isProcessing || busy.value) return 'thinking'
  return composerFocused.value ? 'listening' : 'idle'
})
const submitLabel = computed(() => {
  if (preparingFiles.value) return '正在优化图片…'
  if (identifyState.value === 'running') return '正在识别图片…'
  if (submitStage.value === 'creating') return '正在创建服务…'
  if (submitStage.value === 'uploading') return '正在保存材料…'
  if (submitStage.value === 'starting') return '正在启动分析…'
  if (busy.value || voice.status === 'submitting') return '正在保存…'
  return '开始处理'
})
const traceSteps = computed(() => latest.value
  ? [
      { title: '已记录', detail: date(latest.value.created_at), state: 'done' },
      { title: latest.value.status === 'closed' ? '处理已完成' : label(latest.value.status), detail: latest.value.next_action, state: latest.value.status === 'closed' ? 'done' : 'active' },
      { title: '服务已结束', detail: latest.value.status === 'closed' ? '记录可随时查询' : '尚未结束', state: latest.value.status === 'closed' ? 'done' : '' },
    ]
  : [
      { title: '已记录', detail: '记录你的问题描述', state: 'done' },
      { title: '处理中', detail: '等待下一步处理', state: 'active' },
      { title: '服务已结束', detail: '完成后记录保持可查', state: '' },
    ])
const serviceProgress = (status: string) => ({
  waiting_user: '上一处理步骤已完成，正在等待你补充信息或确认结果',
  waiting_human: '服务已进入工作人员队列，已有记录与材料会一并交接',
  waiting_external: '办理信息已登记，正在等待外部处理结果',
  closed: '本项服务已结束，沟通记录和处理结果仍可随时查看',
  in_progress: '服务正在按已确认的信息继续处理',
})[status] ?? '问题描述已登记，系统正在确认下一步处理方式'
async function load() {
  loading.value = true; error.value = ''
  try { await portal.loadServices() } catch (e) { error.value = (e as Error).message }
  finally { loading.value = false }
}
onMounted(() => {
  productId.value = typeof route.query.product_id === 'string'
    ? route.query.product_id.slice(0, 160)
    : ''
  if (typeof route.query.issue === 'string') draft.value = route.query.issue.slice(0, 8000)
  else draft.value = sessionStorage.getItem(draftKey)?.slice(0, 8000) ?? ''
  void load()
})
onBeforeUnmount(() => pendingPreviewUrls.value.forEach(url => URL.revokeObjectURL(url)))
watch(draft, value => {
  if (value.trim()) sessionStorage.setItem(draftKey, value)
  else sessionStorage.removeItem(draftKey)
})
watch([filter, serviceQuery, serviceSort], () => { servicePage.value = 1 })
async function create(): Promise<boolean> {
  const described = draft.value.trim().length >= 2
  // 纯图片提交时补默认描述，满足后端 content 最少 2 字符；图片会经 use_images 交给 AI 分析
  const content = draft.value.trim() || '我上传了图片，请帮我分析设备的问题。'
  if (busy.value || preparingFiles.value || identifyState.value === 'running' || voice.isRecording || voice.isProcessing || (!described && !pendingFiles.value.length)) {
    return false
  }
  const voiceDraft = voice.status === 'reviewing'
  if (voiceDraft) voice.confirm()
  busy.value = true; error.value = ''
  try {
    // Selecting a file only prepares a local preview. Product identification is
    // part of the explicitly started workflow and must never run before this click.
    if (pendingFiles.value.length && identifyState.value !== 'done') {
      await runIdentify(draft.value.trim())
    }
    submitStage.value = 'creating'
    let service = await api<ServiceDetail>('/services', 'POST', {
      content,
      product_id: selectedProductId.value || productId.value || null,
      defer_analysis: true,
    })
    const attachmentRefs: string[] = []
    submitStage.value = pendingFiles.value.length ? 'uploading' : 'starting'
    const reusable = stagedUploads.value.length === pendingFiles.value.length
    for (const [index, file] of pendingFiles.value.entries()) {
      try {
        const known = new Set(service.attachments.map(item => item.id))
        if (reusable) {
          service = await api<ServiceDetail>(
            `/services/${service.service_ref}/attachments/staged`,
            'POST',
            { token: stagedUploads.value[index].token },
          )
        } else {
          const form = new FormData()
          form.set('file', file)
          service = await api<ServiceDetail>(
            `/services/${service.service_ref}/attachments`,
            'POST',
            form,
          )
        }
        const uploaded = service.attachments.find(item => !known.has(item.id))
        if (uploaded) attachmentRefs.push(uploaded.id)
      }
      catch (e) {
        // 暂存恰好过期时才回退为直接上传；其他错误保持停止，避免重复附件。
        if (reusable && e instanceof ApiError && e.status === 404) {
          const form = new FormData()
          form.set('file', file)
          const known = new Set(service.attachments.map(item => item.id))
          service = await api<ServiceDetail>(
            `/services/${service.service_ref}/attachments`,
            'POST',
            form,
          )
          const uploaded = service.attachments.find(item => !known.has(item.id))
          if (uploaded) attachmentRefs.push(uploaded.id)
          continue
        }
        throw new Error(`${file.name} 上传失败，分析尚未开始：${(e as Error).message}`)
      }
    }
    submitStage.value = 'starting'
    service = await api<ServiceDetail>(
      `/services/${service.service_ref}/start-analysis`,
      'POST',
      {
        expected_version: service.version,
        message_id: service.messages.find(item => item.role === 'buyer')!.id,
        attachment_refs: attachmentRefs,
        use_images: !!portal.capabilities?.vision && attachmentRefs.length > 0,
      },
    )
    draft.value = ''
    sessionStorage.removeItem(draftKey)
    pendingPreviewUrls.value.forEach(url => URL.revokeObjectURL(url))
    pendingPreviewUrls.value = []
    pendingFiles.value = []
    stagedUploads.value = []
    if (voiceDraft) voice.cancel()
    await router.push(`/support/services/${service.service_ref}`)
    return true
  } catch (e) {
    error.value = (e as Error).message
    if (voiceDraft) voice.submissionFailed()
    return false
  }
  finally { busy.value = false; submitStage.value = 'idle' }
}
async function claim() {
  try { await portal.claim() } catch (e) { portal.notify((e as Error).message) }
}
function presetIssue(value: string) {
  voice.cancel()
  draft.value = value
  const input = document.querySelector<HTMLTextAreaElement>('#new-question')
  input?.focus()
  input?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}
function focusIssue() {
  const input = document.querySelector<HTMLTextAreaElement>('#new-question')
  input?.focus()
  input?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}
async function runIdentify(supplement = '') {
  if (!pendingFiles.value.length) {
    identifyState.value = 'idle'; identifyResult.value = null; stagedUploads.value = []; selectedProductId.value = ''
    return
  }
  const seq = ++identifySeq
  identifyState.value = 'running'; identifyResult.value = null; selectedProductId.value = ''
  try {
    const form = new FormData()
    const reusable = stagedUploads.value.length === pendingFiles.value.length
    if (reusable) {
      for (const upload of stagedUploads.value) form.append('upload_tokens', upload.token)
    } else {
      for (const file of pendingFiles.value) form.append('files', file)
    }
    form.append('extra_text', supplement)
    const result = await api<ProductIdentification>('/products/identify', 'POST', form)
    if (seq !== identifySeq) return
    identifyResult.value = result
    stagedUploads.value = result.uploads
    identifyState.value = 'done'
    selectedProductId.value = result.status === 'auto' && result.candidates.length
      ? result.candidates[0].product_id
      : ''
  }
  catch {
    if (seq !== identifySeq) return
    identifyState.value = 'failed'
  }
}
async function reidentify() {
  await runIdentify(
    [draft.value.trim(), identifySupplement.value.trim()].filter(Boolean).join('\n'),
  )
}
async function chooseFiles(event: Event) {
  const input = event.target as HTMLInputElement
  const allowed = new Set(['image/jpeg', 'image/png', 'image/webp'])
  const allowedExtensions = new Set(['jpg', 'jpeg', 'png', 'webp'])
  const selected = Array.from(input.files ?? []).slice(0, 4)
  const unsupported = selected.find(file => {
    // 部分浏览器或文件管理器不上报、或错报 MIME，扩展名命中同样放行，真实格式由后端按内容校验
    const extension = file.name.split('.').pop()?.toLowerCase() ?? ''
    return !allowed.has(file.type) && !allowedExtensions.has(extension)
  })
  if (unsupported) {
    portal.notify(`${unsupported.name} 不是支持的图片格式（仅支持 JPG、PNG、WebP）`)
    input.value = ''
    return
  }
  preparingFiles.value = true
  identifySeq++
  identifyState.value = 'idle'
  stagedUploads.value = []
  identifyResult.value = null
  selectedProductId.value = ''
  let prepared: File[]
  try {
    prepared = await Promise.all(selected.map(prepareImage))
  } finally {
    preparingFiles.value = false
  }
  const tooLarge = prepared.find(file => file.size > MAX_UPLOAD_BYTES)
  if (tooLarge) {
    portal.notify(`${tooLarge.name} 超过 ${MAX_UPLOAD_MB} MB，请压缩后再上传`)
    input.value = ''
    return
  }
  if (prepared.some((file, index) => file !== selected[index])) {
    portal.notify('图片已自动优化后加入待上传列表')
  }
  pendingPreviewUrls.value.forEach(url => URL.revokeObjectURL(url))
  pendingFiles.value = prepared
  pendingPreviewUrls.value = prepared.map(file => URL.createObjectURL(file))
}
function removePending(index: number) {
  URL.revokeObjectURL(pendingPreviewUrls.value[index])
  pendingFiles.value.splice(index, 1)
  pendingPreviewUrls.value.splice(index, 1)
  identifySeq++
  identifyState.value = 'idle'
  identifyResult.value = null
  stagedUploads.value = []
  selectedProductId.value = ''
}
function toggleVoice() {
  if (voice.isRecording) { voice.stopRecording(); return }
  if (voice.isProcessing) return
  speech.stop()
  void voice.startRecording()
}
watch(() => voice.status, status => {
  if (status === 'reviewing' && voice.draftText.trim()) {
    draft.value = voice.draftText.trim()
    focusIssue()
  }
})
onBeforeUnmount(() => voice.cancel())
</script>

<template>
  <div class="page home-page">
    <div v-if="portal.identity?.claim_available" class="banner">
      <div><strong>继续访客期间的服务</strong><p>将此浏览器的访客记录绑定到当前账号，方便下次查阅。</p></div>
      <button class="button" @click="claim">绑定我的服务</button>
    </div>
    <section v-if="!list" class="pixso-home-grid">
      <div class="home-primary">
        <RouterLink v-if="route.path === '/' && priorityService" :to="`/support/services/${priorityService.service_ref}`" class="home-priority-service">
          <span><small>{{ priorityService.status === 'waiting_user' ? '需要你处理' : priorityService.status === 'closed' ? '最近完成' : '继续服务' }}</small><strong>{{ priorityService.title }}</strong><em>{{ priorityService.next_action }}</em></span>
          <ArrowRight :size="18" />
        </RouterLink>
        <div class="support-pill"><Sparkles :size="13" /> 迹序 AI Support · 智能售后支持</div>
        <h1>让每一次售后求助，都有清晰的下一步。</h1>
        <p class="home-intro">描述你遇到的问题，迹序会陪你一步步确认产品、排查故障、核验订单与质保，并在需要时转接人工客服。</p>
        <form class="issue-composer" @submit.prevent="create">
          <label class="sr-only" for="new-question">设备遇到了什么情况？</label>
          <textarea id="new-question" v-model="draft" rows="3" maxlength="8000" :minlength="pendingFiles.length ? 0 : 2" :required="!pendingFiles.length" placeholder="描述你遇到的问题，例如：扫地机器人 S1 Pro 充不上电，指示灯闪烁。也可只上传图片，由 AI 分析。" :disabled="portal.identity?.role === 'seller'" @focus="composerFocused = true" @blur="composerFocused = false" />
          <div v-if="pendingFiles.length" class="issue-previews" aria-label="待上传图片">
            <figure v-for="(file, index) in pendingFiles" :key="`${file.name}-${file.lastModified}`">
              <img :src="pendingPreviewUrls[index]" :alt="file.name">
              <button type="button" :aria-label="`移除 ${file.name}`" @click="removePending(index)"><X :size="14" /></button>
              <figcaption>{{ file.name }}</figcaption>
            </figure>
          </div>
          <div v-if="identifyState !== 'idle'" class="identify-panel">
            <p v-if="identifyState === 'running'" class="identify-status" role="status"><PackageSearch :size="14" /> 正在根据图片识别产品…</p>
            <p v-else-if="identifyState === 'failed'" class="identify-status" role="status"><CircleAlert :size="14" /> 图片识别暂不可用，可补充型号信息后重试。</p>
            <template v-else-if="identifyResult">
              <p class="identify-status" role="status">
                <PackageSearch :size="14" />
                {{ identifyResult.status === 'auto' ? '已识别产品（可点击更换）：' : '请选择你的产品：' }}
              </p>
              <div v-if="identifyResult.candidates.length" class="identify-cards">
                <button
                  v-for="candidate in identifyResult.candidates"
                  :key="candidate.product_id"
                  type="button"
                  class="identify-card"
                  :class="{ selected: candidate.product_id === selectedProductId }"
                  @click="selectedProductId = candidate.product_id === selectedProductId ? '' : candidate.product_id"
                >
                  <img :src="`/api/v1/products/${candidate.product_id}/image`" :alt="candidate.name" loading="lazy">
                  <span class="identify-card-body">
                    <strong>{{ candidate.name }}</strong>
                    <small>{{ candidate.model }}{{ candidate.category ? ` · ${candidate.category}` : '' }}</small>
                    <em>匹配度 {{ Math.round(candidate.confidence_bps / 100) }}%</em>
                  </span>
                  <Check v-if="candidate.product_id === selectedProductId" :size="16" class="identify-check" />
                </button>
              </div>
              <p v-else class="identify-status">未能从图片中识别出产品，请在下方补充型号信息。</p>
              <div class="identify-supplement">
                <input v-model="identifySupplement" maxlength="200" placeholder="补充型号或其他信息，如 T8140、eufyCam 2 Pro" @keydown.enter.prevent="reidentify">
                <button type="button" class="button small" :disabled="!identifySupplement.trim()" @click="reidentify">重新识别</button>
              </div>
            </template>
          </div>
          <div class="issue-actions">
            <label class="issue-upload"><ImagePlus :size="14" /> 添加图片<span v-if="pendingFiles.length"> · {{ pendingFiles.length }}</span><input type="file" accept="image/jpeg,image/png,image/webp" multiple :disabled="busy || preparingFiles || identifyState === 'running' || portal.identity?.role === 'seller'" @change="chooseFiles"></label>
            <button
              type="button"
              class="issue-muted"
              :class="{ active: voice.isRecording, transcribing: voice.isProcessing, reviewing: voice.status === 'reviewing' }"
              :disabled="busy || voice.isProcessing || portal.identity?.role === 'seller' || !portal.capabilities?.asr"
              :title="voice.isRecording ? `点击停止；说话后静音 ${voice.silenceRemaining || 3} 秒会自动结束` : voice.status === 'reviewing' ? '重新录制' : '开始语音输入'"
              @click="toggleVoice"
            >
              <template v-if="voice.isRecording">
                <span class="recording-dot" /><Mic :size="14" /> 正在录音
                <small>{{ voice.recordingSeconds }}s</small>
              </template>
              <template v-else-if="voice.status === 'transcribing'">
                <Mic :size="14" /> 转写中...
              </template>
              <template v-else-if="voice.status === 'silence_detected'">
                <Mic :size="14" /> 正在结束...
              </template>
              <template v-else-if="voice.status === 'reviewing'">
                <Mic :size="14" /> 重新录制
              </template>
              <template v-else>
                <Mic :size="14" /> 语音输入
                <small v-if="!portal.capabilities?.asr">（暂不可用）</small>
              </template>
            </button>
            <button class="button primary" :disabled="busy || preparingFiles || identifyState === 'running' || voice.isRecording || voice.isProcessing || (draft.trim().length < 2 && !pendingFiles.length) || portal.identity?.role === 'seller'">{{ submitLabel }}</button>
          </div>
          <p v-if="voice.status === 'reviewing'" class="voice-review" role="status"><Check :size="14" />转写已填入输入框，请确认或修改后再开始处理。<button type="button" class="icon-button" aria-label="取消语音草稿状态" title="取消语音草稿状态" @click="voice.cancel"><X :size="13" /></button></p>
          <p v-else-if="voice.error" class="error" role="alert">{{ voice.error }}</p>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
          <p v-if="portal.identity?.role === 'seller'" class="form-hint">你正在使用工作人员账号，请进入服务处理工作台。</p>
        </form>
        <DigitalHuman class="mobile-digital-human" :state="digitalHumanState" @focus="focusIssue" />
        <div class="common-issues">
          <span>常见问题</span>
          <div>
            <button type="button" @click="presetIssue('扫地机器人 S1 Pro 充不上电，指示灯闪烁')"><Sparkles :size="13" /> 扫地机器人充不上电，指示灯闪烁</button>
            <button type="button" @click="presetIssue('扫地机器人 S1 Pro 清洁后无法回充')">扫地机器人清洁后无法回充</button>
            <button type="button" @click="presetIssue('怎么确认订单还在质保期内')"><ShieldCheck :size="13" /> 怎么确认订单还在质保期内</button>
          </div>
        </div>
        <div class="home-shortcuts" aria-label="自助服务">
          <RouterLink to="/support/products"><Package :size="21" /><h2>产品目录</h2><p>按品类查找型号与资料</p></RouterLink>
          <RouterLink to="/support/search"><BookOpen :size="21" /><h2>说明书与支持文章</h2><p>官方资料、标注版本与语言</p></RouterLink>
          <RouterLink to="/support/orders"><ReceiptText :size="21" /><h2>订单与质保</h2><p>验证归属后查看质保状态</p></RouterLink>
          <RouterLink to="/support/contact"><Headphones :size="21" /><h2>联系支持</h2><p>需要人工时随时转接</p></RouterLink>
        </div>
      </div>
      <aside class="home-aside" aria-label="数字服务助手与服务轨迹">
        <DigitalHuman :state="digitalHumanState" @focus="focusIssue" />
        <div class="trace-card">
          <h2>服务有迹可循</h2>
          <p>{{ latest ? `最近更新：${latest.title}` : '示例：一次售后服务的状态推进' }}</p>
          <ol class="trace-steps">
            <li v-for="item in traceSteps" :key="item.title" :class="item.state"><i /><span>{{ item.title }}<small>{{ item.detail }}</small></span></li>
          </ol>
          <RouterLink v-if="latest" :to="`/support/services/${latest.service_ref}`" class="text-link">继续这项服务 <ArrowRight :size="14" /></RouterLink>
        </div>
      </aside>
    </section>
    <section v-else class="services-section service-index-page">
      <div class="section-heading">
        <div><h1>我的服务</h1><p>共 {{ portal.services.length }} 项服务<span v-if="needsAction">，其中 {{ needsAction }} 项需要你处理</span></p></div>
        <RouterLink to="/support/start" class="button primary small"><Plus :size="16" />发起新问题</RouterLink>
      </div>
      <div class="service-tools">
        <div class="tabs" role="group" aria-label="服务筛选">
          <button v-for="f in [{ id: 'active', title: '进行中' }, { id: 'waiting_user', title: `需要我处理 ${needsAction || ''}` }, { id: 'all', title: '全部' }, { id: 'closed', title: '已结束' }]" :key="f.id" :class="{ active: filter === f.id }" @click="filter = f.id">{{ f.title }}</button>
        </div>
        <label class="service-sort"><span class="sr-only">服务排序</span><select v-model="serviceSort"><option value="attention">需要我处理优先</option><option value="updated">最近更新</option><option value="created">最近创建</option></select></label>
        <label class="service-search"><Search :size="16" /><span class="sr-only">搜索服务标题、产品或服务号</span><input v-model="serviceQuery" placeholder="搜索标题、产品或服务号"></label>
      </div>
      <div v-if="error" class="error" role="alert">{{ error }} <button class="text-link" @click="load">重试读取</button></div>
      <p v-if="loading" class="empty" role="status">正在读取服务记录…</p>
      <div v-else-if="!visible.length && !error" class="empty bordered">
        <PackageSearch :size="32" :stroke-width="1.3" /><h3>{{ portal.services.length ? '这里暂时没有服务' : '还没有服务记录' }}</h3>
        <p>首次提交问题后，进度、回复和相关材料都会保存在这里。</p>
        <RouterLink to="/support/start" class="text-link">描述一个新问题 <ArrowRight :size="15" /></RouterLink>
      </div>
      <div v-else class="service-list">
        <RouterLink v-for="s in pagedServices" :key="s.service_ref" :to="`/support/services/${s.service_ref}`" class="service-row">
          <div class="service-card-heading">
            <h3>{{ s.title }}</h3>
            <span class="badge" :class="s.status"><CircleAlert v-if="s.status === 'waiting_user'" :size="12" />{{ label(s.status) }}</span>
          </div>
          <p class="service-reference">{{ s.product }}　|　服务号 {{ s.service_ref }}　|　更新于 {{ date(s.updated_at) }}</p>
          <div class="service-summary">
            <div><small>最新进展</small><p>{{ serviceProgress(s.status) }}</p></div>
            <div><small>{{ s.status === 'closed' ? '后续' : '下一步' }}</small><p>{{ s.next_action }}</p></div>
          </div>
          <span class="service-open">{{ s.status === 'closed' ? '查看记录' : '查看进度' }} <ArrowRight :size="14" /></span>
        </RouterLink>
      </div>
      <nav v-if="servicePages > 1" class="service-pagination" aria-label="服务列表分页"><button class="icon-button" :disabled="servicePage === 1" aria-label="上一页服务" @click="servicePage--"><ChevronLeft :size="16" /></button><span>{{ servicePage }} / {{ servicePages }}</span><button class="icon-button" :disabled="servicePage === servicePages" aria-label="下一页服务" @click="servicePage++"><ChevronRight :size="16" /></button></nav>
    </section>
  </div>
</template>
