import { defineStore } from 'pinia'
import { useCatalogStore } from './catalog'
import { createInitialState } from './data'
import type { BuyerProfile, CreateServiceInput, KnowledgeStatus, PrototypeRole, PrototypeState, Service } from './types'

const STORAGE_KEY = 'traceweave-prototype-v2'
const LEGACY_STORAGE_KEY = 'traceweave-prototype-v1'
const S1_PRO_ID = 'a085g00000GjKGLAA3'
const RESOURCE_ID_MIGRATION: Record<string, string> = {
  'res-s1-manual': 'download-91c848f17038d50ecc8d',
  'res-s1-roller': 'video-d9cce15fd8333f731eb3',
  'res-s1-error': 'article-11d1ff4edd53407199c9',
  'res-warranty': 'article-48ce32e8ec7741594c87',
}

function cloneInitialState() {
  return structuredClone(createInitialState())
}

function nowLabel() {
  return new Intl.DateTimeFormat('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date())
}

function makeId(prefix: string) {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
}

function migrateResourceId(resourceId: string) {
  return RESOURCE_ID_MIGRATION[resourceId] ?? resourceId
}

function migrateBusinessState(saved: Partial<PrototypeState>): Partial<PrototypeState> {
  const migrated: Partial<PrototypeState> = {}
  const services = saved.services?.map(service => ({
    ...service,
    product_id: service.product_id === 's1-pro-t2080' ? S1_PRO_ID : service.product_id,
    resource_refs: service.resource_refs.map(migrateResourceId),
    read_resources: service.read_resources.map(migrateResourceId),
    events: service.events.map(event => ({
      ...event,
      resource_id: event.resource_id ? migrateResourceId(event.resource_id) : undefined,
    })),
  }))
  const orders = saved.orders?.map(order => ({
    ...order,
    product_id: order.product_id === 's1-pro-t2080' ? S1_PRO_ID : order.product_id,
  }))
  if (saved.role) migrated.role = saved.role
  if (services) migrated.services = services
  if (orders) migrated.orders = orders
  if (saved.knowledge) migrated.knowledge = saved.knowledge
  if (saved.profile) migrated.profile = saved.profile
  return migrated
}

export const usePrototypeStore = defineStore('prototype', {
  state: (): PrototypeState & { hydrated: boolean; notice: string } => ({
    ...cloneInitialState(),
    hydrated: false,
    notice: '',
  }),
  getters: {
    serviceByRef: state => (serviceRef: string) => state.services.find(service => service.service_ref === serviceRef),
    activeServices: state => state.services.filter(service => !['completed', 'cancelled'].includes(service.status)),
  },
  actions: {
    hydrate() {
      if (this.hydrated) return
      const saved = localStorage.getItem(STORAGE_KEY) ?? localStorage.getItem(LEGACY_STORAGE_KEY)
      if (saved) {
        try {
          const parsed = JSON.parse(saved) as Partial<PrototypeState>
          Object.assign(this, migrateBusinessState(parsed))
          localStorage.removeItem(LEGACY_STORAGE_KEY)
        } catch {
          localStorage.removeItem(STORAGE_KEY)
          localStorage.removeItem(LEGACY_STORAGE_KEY)
        }
      }
      this.hydrated = true
      this.persist()
    },
    persist() {
      const snapshot: PrototypeState = {
        role: this.role,
        services: this.services,
        orders: this.orders,
        knowledge: this.knowledge,
        profile: this.profile,
      }
      localStorage.setItem(STORAGE_KEY, JSON.stringify(snapshot))
    },
    notify(message: string) {
      this.notice = message
      window.setTimeout(() => {
        if (this.notice === message) this.notice = ''
      }, 3200)
    },
    reset() {
      const clean = cloneInitialState()
      Object.assign(this, clean)
      this.persist()
      this.notify('已恢复初始示例内容')
    },
    setRole(role: PrototypeRole) {
      this.role = role
      this.persist()
    },
    openResource(resourceId: string, serviceRef?: string) {
      if (serviceRef) {
        const service = this.serviceByRef(serviceRef)
        if (service && !service.read_resources.includes(resourceId)) {
          service.read_resources.push(resourceId)
          this.persist()
        }
      }
      void useCatalogStore().openResource(resourceId)
    },
    createService(input: CreateServiceInput) {
      const timestamp = nowLabel()
      const serial = String(this.services.length + 19).padStart(3, '0')
      const service: Service = {
        service_ref: `TW-20260927-${serial}`,
        product_id: input.product_id,
        title: input.title.trim(),
        source: input.source,
        status: 'waiting_user',
        next_action: '请补充问题出现的时间、频率和现场照片或视频',
        updated_at: timestamp,
        requests: [{
          request_id: makeId('req'),
          type: input.intent,
          title: input.intent,
          status: 'todo',
          missing: ['问题发生时间', '现场证据'],
        }],
        events: [
          {
            event_id: makeId('evt'),
            kind: 'message',
            author: '你',
            content: input.title.trim(),
            created_at: timestamp,
            audience: 'all',
          },
          {
            event_id: makeId('evt'),
            kind: 'system',
            author: '迹序助手',
            content: '已建立服务轨迹。示例原型不会调用模型，后续将由理解与编排接口返回结构化判断。',
            created_at: timestamp,
            audience: 'all',
          },
        ],
        resource_refs: [...(input.resource_ids ?? [])],
        read_resources: [...(input.resource_ids ?? [])],
        handoff_requested: false,
        summary: {
          facts: input.title.trim(),
          missing: '问题发生时间、频率和现场证据。',
          commitments: '收到信息后继续排查并给出明确下一步。',
        },
      }
      this.services.unshift(service)
      this.persist()
      return service.service_ref
    },
    addMessage(serviceRef: string, content: string, author = '你') {
      const service = this.serviceByRef(serviceRef)
      if (!service || !content.trim()) return
      service.events.push({
        event_id: makeId('evt'),
        kind: 'message',
        author,
        content: content.trim(),
        created_at: nowLabel(),
        audience: 'all',
      })
      service.updated_at = nowLabel()
      if (author === '你') {
        service.status = service.assigned_to ? 'processing' : 'waiting_user'
        service.next_action = service.assigned_to ? '工作人员已收到补充信息，正在继续处理' : '补充信息已记录，等待下一步判断'
      }
      this.persist()
    },
    setTroubleshootingResult(serviceRef: string, result: 'resolved' | 'unresolved' | 'help') {
      const service = this.serviceByRef(serviceRef)
      if (!service) return
      const request = service.requests.find(item => item.type === 'troubleshooting')
      const labels = {
        resolved: '完成检查后，设备已恢复正常',
        unresolved: '已完成建议步骤，但问题仍然存在',
        help: '执行该步骤时需要工作人员协助',
      }
      service.events.push({
        event_id: makeId('evt'),
        kind: 'task',
        author: '你',
        content: labels[result],
        created_at: nowLabel(),
        audience: 'all',
      })
      if (result === 'resolved' && request) {
        request.status = 'completed'
        request.result = labels[result]
        service.status = service.requests.every(item => ['completed', 'cancelled'].includes(item.status)) ? 'completed' : 'processing'
        service.next_action = service.status === 'completed' ? '所有诉求已处理，可确认结束并评价' : '排障已完成，仍有其他诉求需要继续处理'
      } else if (result === 'help') {
        service.handoff_requested = true
        service.status = 'waiting_human'
        service.next_action = '已请求工作人员协助，接手前可继续补充信息'
      } else {
        service.status = 'processing'
        service.next_action = '结果已记录，正在生成下一步排查建议'
      }
      this.persist()
    },
    requestHandoff(serviceRef: string) {
      const service = this.serviceByRef(serviceRef)
      if (!service) return
      service.handoff_requested = true
      service.status = 'waiting_human'
      service.next_action = '等待工作人员接手，期间可继续补充问题信息'
      service.events.push({
        event_id: makeId('evt'),
        kind: 'system',
        author: '系统',
        content: '已提交人工协助请求。请求人工不代表已经接管。',
        created_at: nowLabel(),
        audience: 'all',
      })
      this.persist()
    },
    takeover(serviceRef: string) {
      const service = this.serviceByRef(serviceRef)
      if (!service) return
      service.assigned_to = '林然'
      service.handoff_requested = true
      service.status = 'processing'
      service.next_action = '工作人员林然正在处理，等待进一步回复'
      service.events.push({
        event_id: makeId('evt'),
        kind: 'system',
        author: '系统',
        content: '工作人员林然已接手，自动回复已暂停。',
        created_at: nowLabel(),
        audience: 'all',
      })
      this.persist()
    },
    release(serviceRef: string) {
      const service = this.serviceByRef(serviceRef)
      if (!service) return
      service.assigned_to = undefined
      service.status = 'waiting_human'
      service.next_action = '等待其他工作人员接手'
      this.persist()
    },
    updateSummary(serviceRef: string, summary: Service['summary']) {
      const service = this.serviceByRef(serviceRef)
      if (!service) return
      service.summary = { ...summary }
      this.persist()
      this.notify('处理摘要已保存')
    },
    pushResource(serviceRef: string, resourceId: string) {
      const service = this.serviceByRef(serviceRef)
      const resource = useCatalogStore().resourceById(resourceId)
      if (!service || !resource) return
      if (!service.resource_refs.includes(resourceId)) service.resource_refs.push(resourceId)
      service.events.push({
        event_id: makeId('evt'),
        kind: 'resource',
        author: '工作人员 林然',
        content: `已发送官方资料《${resource.title}》，请查看后反馈执行结果。`,
        resource_id: resourceId,
        created_at: nowLabel(),
        audience: 'all',
      })
      this.persist()
      this.notify('资料已推送并写入服务轨迹')
    },
    setProposal(serviceRef: string, title: string, detail: string) {
      const service = this.serviceByRef(serviceRef)
      if (!service) return
      service.proposal = {
        proposal_id: makeId('proposal'),
        title,
        detail,
        status: 'approved',
        version: (service.proposal?.version ?? 0) + 1,
      }
      service.status = 'waiting_user'
      service.next_action = '请核对处理方案并确认，方案变化后需要重新确认'
      service.events.push({
        event_id: makeId('evt'),
        kind: 'proposal',
        author: '工作人员 林然',
        content: `已提出处理方案：${title}`,
        created_at: nowLabel(),
        audience: 'all',
      })
      this.persist()
    },
    confirmProposal(serviceRef: string) {
      const service = this.serviceByRef(serviceRef)
      if (!service?.proposal) return
      service.proposal.status = 'confirmed'
      service.status = 'waiting_external'
      service.next_action = '方案已确认，等待业务系统登记回执'
      service.events.push({
        event_id: makeId('evt'),
        kind: 'proposal',
        author: '你',
        content: `已确认方案 v${service.proposal.version}`,
        created_at: nowLabel(),
        audience: 'all',
      })
      this.persist()
    },
    cancelService(serviceRef: string) {
      const service = this.serviceByRef(serviceRef)
      if (!service) return
      service.status = 'cancelled'
      service.next_action = '服务已取消，记录仍保留；如有新问题请重新发起'
      service.requests.filter(item => item.status !== 'completed').forEach(item => {
        item.status = 'cancelled'
      })
      this.persist()
    },
    saveProfile(profile: BuyerProfile) {
      this.profile = { ...profile }
      this.persist()
      this.notify('账户信息已保存')
    },
    setKnowledgeStatus(candidateId: string, status: KnowledgeStatus) {
      const candidate = this.knowledge.find(item => item.candidate_id === candidateId)
      if (!candidate) return
      candidate.status = status
      candidate.updated_at = '2026-09-27'
      if (status === 'published') candidate.version += 1
      this.persist()
      this.notify(`知识条目已更新为${status}`)
    },
    addKnowledge(title: string, scope: string, source: string) {
      this.knowledge.unshift({
        candidate_id: makeId('kb'),
        title,
        scope,
        source,
        status: 'draft',
        version: 1,
        updated_at: '2026-09-27',
      })
      this.persist()
      this.notify('候选知识已保存')
    },
    exportData() {
      const payload = JSON.stringify({
        role: this.role,
        services: this.services,
        orders: this.orders,
        knowledge: this.knowledge,
        profile: this.profile,
      }, null, 2)
      const url = URL.createObjectURL(new Blob([payload], { type: 'application/json' }))
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = 'traceweave-prototype-data.json'
      anchor.click()
      URL.revokeObjectURL(url)
      this.notify('已导出当前原型数据')
    },
  },
})
