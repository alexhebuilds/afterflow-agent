<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import {
  ArrowLeft,
  Bot,
  BookOpen,
  Check,
  CircleHelp,
  Clock3,
  FileText,
  ImagePlus,
  PanelRight,
  Send,
  UserRound,
  X,
  XCircle,
} from '@lucide/vue'
import { RouterLink, useRoute } from 'vue-router'
import { useCatalogStore } from '../catalog'
import StatusBadge from '../components/StatusBadge.vue'
import { usePrototypeStore } from '../store'
import type { ServiceEvent } from '../types'

const store = usePrototypeStore()
const catalog = useCatalogStore()
const route = useRoute()
const message = ref('')
const attachments = ref<string[]>([])
const tab = ref<'process' | 'resources'>('process')
const contextOpen = ref(false)
const rating = ref(0)
const messageList = ref<HTMLElement>()
const service = computed(() => store.serviceByRef(String(route.params.ref)))
const product = computed(() => service.value ? catalog.productById(service.value.product_id) : undefined)
const buyerEvents = computed(() => service.value?.events.filter(event => event.audience !== 'staff') ?? [])
const requestLabels: Record<string, string> = {
  troubleshooting: '故障排查',
  warranty: '质保核验',
  repair: '寄修申请',
  return: '退货申请',
  '故障排查': '故障排查',
  '质保核验': '质保核验',
  '寄修申请': '寄修申请',
  '退货申请': '退货申请',
  '使用咨询': '使用咨询',
}

function eventRole(event: ServiceEvent) {
  if (event.author === '你') return 'user'
  if (event.author === '系统') return 'system'
  if (event.author.includes('工作人员')) return 'staff'
  return 'agent'
}

async function scrollToLatest() {
  await nextTick()
  if (messageList.value) messageList.value.scrollTop = messageList.value.scrollHeight
}

function sendMessage() {
  if (!service.value || !message.value.trim()) return
  store.addMessage(service.value.service_ref, message.value)
  message.value = ''
  attachments.value = []
}

function selectAttachments(event: Event) {
  const input = event.target as HTMLInputElement
  attachments.value = Array.from(input.files ?? []).map(file => file.name)
  input.value = ''
}

function removeAttachment(index: number) {
  attachments.value.splice(index, 1)
}

function cancelService() {
  if (!service.value || !window.confirm('确认取消这条服务？已有记录会保留，未完成诉求将标记为已取消。')) return
  store.cancelService(service.value.service_ref)
  store.notify('服务已取消')
}

onMounted(() => {
  void catalog.ensureResources()
  void scrollToLatest()
})

watch(() => buyerEvents.value.length, () => {
  void scrollToLatest()
})

watch(tab, value => {
  if (value === 'process') void scrollToLatest()
})

watch(messageList, value => {
  if (value) void scrollToLatest()
}, { flush: 'post' })
</script>

