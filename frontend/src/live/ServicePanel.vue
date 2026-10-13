<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowLeft, ArrowUpRight, Check, FileUp, Headphones, MoreVertical, RefreshCw, Send, ShieldCheck, Volume2 } from '@lucide/vue'
import { api, apiUrl, ApiError, usePortal } from './store'
import { date, label, type ServiceDetail } from './types'
const props = defineProps<{ serviceRef: string; staff?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const portal = usePortal()
const service = ref<ServiceDetail>()
const draft = ref('')
const tab = ref('conversation')
const busy = ref(false)
const confirming = ref(false)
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
const materialValue = ref('')
const orderRef = ref('')
const proofId = ref('')
const reviewNote = ref('')
const purchase = ref({ product: 'T2080', country: '', seller_name: '', purchase_date: '',
  warranty_end_date: '', policy_source_id: '' })
const correctionField = ref('product')
const correctionValue = ref('')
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
  stream = new EventSource(apiUrl(`/services/${props.serviceRef}/events`))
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
            if (retry.version >= service.value.version) service.value = retry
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
  if (await run('materials', { expected_version: service.value!.version, field, value,
    redacted: field === 'address' })) materialValue.value = ''
}
async function feedback(result: string) {
  const card = service.value!.action_card!
  await run('step-feedback', { expected_version: service.value!.version,
    task_id: card.task_id, step_id: card.step_id, result })
}
async function confirmCase() {
  if (busy.value || confirming.value) return
  confirming.value = true
  const current = generation
  const version = service.value!.version
  const card = service.value!.action_card!
  try {
    const challenge = await api<{ token: string }>(`/services/${props.serviceRef}/confirmation-challenge`,
      'POST', { expected_version: version, proposal_id: card.id, proposal_hash: card.hash })
    if (current !== generation) return
    await run('confirm-case', { expected_version: version, proposal_id: card.id,
      proposal_hash: card.hash, confirmation_token: challenge.token, confirmed: true })
  } catch (e) {
    if (current !== generation) return
    error.value = (e as Error).message
    if (e instanceof ApiError && e.status === 409) await refresh()
  } finally { confirming.value = false }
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
        <RouterLink v-if="!staff" to="/support/services" class="detail-back" aria-label="返回我的服务"><ArrowLeft :size="17" /></RouterLink>
        <img v-if="!staff" class="detail-product-image" src="/pixso/product-s1-scene.png" alt="">
        <div class="detail-title"><div class="eyebrow">{{ service.product }} / 服务记录</div><h1>{{ service.title }}</h1><p class="quiet">{{ date(service.created_at) }} 发起 · {{ date(service.updated_at) }} 更新</p></div>
        <div class="detail-heading-actions"><span class="badge" :class="service.status">{{ label(service.status) }}</span><button v-if="!staff" class="icon-button" aria-label="更多服务操作"><MoreVertical :size="17" /></button></div>
      </div>
      <div v-if="!staff" class="buyer-progress">
        <div class="mobile-next">下一步：{{ service.next_action }}</div>
        <ol>
          <li class="done"><i />已登记</li>
          <li class="done"><i />已受理</li>
          <li class="active"><i />处理中</li>
          <li :class="{ done: ended }"><i />已完成</li>
        </ol>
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
        <RouterLink v-if="ended && !staff" to="/support/start" class="text-link">有新问题？发起新服务 <ArrowUpRight :size="15" /></RouterLink>
      </div>
      <div v-if="error" class="error" role="alert">{{ error }}</div>
      <div v-if="service.run && !ended" class="run-progress" aria-live="polite">
        <span>{{ service.handoff ? '等待工作人员' : label(service.run.public_stage) }}</span>
        <div class="button-row">
          <button v-if="!staff && ['pending', 'running'].includes(service.run.run_status)" class="text-link" :disabled="busy" @click="runControl('cancel-run')">停止本轮处理</button>
          <button v-if="!staff && !service.handoff && ['failed', 'cancelled'].includes(service.run.run_status)" class="button small" :disabled="busy" @click="runControl('retry-run')">重试此轮处理</button>
          <button v-if="staff && service.can_reply" class="text-link" :disabled="busy" @click="runControl('resume-ai')">明确交还 AI 继续</button>
          <a v-if="staff" :href="apiUrl(`/services/${serviceRef}/runs/${service.run.run_id}/archive`)" target="_blank" rel="noopener" class="text-link">查看运行归档</a>
        </div>
      </div>
      <article v-if="!staff && service.action_card && !ended" class="task-card action-card" :class="`action-${service.action_card.kind}`">
        <template v-if="service.action_card.kind === 'field'">
          <h3>补充当前所需信息</h3>
          <div v-if="service.action_card.options?.length" class="button-row">
            <button v-for="option in service.action_card.options" :key="option.value" class="button small" :disabled="busy" @click="submitMaterial(option.value)">{{ option.label }}</button>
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
        <template v-else-if="service.action_card.kind === 'step'">
          <h3>当前排障步骤</h3><p>{{ service.action_card.instruction }}</p>
          <p class="quiet">观察：{{ service.action_card.expected_observation }}</p><p class="form-hint">停止条件：{{ service.action_card.stop_condition }}</p>
          <div class="button-row"><button class="button primary small" :disabled="busy" @click="feedback('resolved')">已恢复</button><button class="button small" :disabled="busy" @click="feedback('not_resolved')">仍未恢复</button><button class="text-link" :disabled="busy" @click="feedback('not_tried')">尚未尝试</button><button class="text-link" :disabled="busy" @click="feedback('unsafe')">无法安全执行</button></div>
        </template>
        <template v-else>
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
      <article v-for="item in service.cases" :key="item.id" class="task-card">
        <div class="section-heading"><h3>{{ label(item.action_type) }}</h3><span class="badge">{{ label(item.status) }}</span></div>
        <p>{{ item.summary }}</p><p v-if="item.latest_note" class="resolution">工作人员办理反馈：{{ item.latest_note }}</p><p class="quiet">{{ item.case_ref }} · {{ label(item.status) }}</p>
        <div v-if="staff && !ended" class="button-row"><button class="button small" :disabled="busy" @click="reviewCase(item.id, item.version, 'claim')">领取办理任务</button><button class="text-link" :disabled="busy || !reviewNote.trim()" @click="reviewCase(item.id, item.version, 'request_material')">要求补充材料</button><button class="text-link" :disabled="busy || !reviewNote.trim()" @click="reviewCase(item.id, item.version, 'reject')">记录审核拒绝</button><button class="text-link" :disabled="busy" @click="reviewCase(item.id, item.version, 'release')">交回办理队列</button></div>
      </article>
      <details v-if="!staff && !ended" class="task-card">
        <summary>更正已提供的信息</summary>
        <form class="stack" @submit.prevent="correctMaterial">
          <label>需要更正的信息<select v-model="correctionField"><option value="product">产品型号</option><option value="order_ref">订单编号</option><option value="sn">序列号 SN</option><option value="country">购买国家</option><option value="seller">购买商家</option><option value="address">脱敏收货地址</option></select></label>
          <label>更正后的内容<input v-model="correctionValue" required maxlength="400" :placeholder="correctionField === 'product' ? '例如 T2080' : correctionField === 'address' ? '上海市 ***' : '填写确认后的信息'"></label>
          <p class="form-hint">更正后会重新核验办理条件。</p><button class="button small" :disabled="busy">保存更正</button>
        </form>
        <button class="text-link" :disabled="busy" @click="runControl('revoke-order-access')">撤回订单查询授权</button>
      </details>
      <div v-if="service.tasks.length" class="task-stack">
        <article v-for="task in service.tasks" :key="task.id" class="task-card">
          <div class="section-heading"><h3>{{ task.title }}</h3><span class="badge" :class="task.status">{{ label(task.status) }}</span></div>
          <p class="preserve">{{ task.detail }}</p><p v-if="task.resolution" class="resolution">处理结果：{{ task.resolution }}</p>
          <p v-if="!['troubleshoot', 'usage', 'logistics', 'policy', 'complaint', 'human_request'].includes(task.kind)" class="form-hint">确认仅记录本站申请。外部售后系统未接入，尚无外部受理结果。</p>
          <div v-if="!staff && !ended && task.origin !== 'agent'" class="button-row">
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
            <div class="message-author"><strong>{{ { buyer: '买家', ai: 'AI 助手', human: '工作人员', system: '服务提示' }[m.role] }}</strong><time>{{ date(m.created_at) }}</time><button v-if="m.role !== 'buyer'" class="icon-button" aria-label="朗读这条回复" title="朗读这条回复" @click="speak(m.content)"><Volume2 :size="14" /></button></div>
            <p>{{ m.content }}</p>
            <details v-if="m.citations.length" class="citations"><summary>查看参考资料 · {{ m.citations.length }}</summary><a v-for="source in m.citations" :key="source.id" :href="source.url" target="_blank" rel="noopener noreferrer"><span>{{ source.title }}{{ source.page ? ` · 第 ${source.page} 页` : '' }} <ArrowUpRight :size="13" /></span><small>{{ source.content.slice(0, 220) }}…</small></a></details>
          </li>
        </ol>
        <form v-if="!ended" class="composer" @submit.prevent="send">
          <label class="sr-only" :for="`reply-${serviceRef}`">{{ staff ? '回复买家' : '补充问题或反馈结果' }}</label>
          <textarea :id="`reply-${serviceRef}`" v-model="draft" rows="3" maxlength="8000" :disabled="staff && !service.can_reply" :placeholder="staff && !service.can_reply ? '接管服务后可以回复买家' : '补充问题或反馈处理结果…'" required />
          <label v-if="!staff && portal.capabilities?.vision && service.attachments.some(a => a.mime.startsWith('image/'))" class="check-label"><input v-model="useImages" type="checkbox"> 将最新图片交给 AI 分析（会发送至模型服务）</label>
          <div class="composer-bottom"><label v-if="!staff" class="file-button"><FileUp :size="17" /> 添加材料<input type="file" accept="image/jpeg,image/png,image/webp,application/pdf,video/mp4,video/webm" :disabled="busy" @change="upload"></label><span class="quiet">{{ staff ? '回复对买家可见' : '消息与材料保存在此项服务中' }}</span><button class="button primary small" :disabled="busy || !draft.trim() || !service.can_reply"><Send :size="15" />{{ busy ? '提交中…' : '发送' }}</button></div>
        </form>
      </div>
      <div v-else-if="tab === 'materials'" class="materials">
        <div class="section-heading"><p>图片、故障短片、购买凭证及其他相关资料</p><label v-if="!ended && !staff" class="file-button button small"><FileUp :size="16" /> 上传材料<input type="file" accept="image/jpeg,image/png,image/webp,application/pdf,video/mp4,video/webm" :disabled="busy" @change="upload"></label></div>
        <p class="form-hint">支持 JPG、PNG、WebP、PDF、MP4、WebM；每个文件不超过 10 MB。上传成功不表示已识别或核验。</p>
        <div v-if="!service.attachments.length" class="empty">还没有上传材料。</div>
        <a v-for="a in service.attachments" :key="a.id" :href="a.url" class="attachment-row" target="_blank" rel="noopener"><FileUp :size="19" /><span>{{ a.name }}<small>{{ Math.ceil(a.size / 1024) }} KB · {{ date(a.created_at) }}</small></span><ArrowUpRight :size="17" /></a>
      </div>
      <ol v-else class="timeline"><li v-for="e in service.events" :key="e.id"><time>{{ date(e.created_at) }}</time><p>{{ e.detail }}</p></li></ol>
      <div v-if="ended && !staff" class="rating"><p>{{ service.rating ? `你的评价：${service.rating} / 5` : '这次服务体验如何？' }}</p><button v-for="n in 5" :key="n" class="button small" :class="{ primary: service.rating === n }" :disabled="busy" @click="action('rate', { rating: n })">{{ n }} 分</button></div>
    </div>
    <aside v-if="!staff" class="buyer-context-panel" aria-label="服务上下文">
      <div class="context-heading"><div><div class="eyebrow">SERVICE CONTEXT</div><h2>服务上下文</h2></div><span class="badge" :class="service.status">{{ label(service.status) }}</span></div>
      <div class="context-product-card"><img src="/pixso/product-s1-scene.png" alt=""><div><strong>eufy S1 Pro</strong><span>T2080 · {{ service.service_ref }}</span></div></div>
      <section><h2>当前状态</h2><span class="badge" :class="service.status">{{ label(service.status) }}</span><p>{{ service.next_action }}</p></section>
      <section><h2>处理事项</h2><div v-if="!service.tasks.length && !service.cases.length" class="quiet">当前没有额外待办</div><article v-for="task in service.tasks" :key="task.id" class="context-task"><strong>{{ task.title }}</strong><span class="badge" :class="task.status">{{ label(task.status) }}</span><p>{{ task.resolution || task.detail }}</p></article><article v-for="item in service.cases" :key="item.id" class="context-task"><strong>{{ label(item.action_type) }}</strong><span class="badge">{{ label(item.status) }}</span><p>{{ item.summary }}</p></article></section>
      <section class="context-privacy"><ShieldCheck :size="17" /><p>仅展示买家可见状态；内部备注、规则和审计信息不会在这里出现。</p></section>
    </aside>
    <aside v-if="staff" class="staff-inspector">
      <details open><summary>证据与业务核验</summary>
        <p v-for="item in service.staff?.evidence" :key="item.field" class="quiet">{{ item.field }} · {{ item.status }} · v{{ item.version }}</p>
        <form @submit.prevent="grantOrder"><label>核验订单编号<input v-model="orderRef" required maxlength="64"></label><label>归属核验凭证<select v-model="proofId" required><option value="" disabled>选择材料</option><option v-for="a in service.attachments" :key="a.id" :value="a.id">{{ a.name }}</option></select></label><label>核验与办理说明<textarea v-model="reviewNote" required minlength="5" rows="3" /></label><p class="form-hint">办理反馈会显示给买家。</p><button class="button small full" :disabled="busy || !service.can_reply">确认归属并签发查询授权</button></form>
        <p class="form-hint">签发前须核实凭证与订单主体一致。完成后明确交还 AI 继续。</p>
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
  <div v-else class="empty" role="status">正在读取服务…</div>
</template>
