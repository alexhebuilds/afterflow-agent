<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { ArrowRight, ArrowUpRight, FileText, PackageSearch, Plus, ShieldCheck } from '@lucide/vue'
import { api, usePortal } from './store'
import { date, label, type ServiceDetail } from './types'
const portal = usePortal()
const route = useRoute()
const router = useRouter()
const draft = ref('')
const busy = ref(false)
const loading = ref(true)
const error = ref('')
const filter = ref('all')
const list = computed(() => route.path === '/support/services')
const visible = computed(() => portal.services.filter(s =>
  filter.value === 'all' || (filter.value === 'closed' ? s.status === 'closed' :
    filter.value === 'waiting_user' ? s.status === 'waiting_user' : s.status !== 'closed')))
const needsAction = computed(() => portal.services.filter(s => s.status === 'waiting_user').length)
async function load() {
  loading.value = true; error.value = ''
  try { await portal.loadServices() } catch (e) { error.value = (e as Error).message }
  finally { loading.value = false }
}
onMounted(load)
async function create() {
  if (busy.value || draft.value.trim().length < 2) return
  busy.value = true; error.value = ''
  try {
    const service = await api<ServiceDetail>('/services', 'POST', { content: draft.value.trim() })
    draft.value = ''
    await router.push(`/support/services/${service.service_ref}`)
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
async function claim() {
  try { await portal.claim() } catch (e) { portal.notify((e as Error).message) }
}
</script>

<template>
  <div class="page home-page">
    <div v-if="portal.identity?.claim_available" class="banner">
      <div><strong>继续访客期间的服务</strong><p>将此浏览器的访客记录绑定到当前账号，方便下次查阅。</p></div>
      <button class="button" @click="claim">绑定我的服务</button>
    </div>
    <section v-if="!list" class="hero">
      <div class="hero-copy"><div class="eyebrow">TRACEWEAVE SUPPORT / 01</div>
        <h1>问题一步步解决，<br><em>服务一直有记录。</em></h1>
        <p>描述设备遇到的情况。从查阅资料、沟通排障，<br class="desktop-only">到跟进处理结果，都在同一项服务里继续。</p>
        <span class="product-label"><ShieldCheck :size="16" /> 当前支持 eufy S1 Pro · T2080</span>
      </div>
      <form class="start-card" @submit.prevent="create">
        <div class="section-heading"><span class="eyebrow">开始一项服务</span><span class="quiet">01 / 描述问题</span></div>
        <label for="new-question">设备遇到了什么情况？</label>
        <textarea id="new-question" v-model="draft" rows="5" maxlength="8000" minlength="2" required placeholder="描述现象、出现时间，以及你已经试过的方法…" :disabled="portal.identity?.role === 'seller'" />
        <div class="start-bottom"><span>提交后可补充图片与凭证</span><button class="button primary" :disabled="busy || draft.trim().length < 2 || portal.identity?.role === 'seller'">{{ busy ? '正在保存…' : '开始处理' }}<ArrowRight :size="17" /></button></div>
        <p v-if="portal.identity?.role === 'visitor'" class="form-hint">访客服务保存在此浏览器身份下，登录并绑定后可跨设备继续。</p>
        <p v-if="portal.identity?.role === 'seller'" class="form-hint">你正在使用工作人员账号，请进入卖家工作台处理服务。</p>
      </form>
    </section>
    <section class="services-section">
      <div class="section-heading">
        <div><div class="eyebrow">YOUR SERVICES</div><h1 v-if="list">我的服务</h1><h2 v-else>{{ portal.services.length ? '继续处理' : '你的服务，从这里开始' }}</h2></div>
        <RouterLink :to="list ? '/' : '/support/services'" class="text-link">{{ list ? '发起新问题' : '全部服务' }}<Plus v-if="list" :size="16" /><ArrowUpRight v-else :size="16" /></RouterLink>
      </div>
      <div v-if="list" class="tabs" role="group" aria-label="服务筛选">
        <button v-for="f in [{ id: 'all', title: '全部' }, { id: 'waiting_user', title: `需要我处理 ${needsAction || ''}` }, { id: 'active', title: '处理中' }, { id: 'closed', title: '已结束' }]" :key="f.id" :class="{ active: filter === f.id }" @click="filter = f.id">{{ f.title }}</button>
      </div>
      <div v-if="error" class="error" role="alert">{{ error }} <button class="text-link" @click="load">重试读取</button></div>
      <p v-if="loading" class="empty" role="status">正在读取服务记录…</p>
      <div v-else-if="!visible.length && !error" class="empty bordered">
        <PackageSearch :size="32" :stroke-width="1.3" /><h3>{{ portal.services.length ? '这里暂时没有服务' : '还没有服务记录' }}</h3>
        <p>首次提交问题后，进度、回复和相关材料都会保存在这里。</p>
        <RouterLink v-if="list" to="/" class="text-link">描述一个新问题 <ArrowRight :size="15" /></RouterLink>
      </div>
      <div v-else class="service-list">
        <RouterLink v-for="s in (list ? visible : visible.slice(0, 3))" :key="s.service_ref" :to="`/support/services/${s.service_ref}`" class="service-row">
          <div class="service-index"><FileText :size="21" :stroke-width="1.5" /></div>
          <div class="service-text"><h3>{{ s.title }}</h3><p>{{ s.next_action }}</p></div>
          <div class="service-meta"><span class="badge" :class="s.status">{{ label(s.status) }}</span><small>{{ date(s.updated_at) }}</small></div>
          <ArrowRight :size="18" />
        </RouterLink>
      </div>
    </section>
    <section v-if="!list" class="resource-shortcuts" aria-label="自助服务">
      <RouterLink to="/support/search"><span class="eyebrow">02 / 自助查阅</span><h3>查找说明与解决方法 <ArrowUpRight :size="18" /></h3><p>查看官方说明书、支持文章和视频。</p></RouterLink>
      <RouterLink to="/support/orders"><span class="eyebrow">03 / 订单服务</span><h3>订单与质保 <ArrowUpRight :size="18" /></h3><p>了解订单核验与售后服务的办理方式。</p></RouterLink>
      <RouterLink to="/support/contact"><span class="eyebrow">04 / 联系支持</span><h3>需要工作人员协助 <ArrowUpRight :size="18" /></h3><p>保留问题上下文，继续沟通。</p></RouterLink>
    </section>
  </div>
</template>
