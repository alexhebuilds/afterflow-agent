<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import {
  BookOpen,
  CheckCircle2,
  ChevronRight,
  ClipboardCheck,
  FileText,
  Filter,
  MessageSquareText,
  PackageSearch,
  Search,
  Send,
  UserCheck,
  UserMinus,
} from '@lucide/vue'
import { useRoute, useRouter } from 'vue-router'
import { useCatalogStore } from '../catalog'
import StatusBadge from '../components/StatusBadge.vue'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const catalog = useCatalogStore()
const route = useRoute()
const router = useRouter()
const queueFilter = ref<'all' | 'unassigned' | 'mine'>('all')
const query = ref('')
const message = ref('')
const selectedResource = ref('download-91c848f17038d50ecc8d')
const proposalOpen = ref(false)
const proposalTitle = ref('寄送滚筒组件进行检测')
const proposalDetail = ref('确认收件地址后寄送滚筒组件；收到后预计 3 个工作日内完成检测并反馈。')
const summaryForm = reactive({ facts: '', missing: '', commitments: '' })

const queue = computed(() => store.services.filter(service => {
  const keyword = query.value.trim().toLowerCase()
  const matchesText = !keyword || [service.title, service.service_ref].some(value => value.toLowerCase().includes(keyword))
  const matchesFilter =
    queueFilter.value === 'all' ||
    (queueFilter.value === 'unassigned' && !service.assigned_to) ||
    (queueFilter.value === 'mine' && service.assigned_to === '林然')
  return matchesText && matchesFilter && service.status !== 'completed'
}))

const selectedRef = computed(() => String(route.query.service || queue.value[0]?.service_ref || store.services[0]?.service_ref))
const service = computed(() => store.serviceByRef(selectedRef.value))
const product = computed(() => service.value ? catalog.productById(service.value.product_id) : undefined)
const productResources = computed(() => product.value ? catalog.resourcesForProduct(product.value.product_id) : [])

watch([service, productResources], ([value, resources]) => {
  if (!value) return
  Object.assign(summaryForm, value.summary)
  if (resources[0] && !resources.some(resource => resource.resource_id === selectedResource.value)) {
    selectedResource.value = resources[0].resource_id
  }
}, { immediate: true })

function selectService(serviceRef: string) {
  void router.replace({ query: { service: serviceRef } })
}

function reply() {
  if (!service.value || !message.value.trim()) return
  store.addMessage(service.value.service_ref, message.value, '工作人员 林然')
  message.value = ''
}

function saveSummary() {
  if (!service.value) return
  store.updateSummary(service.value.service_ref, { ...summaryForm })
}

function propose() {
  if (!service.value || !proposalTitle.value.trim() || !proposalDetail.value.trim()) return
  store.setProposal(service.value.service_ref, proposalTitle.value, proposalDetail.value)
  proposalOpen.value = false
  store.notify('方案已发送给买家确认')
}

onMounted(() => {
  void catalog.ensureResources()
})
</script>

