<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowUpRight, Check, FileUp, Headphones, RefreshCw, Send, Volume2 } from '@lucide/vue'
import { api, ApiError, usePortal } from './store'
import { date, label, type ServiceDetail } from './types'
const props = defineProps<{ serviceRef: string; staff?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const portal = usePortal()
const service = ref<ServiceDetail>()
const draft = ref('')
const tab = ref('conversation')
const busy = ref(false)
const error = ref('')
const connection = ref('connecting')
const useImages = ref(false)
const speaking = ref(false)
const note = ref('')
const facts = ref('')
const tried = ref('')
const promises = ref('')
const summaryDirty = ref(false)
const proposal = ref({ kind: 'troubleshoot', title: '', detail: '' })
const transferTo = ref('')
const members = ref<{ id: string; name: string }[]>([])
const ended = computed(() => service.value?.status === 'closed')
let stream: EventSource | undefined
let generation = 0
let refreshing = false
let needsRefresh = false
async function refresh() {
  if (refreshing) { needsRefresh = true; return }
  const current = generation
  refreshing = true
  try {
    const value = await api<ServiceDetail>(`/services/${props.serviceRef}`)
    if (current !== generation || (service.value && service.value.version > value.version)) return
    service.value = value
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
  generation++; stream?.close(); service.value = undefined; error.value = ''; draft.value = ''
  summaryDirty.value = false; note.value = ''; connection.value = 'connecting'
  const current = generation
  await refresh()
  if (current !== generation || !service.value) return
  stream = new EventSource(`/api/services/${props.serviceRef}/events`)
  stream.onopen = () => { connection.value = 'connected' }
  stream.onerror = () => { connection.value = 'reconnecting' }
  stream.addEventListener('changed', () => { void refresh(); emit('changed') })
  stream.addEventListener('expired', () => {
    stream?.close(); service.value = undefined; draft.value = ''
    connection.value = 'expired'; error.value = '登录已过期，请重新登录后继续'
  })
  if (props.staff) members.value = await api('/staff/members')
}, { immediate: true })
onBeforeUnmount(() => { generation++; stream?.close(); if ('speechSynthesis' in window) speechSynthesis.cancel() })

async function run(path: string, body: unknown): Promise<boolean> {
  if (busy.value) return false
  const current = generation
  busy.value = true; error.value = ''
  try {
    const result = await api<ServiceDetail>(`/services/${props.serviceRef}/${path}`, 'POST', body)
    if (current !== generation) return false
    if (!service.value || result.version >= service.value.version) service.value = result
    emit('changed')
    return true
  } catch (e) {
    if (current !== generation) return false
    error.value = (e as Error).message
    if (e instanceof ApiError && e.status === 409) await refresh()
    return false
  } finally { busy.value = false }
}
async function action(action: string, values: Record<string, unknown> = {}) {
  return run('actions', { action, expected_version: service.value!.version, ...values })
}
async function send() {
  if (!draft.value.trim()) return
  const ok = await run('messages', {
    content: draft.value, expected_version: service.value!.version, use_images: useImages.value,
  })
  if (ok) { draft.value = ''; useImages.value = false }
}
async function upload(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  const form = new FormData(); form.set('file', file)
  await run('attachments', form)
  input.value = ''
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
function speak(text: string) {
  if (!('speechSynthesis' in window)) { portal.notify('当前浏览器不支持朗读'); return }
  speechSynthesis.cancel()
  const speech = new SpeechSynthesisUtterance(text); speech.lang = 'zh-CN'
  speaking.value = true
  speech.onend = () => { speaking.value = false }
  speech.onerror = () => { speaking.value = false }
  speechSynthesis.speak(speech)
}
function stopSpeaking() {
  speechSynthesis.cancel()
  speaking.value = false
}
</script>

<template>
  <section v-if="service" class="service-panel" :class="{ 'staff-panel': staff }">
    <div class="service-main">
      <div class="detail-heading">
        <div><div class="eyebrow">{{ service.product }} / 服务记录</div><h1>{{ service.title }}</h1><p class="quiet">{{ date(service.created_at) }} 发起 · {{ date(service.updated_at) }} 更新</p></div>
        <span class="badge" :class="service.status">{{ label(service.status) }}</span>
      </div>
      <div v-if="staff" class="control-bar">
        <span>{{ service.staff?.lease_active ? `${service.staff.assignee} 正在处理` : '当前无人持有接管权' }}<small v-if="service.staff?.lease_active"> · 接管至 {{ date(service.staff.lease_until!) }}</small></span>
        <template v-if="!ended">
          <button v-if="!service.can_reply" class="button primary small" :disabled="busy || !!service.staff?.lease_active" @click="action('takeover')">接管服务</button>
          <template v-else><button class="button small" :disabled="busy" @click="action('renew')">续期</button><button class="button small" :disabled="busy" @click="action('release')">交回队列</button></template>
        </template>
      </div>
      <div class="next-action">
        <div class="eyebrow">{{ ended ? '处理结果' : '下一步' }}</div>
        <h2>{{ service.next_action }}</h2>
        <div v-if="!staff && !ended" class="button-row">
          <button v-if="!service.handoff" class="button small" :disabled="busy" @click="action('handoff')"><Headphones :size="16" /> 请求工作人员协助</button>
          <span v-else class="quiet">已进入人工服务流程</span>
          <button class="text-link" :disabled="busy" @click="action('close')"><Check :size="15" /> 确认问题已解决</button>
        </div>
        <RouterLink v-if="ended && !staff" to="/" class="text-link">有新问题？发起新服务 <ArrowUpRight :size="15" /></RouterLink>
      </div>
      <div v-if="error" class="error" role="alert">{{ error }}</div>
      <div v-if="service.tasks.length" class="task-stack">
        <article v-for="task in service.tasks" :key="task.id" class="task-card">
          <div class="section-heading"><h3>{{ task.title }}</h3><span class="badge" :class="task.status">{{ label(task.status) }}</span></div>
          <p class="preserve">{{ task.detail }}</p><p v-if="task.resolution" class="resolution">处理结果：{{ task.resolution }}</p>
          <p v-if="task.kind !== 'troubleshoot'" class="form-hint">确认仅记录本站申请。外部售后系统未接入，尚无外部受理结果。</p>
          <div v-if="!staff && !ended" class="button-row">
            <button v-if="task.status === 'awaiting_confirmation'" class="button primary small" :disabled="busy" @click="action('confirm', { task_id: task.id })">确认此方案</button>
            <button v-if="!['completed', 'cancelled'].includes(task.status)" class="text-link" :disabled="busy" @click="action('cancel_task', { task_id: task.id })">取消方案</button>
          </div>
          <form v-if="staff && service.can_reply && task.kind === 'troubleshoot' && task.status === 'in_progress'" class="inline-form" @submit.prevent="action('resolve_task', { task_id: task.id, text: note })"><input v-model="note" aria-label="排障结果说明" placeholder="填写已核实的排障结果" required><button class="button small" :disabled="busy">记录完成</button></form>
        </article>
      </div>
      <div class="tabs detail-tabs">
        <button v-for="item in [{ key: 'conversation', title: '沟通记录' }, { key: 'materials', title: `材料 ${service.attachments.length || ''}` }, { key: 'progress', title: '处理进度' }]" :key="item.key" :class="{ active: tab === item.key }" @click="tab = item.key">{{ item.title }}</button>
        <span class="live-status" :class="connection"><i />{{ connection === 'connected' ? '实时更新' : connection === 'expired' ? '登录过期' : '正在重连' }}</span>
        <button class="icon-button" aria-label="刷新服务" @click="refresh"><RefreshCw :size="15" /></button>
      </div>
      <button v-if="speaking" class="button small" @click="stopSpeaking">停止朗读</button>
      <div v-if="tab === 'conversation'" class="conversation">
        <ol class="messages" aria-label="沟通记录">
          <li v-for="m in service.messages" :key="m.id" class="message" :class="m.role">
            <div class="message-author"><strong>{{ { buyer: '买家', ai: 'AI 助手', human: '工作人员', system: '服务提示' }[m.role] }}</strong><time>{{ date(m.created_at) }}</time><button v-if="m.role !== 'buyer'" class="icon-button" aria-label="朗读这条回复" @click="speak(m.content)"><Volume2 :size="14" /></button></div>
            <p>{{ m.content }}</p>
            <details v-if="m.citations.length" class="citations"><summary>查看参考资料 · {{ m.citations.length }}</summary><a v-for="source in m.citations" :key="source.id" :href="source.url" target="_blank" rel="noopener noreferrer"><span>{{ source.title }}{{ source.page ? ` · 第 ${source.page} 页` : '' }} <ArrowUpRight :size="13" /></span><small>{{ source.content.slice(0, 220) }}…</small></a></details>
          </li>
        </ol>
        <form v-if="!ended" class="composer" @submit.prevent="send">
          <label class="sr-only" :for="`reply-${serviceRef}`">{{ staff ? '回复买家' : '补充问题或反馈结果' }}</label>
          <textarea :id="`reply-${serviceRef}`" v-model="draft" rows="3" maxlength="8000" :disabled="staff && !service.can_reply" :placeholder="staff && !service.can_reply ? '接管服务后可以回复买家' : '补充问题或反馈处理结果…'" required />
          <label v-if="!staff && portal.capabilities?.vision && service.attachments.some(a => a.mime.startsWith('image/'))" class="check-label"><input v-model="useImages" type="checkbox"> 将最新图片交给 AI 分析（会发送至模型服务）</label>
          <div class="composer-bottom"><label v-if="!staff" class="file-button"><FileUp :size="17" /> 添加材料<input type="file" accept="image/jpeg,image/png,image/webp,application/pdf" :disabled="busy" @change="upload"></label><span class="quiet">{{ staff ? '回复对买家可见' : '消息与材料保存在此项服务中' }}</span><button class="button primary small" :disabled="busy || !draft.trim() || !service.can_reply"><Send :size="15" />{{ busy ? '提交中…' : '发送' }}</button></div>
        </form>
      </div>
      <div v-else-if="tab === 'materials'" class="materials">
        <div class="section-heading"><p>图片、购买凭证及其他相关资料</p><label v-if="!ended && !staff" class="file-button button small"><FileUp :size="16" /> 上传材料<input type="file" accept="image/jpeg,image/png,image/webp,application/pdf" :disabled="busy" @change="upload"></label></div>
        <p class="form-hint">支持 JPG、PNG、WebP、PDF；每个文件不超过 10 MB。上传成功不表示已识别或核验。</p>
        <div v-if="!service.attachments.length" class="empty">还没有上传材料。</div>
        <a v-for="a in service.attachments" :key="a.id" :href="a.url" class="attachment-row" target="_blank" rel="noopener"><FileUp :size="19" /><span>{{ a.name }}<small>{{ Math.ceil(a.size / 1024) }} KB · {{ date(a.created_at) }}</small></span><ArrowUpRight :size="17" /></a>
      </div>
      <ol v-else class="timeline"><li v-for="e in service.events" :key="e.id"><time>{{ date(e.created_at) }}</time><p>{{ e.detail }}</p></li></ol>
      <div v-if="ended && !staff" class="rating"><p>{{ service.rating ? `你的评价：${service.rating} / 5` : '这次服务体验如何？' }}</p><button v-for="n in 5" :key="n" class="button small" :class="{ primary: service.rating === n }" :disabled="busy" @click="action('rate', { rating: n })">{{ n }} 分</button></div>
    </div>
    <aside v-if="staff" class="staff-inspector">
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
  <div v-else class="empty" role="status">正在读取服务…</div>
</template>
