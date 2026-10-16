<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import {
  ArrowRight,
  BookOpen,
  Check,
  ChevronDown,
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
import { api, usePortal } from './store'
import { date, label, type ServiceDetail, type ServiceSummary } from './types'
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
const servicePageSize = 6
const serviceQuery = ref('')
const pendingFiles = ref<File[]>([])
const pendingPreviewUrls = ref<string[]>([])
const preparingFiles = ref(false)
const submitStage = ref<'idle' | 'creating' | 'opening'>('idle')
const composerFocused = ref(false)
const loginPromptOpen = ref(false)
const loginPromptCancel = ref<HTMLButtonElement>()
const draftKey = 'traceweave:new-service-draft'
const isBuyer = computed(() => portal.identity?.role === 'buyer')
const isVisitor = computed(() => portal.identity?.role === 'visitor')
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
const servicePageNumbers = computed(() => {
  const total = servicePages.value
  const start = Math.max(1, Math.min(servicePage.value - 2, total - 4))
  const end = Math.min(total, start + 4)
  return Array.from({ length: end - start + 1 }, (_, index) => start + index)
})
const serviceRange = computed(() => {
  if (!visible.value.length) return { start: 0, end: 0 }
  const start = (servicePage.value - 1) * servicePageSize + 1
  return { start, end: Math.min(start + servicePageSize - 1, visible.value.length) }
})
const needsAction = computed(() => portal.services.filter(s => s.status === 'waiting_user').length)
const homeServiceRecords = computed(() => [...portal.services]
  .sort((left, right) =>
    Number(left.status === 'closed') - Number(right.status === 'closed')
    || Date.parse(right.updated_at) - Date.parse(left.updated_at))
  .slice(0, 3))
const digitalHumanState = computed<Exclude<DigitalHumanState, 'welcome'>>(() => {
  if (voice.isRecording) return 'listening'
  if (voice.isProcessing || busy.value) return 'thinking'
  return composerFocused.value ? 'listening' : 'idle'
})
const submitLabel = computed(() => {
  if (preparingFiles.value) return '正在优化图片…'
  if (submitStage.value === 'creating') return '正在创建服务…'
  if (submitStage.value === 'opening') return '正在打开服务…'
  if (busy.value || voice.status === 'submitting') return '正在保存…'
  return isVisitor.value ? '登录后开始处理' : '开始处理'
})
function homeServiceStatus(service: ServiceSummary) {
  if (service.status === 'closed') return '服务已结束'
  return service.status === 'waiting_user' ? '需要你处理' : '进行中'
}
function homeServicePreview(service: ServiceSummary) {
  return service.latest_reply?.trim()
    || '暂无已发送回复，可进入服务查看当前进度。'
}
const serviceProgress = (status: string) => ({
  waiting_user: '上一处理步骤已完成，正在等待你补充信息或确认结果',
  waiting_human: '服务已进入工作人员队列，已有记录与材料会一并交接',
  waiting_external: '办理信息已登记，正在等待外部处理结果',
  closed: '本项服务已结束，沟通记录和处理结果仍可随时查看',
  in_progress: '服务正在按已确认的信息继续处理',
})[status] ?? '问题描述已登记，系统正在确认下一步处理方式'
async function load() {
  if (!isBuyer.value) {
    loading.value = false
    return
  }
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
watch(servicePages, pages => {
  if (servicePage.value > pages) servicePage.value = pages
})
async function changeServicePage(page: number) {
  servicePage.value = Math.min(Math.max(page, 1), servicePages.value)
  await nextTick()
  document.querySelector('.service-index-page .service-tools')
    ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
async function create(): Promise<boolean> {
  if (isVisitor.value) {
    await router.push({ path: '/login', query: { redirect: '/support/start' } })
    return false
  }
  if (!isBuyer.value) {
    portal.notify('请使用买家账号发起服务')
    return false
  }
  const described = draft.value.trim().length >= 2
  const files = [...pendingFiles.value]
  // 纯图片提交时补默认描述，满足后端 content 最少 2 字符；图片会经 use_images 交给 AI 分析
  const content = draft.value.trim() || '我上传了图片，请帮我分析设备的问题。'
  if (busy.value || preparingFiles.value || voice.isRecording || voice.isProcessing || (!described && !files.length)) {
    return false
  }
  const voiceDraft = voice.status === 'reviewing'
  if (voiceDraft) voice.confirm()
  busy.value = true; error.value = ''; portal.notice = ''
  let serviceRef = ''
  try {
    submitStage.value = 'creating'
    const service = await api<ServiceDetail>('/services', 'POST', {
      content,
      product_id: productId.value || null,
      defer_analysis: files.length > 0,
      voice_context: voiceDraft ? voice.voiceAcoustic : null,
    })
    serviceRef = service.service_ref
    portal.rememberService(serviceRef)
    if (files.length) {
      portal.stageFirstTurn(serviceRef, {
        files,
        messageId: service.messages.find(item => item.role === 'buyer')!.id,
        version: service.version,
      })
    }
    // The destination workspace owns upload and analysis startup. This prevents
    // the source component's teardown from interrupting a large request. Keep
    // the source form intact while the lazy route resolves so the transition
    // never flashes an empty composer before the workspace can render.
    submitStage.value = 'opening'
    await router.push(`/support/services/${serviceRef}`)
    draft.value = ''
    sessionStorage.removeItem(draftKey)
    pendingPreviewUrls.value.forEach(url => URL.revokeObjectURL(url))
    pendingPreviewUrls.value = []
    pendingFiles.value = []
    if (voiceDraft) voice.cancel()
    return true
  } catch (e) {
    const message = (e as Error).message
    if (serviceRef) portal.notify(message)
    else error.value = message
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
async function openLoginPrompt() {
  loginPromptOpen.value = true
  await nextTick()
  loginPromptCancel.value?.focus()
}
function gateServicePage(event: Event) {
  if (!isVisitor.value) return
  event.preventDefault()
  event.stopPropagation()
  void openLoginPrompt()
}
function gateServicePageKey(event: KeyboardEvent) {
  if (!isVisitor.value || !['Enter', ' '].includes(event.key)) return
  gateServicePage(event)
}
async function goToLogin() {
  loginPromptOpen.value = false
  await router.push({ path: '/login', query: { redirect: route.fullPath } })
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
  let prepared: File[]
  try {
    prepared = await Promise.all(selected.map(prepareImage))
  } catch {
    portal.notify('图片读取失败，请重新选择后再试')
    input.value = ''
    return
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
        <div class="support-pill"><Sparkles :size="13" /> 迹序 AI Support · 智能售后支持</div>
        <h1>让每一次售后求助，都有清晰的下一步。</h1>
        <p class="home-intro">描述你遇到的问题，迹序会陪你一步步确认产品、排查故障、核验订单与质保，并在需要时转接人工客服。</p>
        <form class="issue-composer" @submit.prevent="create">
          <label class="sr-only" for="new-question">设备遇到了什么情况？</label>
          <textarea id="new-question" v-model="draft" rows="3" maxlength="8000" :minlength="pendingFiles.length ? 0 : 2" :required="!pendingFiles.length" placeholder="描述你遇到的问题，例如：扫地机器人 S1 Pro 充不上电，指示灯闪烁。也可只上传图片，由 AI 分析。" :disabled="busy || portal.identity?.role === 'seller'" @focus="composerFocused = true" @blur="composerFocused = false" />
          <div v-if="pendingFiles.length" class="issue-previews" aria-label="待上传图片">
            <figure v-for="(file, index) in pendingFiles" :key="`${file.name}-${file.lastModified}`">
              <img :src="pendingPreviewUrls[index]" :alt="file.name">
              <button type="button" :aria-label="`移除 ${file.name}`" :disabled="busy" @click="removePending(index)"><X :size="14" /></button>
              <figcaption>{{ file.name }}</figcaption>
            </figure>
          </div>
          <div class="issue-actions">
            <label class="issue-upload"><ImagePlus :size="14" /> 添加图片<span v-if="pendingFiles.length"> · {{ pendingFiles.length }}</span><input type="file" accept="image/jpeg,image/png,image/webp" multiple :disabled="busy || preparingFiles || !isBuyer" @change="chooseFiles"></label>
            <button
              type="button"
              class="issue-muted"
              :class="{ active: voice.isRecording, transcribing: voice.isProcessing, reviewing: voice.status === 'reviewing' }"
              :disabled="busy || voice.isProcessing || !isBuyer || !portal.capabilities?.asr"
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
            <button class="button primary" :disabled="busy || preparingFiles || voice.isRecording || voice.isProcessing || (draft.trim().length < 2 && !pendingFiles.length) || portal.identity?.role === 'seller'">{{ submitLabel }}</button>
          </div>
          <p v-if="voice.status === 'reviewing'" class="voice-review" role="status"><Check :size="14" />转写已填入输入框，请确认或修改后再开始处理。<button type="button" class="icon-button" aria-label="取消语音草稿状态" title="取消语音草稿状态" @click="voice.cancel"><X :size="13" /></button></p>
          <p v-else-if="voice.error" class="error" role="alert">{{ voice.error }}</p>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
          <p v-if="portal.identity?.role === 'seller'" class="form-hint">你正在使用工作人员账号，请进入服务处理工作台。</p>
          <p v-else-if="isVisitor" class="form-hint">浏览产品和帮助资料无需登录；发起处理、上传材料和查看服务记录需要登录买家账号。</p>
        </form>
        <DigitalHuman class="mobile-digital-human" :state="digitalHumanState" :suspend-media="busy || preparingFiles" @focus="focusIssue" />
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
        <DigitalHuman :state="digitalHumanState" :suspend-media="busy || preparingFiles" @focus="focusIssue" />
        <div class="trace-card">
          <header>
            <h2>服务有迹可循</h2>
            <RouterLink to="/support/services">查看更多 <ArrowRight :size="13" /></RouterLink>
          </header>
          <p v-if="loading" class="trace-card-state" role="status">正在读取服务记录…</p>
          <div v-else-if="homeServiceRecords.length" class="home-service-records">
            <RouterLink
              v-for="service in homeServiceRecords"
              :key="service.service_ref"
              :to="`/support/services/${service.service_ref}`"
              class="home-service-record"
              :class="{ ended: service.status === 'closed' }"
            >
              <i aria-hidden="true" />
              <span class="home-service-record-copy">
                <strong>{{ service.title }}</strong>
                <small>{{ homeServiceStatus(service) }} · {{ date(service.updated_at) }}</small>
                <span class="home-service-reply">{{ homeServicePreview(service) }}</span>
                <span class="home-service-open">继续这项服务 <ArrowRight :size="13" /></span>
              </span>
            </RouterLink>
          </div>
          <p v-else class="trace-card-state">当前暂无服务记录</p>
        </div>
      </aside>
    </section>
    <section v-else class="services-section service-index-page" @click.capture="gateServicePage" @keydown.capture="gateServicePageKey">
      <div class="section-heading">
        <div><h1>我的服务</h1><p>共 {{ portal.services.length }} 项服务<span v-if="needsAction">，其中 {{ needsAction }} 项需要你处理</span></p></div>
        <RouterLink to="/support/start" class="button primary small"><Plus :size="16" />发起新问题</RouterLink>
      </div>
      <div class="service-tools">
        <label class="service-sort">
          <span class="sr-only">服务排序</span>
          <select v-model="serviceSort"><option value="attention">需要我处理优先</option><option value="updated">最近更新</option><option value="created">最近创建</option></select>
          <ChevronDown class="service-sort-icon" :size="15" aria-hidden="true" />
        </label>
        <div class="tabs" role="group" aria-label="服务筛选">
          <button v-for="f in [{ id: 'active', title: '进行中' }, { id: 'waiting_user', title: `需要我处理 ${needsAction || ''}` }, { id: 'all', title: '全部' }, { id: 'closed', title: '已结束' }]" :key="f.id" :class="{ active: filter === f.id }" @click="filter = f.id">{{ f.title }}</button>
        </div>
        <label class="service-search"><Search :size="16" /><span class="sr-only">搜索服务标题、产品或服务号</span><input v-model="serviceQuery" placeholder="搜索标题、产品或服务号"></label>
      </div>
      <div v-if="error" class="error" role="alert">{{ error }} <button class="text-link" @click="load">重试读取</button></div>
      <p v-if="loading" class="empty" role="status">正在读取服务记录…</p>
      <div v-else-if="!visible.length && !error" class="empty bordered">
        <PackageSearch :size="32" :stroke-width="1.3" /><h3>{{ isVisitor ? '登录后查看你的服务' : portal.services.length ? '这里暂时没有服务' : '还没有服务记录' }}</h3>
        <p>{{ isVisitor ? '服务进度、回复、材料和下一步只向本人账号展示。' : '首次提交问题后，进度、回复和相关材料都会保存在这里。' }}</p>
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
      <nav v-if="visible.length" class="service-pagination" aria-label="服务列表分页">
        <span class="service-pagination-summary">第 {{ serviceRange.start }}–{{ serviceRange.end }} 条，共 {{ visible.length }} 条</span>
        <div class="service-page-buttons">
          <button type="button" class="icon-button" :disabled="servicePage === 1" aria-label="上一页服务" @click="changeServicePage(servicePage - 1)"><ChevronLeft :size="16" /></button>
          <button v-for="page in servicePageNumbers" :key="page" type="button" class="service-page-number" :class="{ active: servicePage === page }" :aria-current="servicePage === page ? 'page' : undefined" :aria-label="`第 ${page} 页`" @click="changeServicePage(page)">{{ page }}</button>
          <button type="button" class="icon-button" :disabled="servicePage === servicePages" aria-label="下一页服务" @click="changeServicePage(servicePage + 1)"><ChevronRight :size="16" /></button>
        </div>
      </nav>
    </section>
    <Teleport to="body">
      <div v-if="loginPromptOpen" class="login-dialog-backdrop" role="presentation" @click.self="loginPromptOpen = false" @keydown.esc="loginPromptOpen = false">
        <section class="login-dialog" role="dialog" aria-modal="true" aria-labelledby="login-dialog-title" aria-describedby="login-dialog-description">
          <h2 id="login-dialog-title">您暂时还没有登录系统</h2>
          <p id="login-dialog-description">请登录后查看你的服务记录、处理进度和下一步。</p>
          <div class="login-dialog-actions">
            <button ref="loginPromptCancel" type="button" class="button" @click="loginPromptOpen = false">取消</button>
            <button type="button" class="button primary" @click="goToLogin">去登录</button>
          </div>
        </section>
      </div>
    </Teleport>
  </div>
</template>
