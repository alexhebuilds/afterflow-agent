<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Inbox, RefreshCw, Search } from '@lucide/vue'
import ServicePanel from './ServicePanel.vue'
import { api } from './store'
import { date, label, type ServiceSummary } from './types'
const route = useRoute()
const router = useRouter()
const services = ref<ServiceSummary[]>([])
const query = ref('')
const filter = ref('active')
const error = ref('')
const loading = ref(true)
const selected = computed(() => typeof route.query.service === 'string' ? route.query.service : '')
const activeCount = computed(() => services.value.filter(s => s.status !== 'closed').length)
const handoffCount = computed(() => services.value.filter(s => s.handoff && s.status !== 'closed').length)
const visible = computed(() => services.value.filter(s =>
  (filter.value === 'all' || (filter.value === 'waiting' ? s.handoff && s.status !== 'closed' : s.status !== 'closed'))
  && s.title.toLowerCase().includes(query.value.toLowerCase())))
let timer: ReturnType<typeof setInterval>
async function load() {
  try { services.value = await api<ServiceSummary[]>('/staff/services'); error.value = '' }
  catch (e) { error.value = (e as Error).message }
  finally { loading.value = false }
}
onMounted(() => { void load(); timer = setInterval(load, 15000) })
onBeforeUnmount(() => clearInterval(timer))
</script>
<template>
  <div class="workbench-grid">
    <aside class="queue">
      <div class="queue-header"><div><h1>服务队列</h1><small>待接管 {{ handoffCount }}</small></div><button class="icon-button" aria-label="刷新队列" @click="load"><RefreshCw :size="16" /></button></div>
      <label class="search-input"><Search :size="16" /><input v-model="query" aria-label="搜索服务队列" placeholder="搜索服务号 / 关键词"></label>
      <div class="tabs"><button v-for="f in [{ id: 'active', title: `待接管 ${activeCount}` }, { id: 'waiting', title: `已接管 ${handoffCount}` }, { id: 'all', title: `全部 ${services.length}` }]" :key="f.id" :class="{ active: filter === f.id }" @click="filter = f.id">{{ f.title }}</button></div>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-if="loading" class="empty">正在读取队列…</p>
      <div v-else-if="!visible.length" class="empty"><Inbox :size="28" /><p>当前没有待显示的服务</p></div>
      <button v-for="s in visible" :key="s.service_ref" class="queue-item" :class="{ selected: selected === s.service_ref }" @click="router.replace({ query: { service: s.service_ref } })"><span class="queue-time">{{ date(s.updated_at) }}</span><h3>{{ s.title }}</h3><small>{{ s.product }} · {{ s.service_ref }}</small><p>{{ s.next_action }}</p><span class="badge" :class="s.status">{{ label(s.status) }}</span></button>
    </aside>
    <ServicePanel v-if="selected" :service-ref="selected" staff @changed="load" />
    <div v-else class="empty choose-service"><Inbox :size="42" :stroke-width="1" /><h2>选择一项服务，了解完整上下文</h2><p>问题进度、沟通记录和处理摘要将显示在这里。</p></div>
  </div>
</template>
