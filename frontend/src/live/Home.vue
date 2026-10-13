<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import {
  ArrowRight,
  BookOpen,
  CircleAlert,
  Headphones,
  ImagePlus,
  MicOff,
  Package,
  PackageSearch,
  Plus,
  ReceiptText,
  Search,
  ShieldCheck,
  Sparkles,
} from '@lucide/vue'
import { api, usePortal } from './store'
import { date, label, type ServiceDetail } from './types'
const portal = usePortal()
const route = useRoute()
const router = useRouter()
const draft = ref('')
const product = ref('eufy S1 Pro Robot Vacuum · T2080')
const busy = ref(false)
const loading = ref(true)
const error = ref('')
const filter = ref('all')
const serviceQuery = ref('')
const pendingFiles = ref<File[]>([])
const list = computed(() => route.path === '/support/services')
const visible = computed(() => {
  const term = serviceQuery.value.trim().toLocaleLowerCase()
  return portal.services.filter(service => {
    const matchesFilter = filter.value === 'all'
      || (filter.value === 'closed' ? service.status === 'closed'
        : filter.value === 'waiting_user' ? service.status === 'waiting_user'
          : service.status !== 'closed')
    const matchesQuery = !term
      || `${service.title} ${service.product} ${service.service_ref}`.toLocaleLowerCase().includes(term)
    return matchesFilter && matchesQuery
  })
})
const needsAction = computed(() => portal.services.filter(s => s.status === 'waiting_user').length)
const latest = computed(() => portal.services[0])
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
  if (typeof route.query.issue === 'string') draft.value = route.query.issue.slice(0, 8000)
  void load()
})
async function create() {
  if (busy.value || draft.value.trim().length < 2) return
  busy.value = true; error.value = ''
  try {
    const service = await api<ServiceDetail>('/services', 'POST', {
      content: draft.value.trim(),
      product: product.value,
    })
    for (const file of pendingFiles.value) {
      const form = new FormData()
      form.set('file', file)
      try { await api(`/services/${service.service_ref}/attachments`, 'POST', form) }
      catch (e) { portal.notify(`${file.name} 上传失败：${(e as Error).message}`) }
    }
    draft.value = ''
    pendingFiles.value = []
    await router.push(`/support/services/${service.service_ref}`)
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
async function claim() {
  try { await portal.claim() } catch (e) { portal.notify((e as Error).message) }
}
function presetIssue(value: string) {
  draft.value = value
  const input = document.querySelector<HTMLTextAreaElement>('#new-question')
  input?.focus()
  input?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}
function chooseFiles(event: Event) {
  const input = event.target as HTMLInputElement
  pendingFiles.value = Array.from(input.files ?? []).slice(0, 4)
}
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
          <label class="sr-only" for="new-product">产品</label>
          <select id="new-product" v-model="product" class="product-select-hidden" :disabled="portal.identity?.role === 'seller'">
            <option value="eufy S1 Pro Robot Vacuum · T2080">eufy S1 Pro · T2080</option>
          </select>
          <label class="sr-only" for="new-question">设备遇到了什么情况？</label>
          <textarea id="new-question" v-model="draft" rows="3" maxlength="8000" minlength="2" required placeholder="描述你遇到的问题，例如：扫地机器人 S1 Pro 充不上电，指示灯闪烁。" :disabled="portal.identity?.role === 'seller'" />
          <div class="issue-previews" aria-hidden="true">
            <img src="/pixso/issue-vacuum.jpg" alt="">
            <img src="/pixso/issue-power.jpg" alt="">
            <span><ImagePlus :size="19" /></span>
          </div>
          <div class="issue-actions">
            <label class="issue-upload"><ImagePlus :size="14" /> 添加图片<span v-if="pendingFiles.length"> · {{ pendingFiles.length }}</span><input type="file" accept="image/jpeg,image/png,image/webp" multiple :disabled="busy || portal.identity?.role === 'seller'" @change="chooseFiles"></label>
            <button type="button" class="issue-muted" disabled><MicOff :size="14" /> 语音（暂不可用）</button>
            <button class="button primary" :disabled="busy || draft.trim().length < 2 || portal.identity?.role === 'seller'">{{ busy ? '正在保存…' : '开始处理' }}</button>
          </div>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
          <p v-if="portal.identity?.role === 'seller'" class="form-hint">你正在使用工作人员账号，请进入服务处理工作台。</p>
        </form>
        <div class="common-issues">
          <span>常见问题</span>
          <div>
            <button type="button" @click="presetIssue('扫地机器人 S1 Pro 充不上电，指示灯闪烁')"><Sparkles :size="13" /> 扫地机器人充不上电，指示灯闪烁</button>
            <button type="button" @click="presetIssue('吸奶器 S1 Pro 吸力变弱')">吸奶器 S1 Pro 吸力变弱</button>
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
      <aside class="home-aside" aria-label="服务轨迹示例">
        <img class="support-scene" src="/support-hero-scene.png" alt="明亮客厅中的 eufy 扫地机器人">
        <div class="trace-card">
          <h2>服务有迹可循</h2>
          <p>{{ latest ? `最近更新：${latest.title}` : '示例：一次售后服务的状态推进' }}</p>
          <ol class="trace-steps">
            <li class="done"><i /><span>已登记<small>{{ latest ? date(latest.created_at) : '记录你的问题描述' }}</small></span></li>
            <li class="done"><i /><span>已受理<small>{{ latest ? latest.product : '确认产品与故障' }}</small></span></li>
            <li class="active"><i /><span>{{ latest ? label(latest.status) : '处理中' }}<small>{{ latest ? latest.next_action : '等待下一步处理' }}</small></span></li>
            <li :class="{ done: latest?.status === 'closed' }"><i /><span>已完成<small>{{ latest?.status === 'closed' ? '服务已结束' : '尚未完成' }}</small></span></li>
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
        <label class="service-search"><Search :size="16" /><span class="sr-only">搜索服务标题或产品</span><input v-model="serviceQuery" placeholder="搜索服务标题或产品"></label>
      </div>
      <div v-if="error" class="error" role="alert">{{ error }} <button class="text-link" @click="load">重试读取</button></div>
      <p v-if="loading" class="empty" role="status">正在读取服务记录…</p>
      <div v-else-if="!visible.length && !error" class="empty bordered">
        <PackageSearch :size="32" :stroke-width="1.3" /><h3>{{ portal.services.length ? '这里暂时没有服务' : '还没有服务记录' }}</h3>
        <p>首次提交问题后，进度、回复和相关材料都会保存在这里。</p>
        <RouterLink to="/support/start" class="text-link">描述一个新问题 <ArrowRight :size="15" /></RouterLink>
      </div>
      <div v-else class="service-list">
        <RouterLink v-for="s in visible" :key="s.service_ref" :to="`/support/services/${s.service_ref}`" class="service-row">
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
    </section>
  </div>
</template>
