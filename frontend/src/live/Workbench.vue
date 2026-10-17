<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ChevronLeft, Inbox, RefreshCw, Search } from '@lucide/vue'
import ServicePanel from './ServicePanel.vue'
import { api } from './store'
import { label, type StaffServiceSummary } from './types'
const route = useRoute()
const router = useRouter()
const services = ref<StaffServiceSummary[]>([])
const query = ref('')
const filter = ref('active')
const sort = ref('priority')
const error = ref('')
const loading = ref(true)
const selected = computed(() => typeof route.query.service === 'string' ? route.query.service : '')
const handoffCount = computed(() => services.value.filter(s =>
  s.status !== 'closed' && ['queued', 'waiting'].includes(s.queue_status)).length)
const ownedCount = computed(() => services.value.filter(s =>
  s.status !== 'closed' && s.owned_by_me).length)
const purchaseReviewCount = computed(() => services.value.filter(s =>
  s.purchase_review?.status === 'pending').length)
const emotionLabel: Record<string, string> = {
  dissatisfied: '不满',
  enraged: '暴怒',
  complaint_risk: '投诉风险',
}
const urgencyLabel: Record<string, string> = {
  high: '紧急',
  critical: '高危紧急',
}
const visible = computed(() => {
  const term = query.value.trim().toLocaleLowerCase()
  return services.value.filter(service => {
    const matchesFilter = filter.value === 'all'
      || (filter.value === 'active' && ['queued', 'waiting'].includes(service.queue_status))
      || (filter.value === 'owned' && service.owned_by_me)
      || (filter.value === 'purchase' && service.purchase_review?.status === 'pending')
    const haystack = `${service.title} ${service.product} ${service.service_ref}`.toLocaleLowerCase()
    return matchesFilter && (!term || haystack.includes(term))
  }).sort((left, right) => sort.value === 'priority'
    ? (right.queue_priority ?? right.emotion?.queue_priority ?? 0)
      - (left.queue_priority ?? left.emotion?.queue_priority ?? 0)
      || Date.parse(left.updated_at) - Date.parse(right.updated_at)
    : Date.parse(right.updated_at) - Date.parse(left.updated_at))
})
function elapsed(value: string) {
  const minutes = Math.max(0, Math.floor((Date.now() - Date.parse(value)) / 60000))
  if (minutes < 1) return '刚刚更新'
  if (minutes < 60) return `${minutes} 分钟前更新`
  return `${Math.floor(minutes / 60)} 小时前更新`
}
let timer: ReturnType<typeof setInterval>
async function load() {
  try { services.value = await api<StaffServiceSummary[]>('/staff/services'); error.value = '' }
  catch (e) { error.value = (e as Error).message }
  finally { loading.value = false }
}
onMounted(() => { void load(); timer = setInterval(load, 15000) })
onBeforeUnmount(() => clearInterval(timer))
</script>
<template>
  <div class="workbench-grid">
    <aside class="queue" :class="{ 'has-selection': selected }">
      <div class="queue-header"><div><h1>服务队列</h1><small>待接管 {{ handoffCount }} · 凭证待审 {{ purchaseReviewCount }} · 我处理中 {{ ownedCount }}</small></div><button class="icon-button" aria-label="刷新队列" @click="load"><RefreshCw :size="16" /></button></div>
      <label class="search-input"><Search :size="16" /><input v-model="query" aria-label="搜索服务队列" placeholder="搜索服务号 / 关键词"></label>
      <div class="queue-controls"><div class="tabs"><button v-for="f in [{ id: 'active', title: `待接管 ${handoffCount}` }, { id: 'purchase', title: `凭证审核 ${purchaseReviewCount}` }, { id: 'owned', title: `我处理中 ${ownedCount}` }, { id: 'all', title: `全部 ${services.length}` }]" :key="f.id" :class="{ active: filter === f.id }" @click="filter = f.id">{{ f.title }}</button></div><label><span class="sr-only">队列排序</span><select v-model="sort"><option value="priority">风险与等待优先</option><option value="newest">最近更新</option></select></label></div>
      <div class="queue-list">
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <p v-if="loading" class="empty">正在读取队列…</p>
        <div v-else-if="!visible.length" class="empty"><Inbox :size="28" /><p>当前没有待显示的服务</p></div>
        <button v-for="s in visible" :key="s.service_ref" class="queue-item" :class="{ selected: selected === s.service_ref }" @click="router.replace({ query: { service: s.service_ref } })">
          <span class="queue-time">{{ elapsed(s.updated_at) }}</span>
          <small class="queue-product">{{ s.product }}</small>
          <h3>{{ s.title }}</h3>
          <p>{{ s.next_action }}</p>
          <span class="queue-item-footer"><span class="badge" :class="s.status">{{ label(s.status) }}</span><span v-if="s.emotion && s.emotion.level !== 'neutral'" class="badge emotion" :class="{ frustrated: s.emotion.level === 'dissatisfied', angry: s.emotion.level === 'enraged', at_risk: s.emotion.level === 'complaint_risk' }">{{ emotionLabel[s.emotion.level] }}</span><span v-if="s.emotion && urgencyLabel[s.emotion.urgency]" class="badge urgency">{{ urgencyLabel[s.emotion.urgency] }}</span><span v-if="s.purchase_review?.status === 'pending'" class="queue-handoff">凭证待审核</span><span v-else-if="s.queue_status && !['none', 'inactive'].includes(s.queue_status)" class="queue-handoff">{{ label(s.queue_status) }}<template v-if="s.escalation_level"> · L{{ s.escalation_level }}</template></span></span>
        </button>
      </div>
    </aside>
    <div v-if="selected" class="mobile-service-back"><button class="text-link" @click="router.replace({ query: {} })"><ChevronLeft :size="15" />返回服务队列</button></div>
    <ServicePanel v-if="selected" :service-ref="selected" staff @changed="load" />
    <div v-else class="empty choose-service"><Inbox :size="42" :stroke-width="1" /><h2>选择一项服务，了解完整上下文</h2><p>问题进度、沟通记录和处理摘要将显示在这里。</p></div>
  </div>
</template>