<template>
  <div class="pt-workbench">
    <aside class="pt-queue">
      <header>
        <div><p class="pt-kicker">SERVICE QUEUE</p><h1>服务处理</h1></div>
        <span>{{ queue.length }}</span>
      </header>
      <label class="pt-search-field compact">
        <Search :size="16" />
        <span class="pt-sr-only">搜索服务队列</span>
        <input v-model="query" placeholder="编号、问题或产品">
      </label>
      <div class="pt-segmented compact" aria-label="队列筛选">
        <button :class="{ active: queueFilter === 'all' }" @click="queueFilter = 'all'">全部</button>
        <button :class="{ active: queueFilter === 'unassigned' }" @click="queueFilter = 'unassigned'">待接手</button>
        <button :class="{ active: queueFilter === 'mine' }" @click="queueFilter = 'mine'">我的</button>
      </div>
      <div class="pt-queue-list">
        <button v-for="item in queue" :key="item.service_ref" :class="{ active: item.service_ref === selectedRef }" @click="selectService(item.service_ref)">
          <span class="pt-queue-dot" :class="item.status"></span>
          <div>
            <small>{{ item.service_ref }} · {{ catalog.productById(item.product_id)?.model }}</small>
            <strong>{{ item.title }}</strong>
            <p>{{ item.next_action }}</p>
            <div><StatusBadge :status="item.status" /><time>{{ item.updated_at }}</time></div>
          </div>
          <ChevronRight :size="17" />
        </button>
      </div>
      <div v-if="!queue.length" class="pt-empty-state compact"><Filter :size="23" /><p>没有匹配服务</p></div>
    </aside>

    <main v-if="service && product" class="pt-work-thread">
      <header>
        <div>
          <p>{{ service.service_ref }} · {{ product.name }} {{ product.model }}</p>
          <h2>{{ service.title }}</h2>
        </div>
        <div>
          <StatusBadge :status="service.status" />
          <button v-if="!service.assigned_to" class="pt-button primary small" @click="store.takeover(service.service_ref)"><UserCheck :size="16" /> 接管服务</button>
          <button v-else class="pt-button secondary small" @click="store.release(service.service_ref)"><UserMinus :size="16" /> 释放</button>
        </div>
      </header>

      <div class="pt-thread-notice">
        <ClipboardCheck :size="18" />
        <span><strong>当前下一步</strong>{{ service.next_action }}</span>
      </div>

      <section class="pt-staff-requests">
        <article v-for="request in service.requests" :key="request.request_id">
          <span>{{ request.title }}</span><StatusBadge :status="request.status" />
        </article>
      </section>

      <section class="pt-thread-events">
        <article v-for="event in service.events" :key="event.event_id" :class="{ 'is-staff-only': event.audience === 'staff' }">
          <div class="pt-event-marker">
            <MessageSquareText v-if="event.kind === 'message'" :size="15" />
            <BookOpen v-else-if="event.kind === 'resource'" :size="15" />
            <CheckCircle2 v-else :size="15" />
          </div>
          <div>
            <span><strong>{{ event.author }}</strong><time>{{ event.created_at }}</time></span>
            <p>{{ event.content }}</p>
            <button v-if="event.resource_id" class="pt-text-link" @click="store.openResource(event.resource_id, service.service_ref)">打开资料</button>
          </div>
        </article>
      </section>

      <form class="pt-staff-composer" @submit.prevent="reply">
        <textarea v-model="message" rows="3" aria-label="回复买家" :disabled="!service.assigned_to" :placeholder="service.assigned_to ? '回复会写入原服务，并对买家可见' : '接管后才能回复买家'" />
        <div>
          <span>{{ service.assigned_to ? `由 ${service.assigned_to} 回复` : '当前无人接管' }}</span>
          <button class="pt-button primary small" :disabled="!service.assigned_to || !message.trim()">发送 <Send :size="15" /></button>
        </div>
      </form>
    </main>

    <aside v-if="service && product" class="pt-resolution-panel">
      <header><div><p class="pt-kicker">RESOLUTION</p><h2>处理摘要</h2></div><StatusBadge :status="service.status" /></header>
      <form @submit.prevent="saveSummary">
        <label>已确认事实<textarea v-model="summaryForm.facts" rows="4" /></label>
        <label>缺失信息<textarea v-model="summaryForm.missing" rows="3" /></label>
        <label>承诺与下一步<textarea v-model="summaryForm.commitments" rows="3" /></label>
        <button class="pt-button secondary full">保存处理摘要</button>
      </form>

      <section class="pt-staff-resource">
        <div><p class="pt-kicker">PRODUCT ARCHIVE</p><h3>调取产品资料</h3></div>
        <button class="pt-product-mini" @click="store.openResource(productResources[0]?.resource_id ?? '')">
          <img :src="product.image_url" alt="">
          <span><strong>{{ product.name }}</strong><small>{{ product.model }} · {{ productResources.length }} 份资料</small></span>
          <PackageSearch :size="17" />
        </button>
        <label>
          推送资料
          <select v-model="selectedResource">
            <option v-for="resource in productResources" :key="resource.resource_id" :value="resource.resource_id">{{ resource.title }} · {{ resource.knowledge_type }}</option>
          </select>
        </label>
        <button class="pt-button secondary full" @click="store.pushResource(service.service_ref, selectedResource)"><FileText :size="16" /> 推送并记录版本</button>
      </section>

      <section class="pt-staff-actions">
        <button class="pt-button primary full" :disabled="!service.assigned_to" @click="proposalOpen = !proposalOpen">提出处理方案</button>
        <form v-if="proposalOpen" @submit.prevent="propose">
          <label>方案名称<input v-model="proposalTitle" required></label>
          <label>具体步骤与条件<textarea v-model="proposalDetail" rows="4" required /></label>
          <p>修改方案会生成新版本，并使旧确认失效。</p>
          <button class="pt-button primary full">发送方案给买家</button>
        </form>
      </section>
    </aside>
  </div>
</template>