<template>
  <div v-if="service && product" class="pt-agent-page">
    <div class="pt-agent-topline">
      <RouterLink to="/prototype/services" class="pt-back-link"><ArrowLeft :size="16" /> 我的服务</RouterLink>
      <button class="pt-context-toggle" :aria-expanded="contextOpen" @click="contextOpen = !contextOpen">
        <PanelRight :size="17" /> 服务上下文
      </button>
    </div>

    <section class="pt-agent-shell">
      <main class="pt-service-main pt-agent-main">
        <header class="pt-agent-header">
          <img :src="product.image_url" :alt="product.name">
          <div class="pt-agent-title">
            <span>{{ product.name }} · {{ product.model }}</span>
            <h1>{{ service.title }}</h1>
          </div>
          <StatusBadge :status="service.status" />
        </header>

        <nav class="pt-agent-tabs" aria-label="服务详情">
          <button :class="{ active: tab === 'process' }" @click="tab = 'process'">对话</button>
          <button :class="{ active: tab === 'resources' }" @click="tab = 'resources'">相关资料 <span>{{ service.resource_refs.length }}</span></button>
        </nav>

        <section v-if="tab === 'process'" ref="messageList" class="pt-timeline pt-agent-messages" aria-label="服务对话">
          <div class="pt-chat-date"><span>本次服务</span></div>

          <article
            v-for="event in buyerEvents"
            :key="event.event_id"
            class="pt-agent-message"
            :class="[`is-${eventRole(event)}`, `kind-${event.kind}`]"
          >
            <div class="pt-event-marker">
              <UserRound v-if="eventRole(event) === 'user' || eventRole(event) === 'staff'" :size="17" />
              <Clock3 v-else-if="eventRole(event) === 'system'" :size="16" />
              <Bot v-else :size="17" />
            </div>
            <div class="pt-event-content">
              <div class="pt-message-meta"><strong>{{ event.author }}</strong><time>{{ event.created_at }}</time></div>
              <div class="pt-message-bubble">
                <p>{{ event.content }}</p>
                <button v-if="event.resource_id" class="pt-agent-resource-card" @click="store.openResource(event.resource_id, service.service_ref)">
                  <span><BookOpen :size="17" /></span>
                  <span>
                    <small>推荐资料</small>
                    <strong>{{ catalog.resourceById(event.resource_id)?.title || '正在加载官方资料' }}</strong>
                  </span>
                  <span>打开资料</span>
                </button>
              </div>
            </div>
          </article>

          <article class="pt-next-action pt-agent-action" :class="{ done: service.status === 'completed' }">
            <div class="pt-action-index">{{ service.status === 'completed' ? '✓' : '01' }}</div>
            <div>
              <p class="pt-kicker">CURRENT ACTION</p>
              <h2>{{ service.next_action }}</h2>
              <p v-if="service.status === 'waiting_user'">完成操作后选择真实结果。阅读资料不会自动完成该步骤。</p>
            </div>
            <div v-if="service.status === 'waiting_user' && !service.proposal" class="pt-action-buttons">
              <button class="pt-button primary" @click="store.setTroubleshootingResult(service.service_ref, 'resolved')"><Check :size="17" /> 已解决</button>
              <button class="pt-button secondary" @click="store.setTroubleshootingResult(service.service_ref, 'unresolved')"><XCircle :size="17" /> 未解决</button>
              <button class="pt-button ghost" @click="store.setTroubleshootingResult(service.service_ref, 'help')"><CircleHelp :size="17" /> 需要帮助</button>
            </div>
            <div v-else-if="service.proposal?.status === 'approved'" class="pt-proposal-confirm">
              <span>方案 v{{ service.proposal.version }} · 已通过必要复核</span>
              <button class="pt-button primary" @click="store.confirmProposal(service.service_ref)">确认此方案</button>
            </div>
          </article>
        </section>

        <section v-else class="pt-linked-resources pt-agent-resources">
          <header>
            <p class="pt-kicker">SERVICE SOURCES</p>
            <h2>这次服务引用的资料</h2>
            <p>查阅记录与排障执行结果分别保存。</p>
          </header>
          <button v-for="resourceId in service.resource_refs" :key="resourceId" @click="store.openResource(resourceId, service.service_ref)">
            <FileText :size="21" />
            <div>
              <strong>{{ catalog.resourceById(resourceId)?.title || '正在加载官方资料' }}</strong>
              <p>eufy 官方支持站 · {{ catalog.resourceById(resourceId)?.knowledge_type || '读取中' }}</p>
            </div>
            <span>{{ service.read_resources.includes(resourceId) ? '已查阅' : '未查阅' }}</span>
          </button>
          <div v-if="!service.resource_refs.length" class="pt-empty-state compact">
            <BookOpen :size="24" /><p>暂未关联资料</p>
          </div>
        </section>

        <form v-if="tab === 'process' && !['completed', 'cancelled'].includes(service.status)" class="pt-message-composer pt-agent-composer" @submit.prevent="sendMessage">
          <div v-if="attachments.length" class="pt-attachment-list">
            <span v-for="(attachment, index) in attachments" :key="`${attachment}-${index}`">
              {{ attachment }}
              <button type="button" :aria-label="`移除 ${attachment}`" @click="removeAttachment(index)"><X :size="13" /></button>
            </span>
          </div>
          <div class="pt-composer-shell">
            <label class="pt-composer-attach" title="添加图片或视频">
              <ImagePlus :size="20" />
              <span class="pt-sr-only">添加图片或视频材料</span>
              <input type="file" multiple accept="image/*,video/*" @change="selectAttachments">
            </label>
            <label class="pt-sr-only" for="service-message">回复迹序助手</label>
            <textarea
              id="service-message"
              v-model="message"
              rows="2"
              placeholder="回复迹序助手，补充现象或执行结果"
              @keydown.enter.exact.prevent="sendMessage"
            />
            <button class="pt-agent-send" :disabled="!message.trim()" type="submit" aria-label="发送消息" title="发送消息"><Send :size="18" /></button>
          </div>
        </form>

        <section v-if="service.status === 'completed'" class="pt-rating">
          <div><p class="pt-kicker">SERVICE FEEDBACK</p><h2>这次服务解决了问题吗？</h2></div>
          <div>
            <button v-for="score in 5" :key="score" :class="{ active: rating === score }" @click="rating = score; store.notify(`已记录 ${score} 分评价`)">{{ score }} 分</button>
          </div>
        </section>
      </main>

      <aside class="pt-service-aside pt-agent-context" :class="{ 'is-open': contextOpen }">
        <header>
          <div>
            <p class="pt-kicker">SERVICE CONTEXT</p>
            <h2>服务上下文</h2>
          </div>
          <StatusBadge :status="service.status" />
        </header>

        <section class="pt-context-product">
          <img :src="product.image_url" alt="">
          <div><strong>{{ product.name }}</strong><span>{{ product.model }} · {{ service.service_ref }}</span></div>
        </section>

        <section class="pt-context-summary">
          <h3>当前摘要</h3>
          <dl>
            <div><dt>已确认</dt><dd>{{ service.summary.facts }}</dd></div>
            <div><dt>待补充</dt><dd>{{ service.summary.missing }}</dd></div>
            <div><dt>后续承诺</dt><dd>{{ service.summary.commitments }}</dd></div>
          </dl>
        </section>

        <section>
          <h3>并行诉求</h3>
          <div class="pt-request-list">
            <article v-for="request in service.requests" :key="request.request_id">
              <span class="pt-request-state"><Check v-if="request.status === 'completed'" :size="14" /></span>
              <div>
                <strong>{{ requestLabels[request.type] ?? request.title }}</strong>
                <StatusBadge :status="request.status" />
                <p v-if="request.missing.length">待补：{{ request.missing.join('、') }}</p>
                <p v-if="request.result">{{ request.result }}</p>
              </div>
            </article>
          </div>
        </section>

        <section v-if="service.proposal" class="pt-proposal-panel">
          <p class="pt-kicker">PROPOSAL · V{{ service.proposal.version }}</p>
          <h3>{{ service.proposal.title }}</h3>
          <p>{{ service.proposal.detail }}</p>
          <StatusBadge :status="service.proposal.status" />
        </section>

        <section class="pt-contact-panel">
          <UserRound :size="21" />
          <div>
            <strong>{{ service.assigned_to ? `工作人员 ${service.assigned_to}` : '需要工作人员协助？' }}</strong>
            <p>{{ service.assigned_to ? '已在同一服务中接手，可继续对话。' : '人工会继承当前事实、材料与已做步骤。' }}</p>
          </div>
          <button v-if="!service.assigned_to && !service.handoff_requested && !['completed', 'cancelled'].includes(service.status)" class="pt-button secondary full" @click="store.requestHandoff(service.service_ref)">请求工作人员协助</button>
          <StatusBadge v-else-if="service.handoff_requested && !service.assigned_to" status="waiting_human" />
        </section>

        <button v-if="!['completed', 'cancelled'].includes(service.status)" class="pt-danger-link" @click="cancelService">取消这条服务</button>
      </aside>
    </section>
  </div>

  <div v-else class="pt-page pt-empty-state">
    <h1>服务不存在</h1>
    <p>原型中没有找到这个服务编号。</p>
    <RouterLink to="/prototype/services" class="pt-button primary">返回我的服务</RouterLink>
  </div>
</template>
